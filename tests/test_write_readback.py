"""Every facade write returns verified stored state, and reads only when the response does not (PTC-383)."""

import asyncio
from copy import deepcopy

import pytest
from test_cli import OTHER, PROJECT, W1
from test_config_writes import Hosted as ConfigHosted
from test_config_writes import session as config_session
from test_intake import ISSUE, Hosted as IntakeHosted, record, session as intake_session
from test_task_update_combined import DOING, Host, run

from plane_toolchain.write_outcome import ReadbackError
from plane_toolchain.verbs import VerbSession

CYCLE = "00000000-0000-0000-0000-0000000000d1"


def go(coroutine):
    return asyncio.run(coroutine)


def retrieves(calls, tool="workitem"):
    return [c for c in calls if c[0] == tool and c[1].get("action") == "retrieve"]


# Task update, hosted workitem update response variants.


class Echo(Host):
    """The update response returns the stored object."""

    async def call(self, tool, args):
        result = await super().call(tool, args)
        if tool == "workitem" and args.get("action") == "update":
            return deepcopy(self.task)
        return result


class Stale(Host):
    """The update is acknowledged with the old object and nothing is stored."""

    async def call(self, tool, args):
        if tool == "workitem" and args.get("action") == "update":
            self.calls.append((tool, deepcopy(args)))
            return deepcopy(self.task)
        return await super().call(tool, args)


@pytest.mark.parametrize(
    ("host", "reads"), [(Echo, 0), (Host, 1)], ids=["response-confirms", "response-empty"]
)
def test_a_plain_field_update_reads_only_when_the_response_does_not_prove_it(tmp_path, host, reads):
    hosted = host()
    code, out, _ = run(hosted, tmp_path, "--name", "New", "--priority", "high")
    assert code == 0 and '"name": "New"' in out
    sparse = retrieves(hosted.calls)
    assert len(sparse) == reads
    assert all(c[1]["fields"] == "id,name,priority" for c in sparse)


def test_a_plain_field_update_the_read_contradicts_is_a_read_back_error(tmp_path):
    code, _, err = run(Stale(), tmp_path, "--name", "New")
    assert code == 5 and "write not confirmed by readback" in err
    assert len(retrieves(Stale().calls)) == 0


@pytest.mark.parametrize(("host", "extra"), [(Echo, 0), (Host, 1)])
def test_a_parent_change_reads_the_parent_once_after_the_write_only_when_needed(
    tmp_path, host, extra
):
    hosted = host()
    code, out, _ = run(hosted, tmp_path, "--parent", W1)
    assert code == 0 and W1 in out
    mine = [c for c in retrieves(hosted.calls) if c[1].get("workitem_id") == OTHER]
    assert len(mine) == 1 + extra


def test_a_parent_the_read_contradicts_is_a_read_back_error(tmp_path):
    code, _, err = run(Stale(), tmp_path, "--parent", W1)
    assert code == 5 and "write not confirmed by readback" in err


@pytest.mark.parametrize(("host", "extra"), [(Echo, 0), (Host, 1)])
def test_a_combined_field_update_reads_once_after_the_write_only_when_needed(tmp_path, host, extra):
    hosted = host()
    code, out, _ = run(hosted, tmp_path, "--state", "Doing", "--parent", W1)
    assert code == 0
    mine = [c for c in retrieves(hosted.calls) if c[1].get("workitem_id") == OTHER]
    assert len(mine) == 1 + extra
    assert hosted.task["state"] == DOING and hosted.task["parent"] == W1


def test_a_combined_update_with_labels_always_reads_because_manage_label_returns_nothing(tmp_path):
    hosted = Echo()
    code, _, _ = run(hosted, tmp_path, "--state", "Doing", "--add-label", "beta")
    assert code == 0
    mine = [c for c in retrieves(hosted.calls) if c[1].get("workitem_id") == OTHER]
    assert len(mine) == 2


def test_a_combined_field_update_the_read_contradicts_is_reported(tmp_path):
    code, _, err = run(Stale(), tmp_path, "--state", "Doing", "--parent", W1)
    assert code == 5 and "not confirmed by readback state, parent" in err


def test_an_absent_priority_in_the_response_does_not_prove_priority_none(tmp_path):
    class Silent(Host):
        async def call(self, tool, args):
            result = await super().call(tool, args)
            if tool == "workitem" and args.get("action") == "update":
                return {"id": OTHER}
            return result

    hosted = Silent()
    code, out, _ = run(hosted, tmp_path, "--priority", "none")
    assert code == 0 and len(retrieves(hosted.calls)) >= 1
    assert any(c[1].get("fields") == "id,priority" for c in retrieves(hosted.calls))


