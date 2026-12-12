"""Every facade write returns verified stored state, and reads only when the response does not (PTC-383)."""

import asyncio
from copy import deepcopy

import pytest
from test_cli import OTHER, PROJECT, W1
from test_config_writes import Hosted as ConfigHosted
from test_config_writes import session as config_session
from test_intake import ISSUE, Hosted as IntakeHosted, record, session as intake_session
from test_task_update_combined import DOING, Host, run

from plane_toolchain.cli_commands import ReadbackError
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
        "fields": {"type": "string"},
    }
    described = {
        "workitem": "Actions:\n  retrieve (project_id, workitem_id; optional fields);\n"
        "  update (project_id, workitem_id; optional name, start_date).",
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
    from plane_toolchain.cli_commands import module_create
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