# State and label writes.


class Terse(ConfigHosted):
    """Writes answer with the id only, or with nothing."""

    def __init__(self, answer, **kwargs):
        super().__init__(**kwargs)
        self.answer = answer

    async def __call__(self, name, arguments):
        result = await super().__call__(name, arguments)
        if arguments.get("action") in {"create", "update"}:
            if self.answer == "nothing" and arguments["action"] == "update":
                return None
            return {"id": result["id"]}
        return result


def test_a_state_write_whose_response_holds_the_values_makes_no_retrieve(tmp_path):
    hosted = ConfigHosted()
    config = config_session(hosted, tmp_path)
    go(config.state_create(PROJECT, "Review", "#AABBCC", "started"))
    go(config.state_update(PROJECT, "Review", color="#112233"))
    assert retrieves(hosted.calls, "state") == []


def test_a_label_write_whose_response_holds_the_values_makes_no_retrieve(tmp_path):
    hosted = ConfigHosted()
    config = config_session(hosted, tmp_path)
    go(config.label_create(PROJECT, "bug", "#AABBCC"))
    go(config.label_update(PROJECT, "bug", color="#112233"))
    assert retrieves(hosted.calls, "label") == []


@pytest.mark.parametrize("answer", ["id", "nothing"])
def test_a_state_write_with_a_thin_response_is_confirmed_by_one_retrieve(tmp_path, answer):
    hosted = Terse(answer)
    config = config_session(hosted, tmp_path)
    created = go(config.state_create(PROJECT, "Review", "#AABBCC", "started"))
    assert created["name"] == "Review" and len(retrieves(hosted.calls, "state")) == 1
    updated = go(config.state_update(PROJECT, "Review", color="#112233"))
    assert updated["color"] == "#112233" and len(retrieves(hosted.calls, "state")) == 2


def test_a_label_write_with_a_thin_response_is_confirmed_by_one_retrieve(tmp_path):
    hosted = Terse("nothing")
    config = config_session(hosted, tmp_path)
    go(config.label_create(PROJECT, "bug", "#AABBCC"))
    assert go(config.label_update(PROJECT, "bug", color="#112233"))["color"] == "#112233"
    assert len(retrieves(hosted.calls, "label")) == 2


def test_a_response_that_omits_a_sent_field_does_not_prove_it_even_when_it_is_empty(tmp_path):
    hosted = Terse("id")
    config = config_session(hosted, tmp_path)
    go(config.label_create(PROJECT, "bug", "#AABBCC", description=""))
    assert len(retrieves(hosted.calls, "label")) == 1


def test_a_label_write_the_retrieve_contradicts_is_a_read_back_error(tmp_path):
    hosted = ConfigHosted(drop_write=True)
    config = config_session(hosted, tmp_path)
    go(config.label_create(PROJECT, "bug", "#AABBCC"))
    with pytest.raises(ReadbackError):
        go(config.label_update(PROJECT, "bug", color="#112233"))


def test_a_state_write_the_retrieve_contradicts_is_a_read_back_error(tmp_path):
    hosted = ConfigHosted(drop_write=True)
    with pytest.raises(ReadbackError):
        go(config_session(hosted, tmp_path).state_update(PROJECT, "Done", color="#112233"))


# Intake triage.


class Bare(IntakeHosted):
    async def __call__(self, name, arguments):
        result = await super().__call__(name, arguments)
        return None if arguments.get("action") == "update" else result


def test_a_triage_response_that_holds_the_record_needs_no_retrieve_after_the_write(tmp_path):
    hosted = IntakeHosted(pending=[record()])
    result = go(intake_session(hosted, tmp_path).accept(PROJECT, "PTC-328"))
    assert result["status"] == "accepted"
    assert [c[1]["action"] for c in hosted.calls if c[0] == "intake"][-1] == "update"
    assert len(retrieves(hosted.calls, "intake")) == 1


def test_a_triage_write_with_an_empty_response_is_confirmed_by_one_retrieve(tmp_path):
    hosted = Bare(pending=[record()])
    result = go(intake_session(hosted, tmp_path).decline(PROJECT, ISSUE))
    assert result["status"] == "declined"
    assert [c[1]["action"] for c in hosted.calls if c[0] == "intake"][-1] == "retrieve"
    assert len(retrieves(hosted.calls, "intake")) == 2


def test_a_triage_write_the_retrieve_contradicts_is_a_read_back_error(tmp_path):
    hosted = IntakeHosted(pending=[record()], drop_write=True)
    with pytest.raises(ReadbackError):
        go(intake_session(hosted, tmp_path).snooze(PROJECT, ISSUE, "2026-12-20"))


# Raw writes.


def listing():
    properties = {
        "action": {"type": "string"},
        "project_id": {"type": "string"},
        "workitem_id": {"type": "string"},
        "cycle_id": {"type": "string"},
        "name": {"type": "string"},
        "start_date": {"type": "string"},
        "notify": {"type": "boolean"},
        "fields": {"type": "string"},
    }
    described = {
        "workitem": "Actions:\n  retrieve (project_id, workitem_id; optional fields);\n"
        "  update (project_id, workitem_id; optional name, start_date, notify).",
        "cycle": "Actions:\n  retrieve (project_id, cycle_id; optional fields);\n"
        "  create (project_id, name; optional start_date).",
        "worklog": "Actions:\n  update (project_id, name).",
    }
    return {
        "tools": [
            {
                "name": tool,
                "description": text,
                "inputSchema": {"type": "object", "properties": properties},
            }
            for tool, text in described.items()
        ]
    }


class RawHost:
    def __init__(self, respond="object", store=True):
        self.respond, self.store = respond, store
        self.calls = []
        self.item = {"id": OTHER, "start_date": None, "name": "x"}

    async def __call__(self, tool, arguments):
        self.calls.append((tool, deepcopy(arguments)))
        action = arguments["action"]
        if action == "create":
            self.item = {"id": CYCLE, "name": arguments["name"]}
            return deepcopy(self.item) if self.respond != "nothing" else None
        if action == "update":
            if self.store:
                self.item.update({k: v for k, v in arguments.items() if k in self.item})
            return {
                "object": deepcopy(self.item),
                "nothing": None,
                "partial": {"id": self.item["id"]},
            }[self.respond]
        if action == "retrieve":
            return deepcopy(self.item)
        raise AssertionError(action)


def raw(host, tool, action, arguments, **options):
    session = VerbSession(host)

    async def schemas():
        return listing()

    session.schemas = schemas
    return go(session.raw(tool, action, arguments, configured=PROJECT, **options))


UPDATE = {"project_id": PROJECT, "workitem_id": OTHER, "start_date": "2026-12-20"}


def test_a_raw_update_whose_response_holds_the_values_makes_no_read():
    host = RawHost()
    result = raw(host, "workitem", "update", UPDATE)
    assert len(host.calls) == 1
    assert result == {"id": OTHER, "start_date": "2026-12-20"}


@pytest.mark.parametrize("respond", ["nothing", "partial"])
def test_a_raw_update_with_an_empty_response_is_confirmed_by_one_sparse_read(respond):
    host = RawHost(respond)
    result = raw(host, "workitem", "update", UPDATE)
    assert result == {"id": OTHER, "start_date": "2026-12-20"}
    assert [c[1]["action"] for c in host.calls] == ["update", "retrieve"]
    assert host.calls[-1][1]["fields"] == "id,start_date"


def test_a_raw_update_the_read_contradicts_is_a_read_back_error():
    host = RawHost("nothing", store=False)
    with pytest.raises(ReadbackError):
        raw(host, "workitem", "update", UPDATE)
    assert [c[1]["action"] for c in host.calls] == ["update", "retrieve"]


def test_a_stored_date_time_confirms_a_sent_date_without_a_read():
    host = RawHost()
    host.item["start_date"] = "2026-12-20T00:00:00Z"
    host.store = False
    assert raw(host, "workitem", "update", UPDATE)["id"] == OTHER
    assert len(host.calls) == 1


def test_a_raw_create_is_confirmed_through_the_returned_id():
    host = RawHost()
    result = raw(host, "cycle", "create", {"project_id": PROJECT, "name": "Sprint"})
    assert result == {"id": CYCLE, "name": "Sprint"} and len(host.calls) == 1
    empty = RawHost("nothing")
    with pytest.raises(ReadbackError):
        raw(empty, "cycle", "create", {"project_id": PROJECT, "name": "Sprint"})


def test_full_keeps_the_hosted_answer_but_still_verifies():
    host = RawHost()
    result = raw(host, "workitem", "update", UPDATE, full=True)
    assert result["name"] == "x"
    with pytest.raises(ReadbackError):
        raw(RawHost("nothing", store=False), "workitem", "update", UPDATE, full=True)


def test_a_raw_write_without_a_retrieve_counterpart_is_returned_as_answered():
    class Plain(RawHost):
        async def __call__(self, tool, arguments):
            self.calls.append((tool, arguments))
            return {"ok": True}

    host = Plain()
    assert raw(host, "worklog", "update", {"project_id": PROJECT, "name": "z"}) == {"ok": True}
    assert len(host.calls) == 1


def test_a_module_create_whose_response_omits_a_sent_value_is_confirmed_by_one_retrieve():
    from plane_toolchain.module_verbs import module_create
    import argparse

    stored = {"id": CYCLE, "name": "Sprint", "status": "planned"}
    calls = []

    async def call(tool, arguments):
        calls.append(arguments["action"])
        return {"id": CYCLE} if arguments["action"] == "create" else dict(stored)

    namespace = argparse.Namespace(
        name="Sprint",
        description=None,
        status="planned",
        start_date=None,
        target_date=None,
        lead=None,
        members=None,
    )
    assert go(module_create(call, PROJECT, namespace))["status"] == "planned"
    assert calls == ["create", "retrieve"]


# Writes whose hosted response can be empty, partial or contradicted (PTC-383 review).


class Script:
    """Answer each hosted call from a list and record the calls."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    async def __call__(self, tool, arguments):
        self.calls.append((tool, deepcopy(arguments)))
        return self.answers.pop(0)


PAGE_ID = "00000000-0000-0000-0000-0000000000a1"
COMMENT = "00000000-0000-0000-0000-0000000000c9"
MODULE = "00000000-0000-0000-0000-0000000000e1"


def writes(call):
    from plane_toolchain.write_commands import WriteSession

    return WriteSession(call)


def page_body(html="<p>x</p>", **extra):
    return {"id": PAGE_ID, "name": "Plan", "access": 1, "description_html": html, **extra}


def test_page_create_confirmed_by_the_response_makes_one_call():
    call = Script(page_body())
    assert (
        go(writes(call).page_create(PROJECT, "Plan", "<p>x</p>", markdown=False))["id"] == PAGE_ID
    )
    assert len(call.calls) == 1


def test_page_create_with_a_partial_response_is_settled_by_one_retrieve():
    call = Script({"id": PAGE_ID}, page_body())
    assert (
        go(writes(call).page_create(PROJECT, "Plan", "<p>x</p>", markdown=False))["id"] == PAGE_ID
    )
    assert call.calls[1][1]["action"] == "retrieve"


def test_page_create_contradicted_or_empty_is_a_read_back_error():
    with pytest.raises(ReadbackError):
        go(
            writes(Script({"id": PAGE_ID}, page_body("<p>other</p>"))).page_create(
                PROJECT, "Plan", "<p>x</p>", markdown=False
            )
        )
    empty = Script(None)
    with pytest.raises(ReadbackError):
        go(writes(empty).page_create(PROJECT, "Plan", "<p>x</p>", markdown=False))
    assert len(empty.calls) == 1


def comment_add(call):
    return go(writes(call).comment_add(PROJECT, OTHER, "<p>hi</p>", markdown=False))


def test_comment_add_response_confirms_partial_is_retrieved_contradiction_and_empty_fail():
    full = {"id": COMMENT, "comment_html": "<p>hi</p>", "created_at": "t"}
    assert comment_add(
        Script(
            {"id": OTHER},
        )
        if False
        else Script(full)
    ) == {"id": COMMENT, "created_at": "t"}
    call = Script({"id": COMMENT}, full)
    assert comment_add(call)["id"] == COMMENT and call.calls[1][1]["action"] == "retrieve"
    with pytest.raises(ReadbackError):
        comment_add(Script({"id": COMMENT}, {**full, "comment_html": "<p>no</p>"}))
    with pytest.raises(ReadbackError):
        comment_add(Script(None))


def patch(call):
    return go(writes(call).page_patch(PROJECT, PAGE_ID, "Added", append_section="Notes"))


def test_page_patch_confirmed_partial_contradicted_and_empty():
    old = page_body("<h2>A</h2><p>a</p>", updated_at="t1")
    new = page_body("<h2>A</h2><p>a</p><h2>Notes</h2><p>Added</p>")
    ok = Script(old, old, new)
    assert "patched" in patch(ok) and len(ok.calls) == 3
    settled = Script(old, old, {"id": PAGE_ID}, new)
    assert "patched" in patch(settled) and settled.calls[-1][1]["action"] == "retrieve"
    with pytest.raises(ReadbackError):
        patch(Script(old, old, None, old))
    with pytest.raises(ReadbackError):
        patch(Script(old, old, {"id": PAGE_ID}, {"id": PAGE_ID}))


def module_run(tmp_path, *answers, argv):
    from test_cli import Fake, run

    fake = Fake(list(answers))
    return fake, *run(argv, fake, tmp_path)


STORED_MODULE = {"id": MODULE, "name": "Facade", "status": "planned"}


def test_module_update_confirmed_empty_and_contradicted(tmp_path):
    argv = ["module", "update", MODULE, "--status", "paused"]
    fake, code, _, _ = module_run(tmp_path, {**STORED_MODULE, "status": "paused"}, argv=argv)
    assert code == 0 and len(fake.calls) == 1
    fake, code, _, _ = module_run(tmp_path, None, {**STORED_MODULE, "status": "paused"}, argv=argv)
    assert code == 0 and [c[1]["action"] for c in fake.calls] == ["update", "retrieve"]
    assert fake.calls[1][1]["fields"].startswith("id,name")
    fake, code, _, err = module_run(tmp_path, None, STORED_MODULE, argv=argv)
    assert code == 5 and "readback" in err
    other = {**STORED_MODULE, "id": "00000000-0000-0000-0000-0000000000e2", "status": "paused"}
    fake, code, _, err = module_run(tmp_path, None, other, argv=argv)
    assert code == 5


def test_module_holds_tolerates_null_values_and_nested_ids():
    from plane_toolchain.module_verbs import module_holds

    assert module_holds(
        {"lead": {"id": OTHER}, "description": None}, {"lead": OTHER, "description": ""}
    )
    assert module_holds({"lead": None}, {"lead": ""})
    assert not module_holds({"members": None}, {"members": OTHER})


# Review fixes: nullable proofs, raw stored forms, and CLI output.


def test_a_null_echo_proves_priority_none_without_a_read(tmp_path):
    args = ("--priority", "none")

    class Null(Host):
        async def call(self, tool, arguments):
            result = await super().call(tool, arguments)
            if tool == "workitem" and arguments.get("action") == "update":
                return {"id": OTHER, "priority": None}
            return result

    hosted = Null()
    code, out, _ = run(hosted, tmp_path, *args)
    assert code == 0 and len(retrieves(hosted.calls)) == 0


def test_a_null_echo_proves_a_cleared_parent_without_a_second_read(tmp_path):
    from plane_toolchain.write_outcome import unconfirmed

    assert not unconfirmed({"id": OTHER, "parent": None}, {"parent": None})
    assert not unconfirmed({"id": OTHER, "priority": None}, {"priority": "none"})
    assert unconfirmed({"id": OTHER}, {"parent": None}) == ["parent"]


def test_task_update_prints_description_as_markdown_not_html(tmp_path):
    hosted = Echo()
    hosted.task["description_html"] = "<p>Hello</p>"
    code, out, _ = run(hosted, tmp_path, "--html", "<p>Hello</p>")
    assert code == 0 and "<p>" not in out and "Hello" in out


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ({"priority": "none"}, {"priority": None}),
        ({"label_ids": []}, {"label_ids": None}),
        (
            {"owned_by": {"id": OTHER, "name": "x"}},
            {"owned_by": {"id": OTHER, "name": "x", "e": 1}},
        ),
    ],
)
def test_raw_same_accepts_null_forms_and_object_subsets(sent, stored):
    from plane_toolchain.write_outcome import same

    ((field, value),) = sent.items()
    assert same(field, stored[field], value)


def test_raw_write_skips_project_id_and_write_only_arguments_after_a_read():
    host = RawHost("nothing")
    arguments = {**UPDATE, "notify": True}
    result = raw(host, "workitem", "update", arguments)
    assert result == {"id": OTHER, "start_date": "2026-12-20"}
    assert [c[1]["action"] for c in host.calls] == ["update", "retrieve"]
    assert "project_id" not in host.calls[1][1]["fields"]


def test_raw_write_is_not_confirmed_when_the_read_omits_a_sent_field():
    class Sparse(RawHost):
        async def __call__(self, tool, arguments):
            await super().__call__(tool, arguments)
            return {"id": OTHER}

    with pytest.raises(ReadbackError) as caught:
        raw(Sparse(), "workitem", "update", {**UPDATE, "notify": True})
    assert OTHER in str(caught.value) and "start_date not confirmed" in str(caught.value)
    assert "notify" not in str(caught.value)


def test_intake_triage_accepts_a_nested_or_uppercase_issue_id(tmp_path):
    class Nested(IntakeHosted):
        async def __call__(self, name, arguments):
            result = await super().__call__(name, arguments)
            if (
                name == "intake"
                and arguments.get("action") == "update"
                and isinstance(result, dict)
            ):
                result = {**result, "issue": {"id": ISSUE.upper()}}
            return result

    hosted = Nested(pending=[record()])
    go(intake_session(hosted, tmp_path).accept(PROJECT, ISSUE))
    assert hosted.calls[-1][1]["action"] == "update"
