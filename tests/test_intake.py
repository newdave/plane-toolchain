"""The Intake tool: reads, the checked add, and triage behind the owner's switch."""

import asyncio
import datetime
import json

import pytest
from test_cli import ENV, OTHER, PROJECT, W1, Fake, run

from plane_toolchain import owner_gate
from plane_toolchain.cli import ReadbackError, UsageError
from plane_toolchain.cli_commands import PartialWriteError
from plane_toolchain.connection import AccessError, ClientRefused
from plane_toolchain.intake import IntakeSession, same_topic
from plane_toolchain.verbs import ARGUMENTS, COVERED, VerbSession, check_contract

ISSUE = "00000000-0000-0000-0000-0000000000a1"
OTHER_ISSUE = "00000000-0000-0000-0000-0000000000a2"
TARGET = "00000000-0000-0000-0000-0000000000b1"
TODAY = datetime.date(2026, 12, 12)
BODY = "## Context\n\nWhy.\n\n## Scope\n\n- One\n\n## Acceptance\n\n- Done"
HTML = "<h2>Context</h2><p>Why.</p><h2>Scope</h2><ul><li>One</li></ul><h2>Acceptance</h2><ul><li>Done</li></ul>"


def record(issue=ISSUE, name="Fix the thing", status=-2, **extra):
    detail = {
        "id": issue,
        "name": name,
        "priority": "low",
        "sequence_id": 328,
        "project": PROJECT,
        "description_html": HTML,
    }
    return {
        "id": "00000000-0000-0000-0000-0000000000c1",
        "issue": issue,
        "issue_detail": detail,
        "project": PROJECT,
        "status": status,
        "snoozed_till": None,
        "duplicate_to": None,
        "source": "IN_APP",
        **extra,
    }


class Hosted:
    """A stateful stand-in for the hosted tools Intake touches."""

    def __init__(self, intakes=True, pending=(), tasks=(), drop_write=False, gone=404, keep=False):
        self.calls = []
        self.intakes = intakes
        self.items = {item["issue"]: item for item in pending}
        self.tasks = list(tasks)
        self.drop_write = drop_write
        self.gone = gone
        self.keep = keep

    async def __call__(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        action = arguments.get("action")
        if name == "project":
            return {"intakes": self.intakes}
        if name == "workitem" and action == "search":
            return {"issues": self.tasks}
        if name == "workitem" and action == "retrieve_by_identifier":
            number = arguments["workitem_identifier"]
            project = OTHER if number.startswith("OTH") else PROJECT
            return {"id": {"PTC-328": ISSUE, "PTC-9": TARGET}.get(number, W1), "project": project}
        if name == "workitem" and action == "retrieve":
            return {"id": arguments["workitem_id"]}
        assert name == "intake", (name, arguments)
        if action == "list":
            return {"results": list(self.items.values()), "next_page_results": False}
        if action == "retrieve":
            if arguments["workitem_id"] not in self.items:
                if self.gone == 403:
                    raise AccessError("Plane refused access")
                raise ClientRefused(self.gone)
            return self.items[arguments["workitem_id"]]
        if action == "delete":
            if not self.keep:
                del self.items[arguments["workitem_id"]]
            return {"deleted": True}
        if action == "create":
            created = record(OTHER_ISSUE, arguments["name"])
            created["issue_detail"]["priority"] = arguments["priority"]
            created["issue_detail"]["description_html"] = arguments["description_html"]
            self.items[OTHER_ISSUE] = created
            return created
        item = self.items[arguments["workitem_id"]]
        if not self.drop_write:
            item["status"] = arguments["status"]
            item["snoozed_till"] = arguments.get("snoozed_till")
            item["duplicate_to"] = arguments.get("duplicate_to")
        return item

    def writes(self):
        return [c for c in self.calls if c[1].get("action") in {"create", "update"}]


def session(hosted, tmp_path=None, on=True):
    root = tmp_path
    if on:
        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    return IntakeSession(hosted, root=root, today=lambda: TODAY)


def go(coroutine):
    return asyncio.run(coroutine)


def test_switch_is_read_only_from_the_local_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANE_AGENT_CONFIG_WRITES", "true")
    assert not owner_gate.enabled(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config/defaults.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    (tmp_path / ".env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    assert not owner_gate.enabled(tmp_path)
    local = tmp_path / "config/local.env"
    local.write_text("PLANE_AGENT_CONFIG_WRITES=yes\n")
    assert not owner_gate.enabled(tmp_path)
    local.write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    assert owner_gate.enabled(tmp_path)
    local.write_text("PLANE_AGENT_CONFIG_WRITES=true\nPLANE_AGENT_CONFIG_WRITES=false\n")
    assert not owner_gate.enabled(tmp_path)
    assert not owner_gate.enabled(None)


@pytest.mark.parametrize(
    "argv",
    [
        ["intake", "accept", "PTC-328"],
        ["intake", "decline", "PTC-328"],
        ["intake", "snooze", "PTC-328", "--until", "2027-01-05"],
        ["intake", "duplicate", "PTC-328", "--of", "PTC-9"],
    ],
)
def test_cli_triage_is_refused_before_any_hosted_call_with_the_switch_off(tmp_path, argv):
    fake = Fake([])
    env = ENV | {"PLANE_AGENT_CONFIG_WRITES": "true"}
    code, _, err = run(argv, fake, tmp_path, env=env)
    assert code == 2
    assert "PLANE_AGENT_CONFIG_WRITES" in err
    assert fake.entered == 0 and fake.calls == []


def test_facade_triage_is_refused_before_any_hosted_call_and_arguments_cannot_enable(tmp_path):
    from test_facade import unit_core

    async def attempt():
        core, host, opened = unit_core(tmp_path)
        async with core:
            for arguments in (
                {"ref": "PTC-328"},
                {"ref": "PTC-328", "enabled": True},
                {"ref": "PTC-328", "PLANE_AGENT_CONFIG_WRITES": "true"},
            ):
                with pytest.raises(Exception, match="PLANE_AGENT_CONFIG_WRITES|Unsupported"):
                    await core.execute("intake", "accept", arguments)
        assert opened == [] and host.calls == []

    go(attempt())


def test_session_refuses_triage_with_the_switch_off_before_any_call(tmp_path):
    hosted = Hosted(pending=[record()])
    intake = session(hosted, tmp_path, on=False)
    for coroutine in (
        intake.accept(PROJECT, "PTC-328"),
        intake.decline(PROJECT, "PTC-328"),
        intake.snooze(PROJECT, "PTC-328", "2027-01-05"),
        intake.duplicate(PROJECT, "PTC-328", "PTC-9"),
    ):
        with pytest.raises(UsageError, match="PLANE_AGENT_CONFIG_WRITES"):
            go(coroutine)
    assert hosted.calls == []


def test_accept_and_decline_use_words_and_are_read_back(tmp_path):
    hosted = Hosted(pending=[record()])
    intake = session(hosted, tmp_path)
    result = go(intake.accept(PROJECT, "PTC-328"))
    assert result["status"] == "accepted" and result["issue"] == ISSUE
    update = [c for c in hosted.calls if c[1].get("action") == "update"][0][1]
    assert update == {
        "action": "update",
        "project_id": PROJECT,
        "workitem_id": ISSUE,
        "status": 1,
    }
    assert hosted.calls[-1][1]["action"] == "retrieve"
    assert go(intake.decline(PROJECT, ISSUE))["status"] == "declined"
    # One feature lookup serves every write of the session.
    assert [c for c in hosted.calls if c[0] == "project"] == [
        ("project", {"action": "get_features", "project_id": PROJECT})
    ]


def test_snooze_sends_a_date_and_checks_it_back(tmp_path):
    hosted = Hosted(pending=[record()])
    intake = session(hosted, tmp_path)
    result = go(intake.snooze(PROJECT, "PTC-328", "2027-01-05"))
    assert result["status"] == "snoozed" and result["snoozed_till"].startswith("2027-01-05")
    update = [c for c in hosted.calls if c[1].get("action") == "update"][0][1]
    assert update["status"] == 0 and update["snoozed_till"] == "2027-01-05T00:00:00Z"


@pytest.mark.parametrize("until", ["", "tomorrow", "2026-02-30", "2026-12-12", "2026-12-01"])
def test_snooze_refuses_a_bad_or_past_date_without_writing(tmp_path, until):
    hosted = Hosted(pending=[record()])
    with pytest.raises(UsageError):
        go(session(hosted, tmp_path).snooze(PROJECT, "PTC-328", until))
    assert hosted.writes() == []


def test_duplicate_checks_the_target_in_this_project_and_reads_it_back(tmp_path):
    hosted = Hosted(pending=[record()])
    intake = session(hosted, tmp_path)
    result = go(intake.duplicate(PROJECT, "PTC-328", "PTC-9"))
    assert result["status"] == "duplicate" and result["duplicate_to"] == TARGET
    update = [c for c in hosted.calls if c[1].get("action") == "update"][0][1]
    assert update["status"] == 2 and update["duplicate_to"] == TARGET


def test_duplicate_refuses_itself_and_other_projects(tmp_path):
    hosted = Hosted(pending=[record()])
    intake = session(hosted, tmp_path)
    with pytest.raises(UsageError, match="itself"):
        go(intake.duplicate(PROJECT, "PTC-328", ISSUE))
    with pytest.raises(UsageError):
        go(intake.duplicate(PROJECT, "PTC-328", "OTH-1"))
    with pytest.raises(UsageError):
        go(intake.accept(PROJECT, "OTH-1"))
    assert hosted.writes() == []


def test_a_write_the_readback_does_not_show_is_reported(tmp_path):
    hosted = Hosted(pending=[record()], drop_write=True)
    with pytest.raises(ReadbackError):
        go(session(hosted, tmp_path).accept(PROJECT, "PTC-328"))


def test_intake_off_for_the_project_fails_before_any_write(tmp_path):
    hosted = Hosted(intakes=False, pending=[record()])
    intake = session(hosted, tmp_path)
    for coroutine in (
        intake.accept(PROJECT, "PTC-328"),
        intake.add(PROJECT, "New", "low", BODY),
    ):
        with pytest.raises(UsageError, match="Intake is not enabled"):
            go(coroutine)
    assert hosted.writes() == [] and len(hosted.calls) == 1


def test_delete_removes_the_item_and_reads_it_again(tmp_path):
    hosted = Hosted(pending=[record()])
    result = go(session(hosted, tmp_path).delete(PROJECT, "PTC-328", True))
    assert result["outcome"] == "deleted"
    assert result["issue"] == ISSUE and result["name"] == "Fix the thing"
    assert result["id"] == "00000000-0000-0000-0000-0000000000c1"
    assert "no longer finds" in result["verified"]
    sent = {"action": "delete", "project_id": PROJECT, "workitem_id": ISSUE}
    assert [c[1]["action"] for c in hosted.calls if c[0] == "intake"] == [
        "retrieve",
        "delete",
        "retrieve",
    ]
    assert ("intake", sent) in hosted.calls


def test_delete_counts_a_403_on_the_confirming_read_as_confirmation(tmp_path):
    hosted = Hosted(pending=[record()], gone=403)
    result = go(session(hosted, tmp_path).delete(PROJECT, "PTC-328", True))
    assert result["outcome"] == "deleted" and "HTTP 403" in result["verified"]


def test_delete_of_an_absent_item_is_unchanged_and_sends_no_delete(tmp_path):
    for gone in (404, 403):
        hosted = Hosted(gone=gone)
        result = go(session(hosted, tmp_path).delete(PROJECT, ISSUE, True))
        assert result["outcome"] == "already absent" and result["issue"] == ISSUE
        assert result["verified"].startswith("Nothing was sent")
        assert [c for c in hosted.calls if c[1].get("action") == "delete"] == []


def test_delete_with_the_switch_off_sends_nothing(tmp_path):
    hosted = Hosted(pending=[record()])
    with pytest.raises(UsageError, match="PLANE_AGENT_CONFIG_WRITES"):
        go(session(hosted, tmp_path, on=False).delete(PROJECT, "PTC-328", True))
    assert hosted.calls == []


@pytest.mark.parametrize("flag", [False, None, "true", 1])
def test_delete_without_destructive_true_sends_nothing(tmp_path, flag):
    hosted = Hosted(pending=[record()])
    with pytest.raises(UsageError, match="Destructive hosted action"):
        go(session(hosted, tmp_path).delete(PROJECT, "PTC-328", flag))
    assert hosted.calls == []


def test_delete_still_found_by_the_follow_up_read_fails_verification(tmp_path):
    hosted = Hosted(pending=[record()], keep=True)
    with pytest.raises(ReadbackError):
        go(session(hosted, tmp_path).delete(PROJECT, "PTC-328", True))


def test_cli_delete_needs_destructive_and_the_switch_before_any_call(tmp_path):
    fake = Fake([])
    code, _, err = run(["intake", "delete", "PTC-328"], fake, tmp_path)
    assert code == 2 and "Destructive hosted action" in err
    code, _, err = run(["intake", "delete", "PTC-328", "--destructive"], fake, tmp_path)
    assert code == 2 and "PLANE_AGENT_CONFIG_WRITES" in err
    assert fake.entered == 0 and fake.calls == []


def test_facade_delete_is_refused_before_any_hosted_call(tmp_path):
    from test_facade import unit_core

    async def attempt():
        core, host, opened = unit_core(tmp_path)
        async with core:
            for arguments in ({"ref": "PTC-328"}, {"ref": "PTC-328", "destructive": True}):
                with pytest.raises(Exception, match="PLANE_AGENT_CONFIG_WRITES|Destructive"):
                    await core.execute("intake", "delete", arguments)
        assert opened == [] and host.calls == []
        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
        async with core:
            for arguments in ({"ref": "PTC-328"}, {"ref": "PTC-328", "destructive": False}):
                with pytest.raises(Exception, match="Destructive hosted action"):
                    await core.execute("intake", "delete", arguments)
        assert host.calls == []

    go(attempt())


def test_list_is_lean_with_status_words_and_scans_every_page():
    pages = [
        {
            "results": [record(), record(OTHER_ISSUE, "B", status=1)],
            "next_page_results": True,
            "next_cursor": "c1",
        },
        {
            "results": [record(TARGET, "C", status=2, duplicate_to=ISSUE)],
            "next_page_results": False,
        },
    ]
    seen = []

    async def call(name, arguments):
        seen.append(arguments)
        return pages[len(seen) - 1]

    intake = IntakeSession(call, today=lambda: TODAY)
    rows = go(intake.list(PROJECT, complete=True))
    assert [row["status"] for row in rows] == ["pending", "accepted", "duplicate"]
    assert set(rows[0]) == {"id", "issue", "sequence_id", "name", "status", "priority"}
    assert "source" not in json.dumps(rows) and "description" not in json.dumps(rows)
    assert seen[1]["cursor"] == "c1"
    seen.clear()
    pages[:] = [
        {
            "results": [record(), record(OTHER_ISSUE, "B", status=1)],
            "next_page_results": True,
            "next_cursor": "c2",
        },
        {"results": [record(TARGET, "C", status=2)], "next_page_results": False},
    ]
    pending = go(intake.list(PROJECT, status="pending"))
    assert [row["issue"] for row in pending] == [ISSUE]
    with pytest.raises(UsageError):
        go(intake.list(PROJECT, status="0"))


def test_show_returns_a_markdown_body_for_an_identifier():
    hosted = Hosted(pending=[record()])
    shown = go(IntakeSession(hosted).show(PROJECT, "PTC-328"))
    assert shown["description"].startswith("## Context") and "<" not in shown["description"]
    assert shown["status"] == "pending"
    assert hosted.calls[-1] == (
        "intake",
        {"action": "retrieve", "project_id": PROJECT, "workitem_id": ISSUE},
    )


def test_add_checks_tasks_and_pending_items_then_sends_only_name_priority_and_html(tmp_path):
    task = {
        "id": W1,
        "name": "Fix the thing today",
        "sequence_id": 7,
        "project__identifier": "PTC",
        "project_id": PROJECT,
    }
    unrelated = dict(task, id=OTHER_ISSUE, sequence_id=8, name="Intake of something else")
    hosted = Hosted(pending=[record(name="Another pending idea here")], tasks=[task, unrelated])
    intake = session(hosted, tmp_path)
    with pytest.raises(UsageError, match=r"task PTC-7"):
        go(intake.add(PROJECT, "Fix the thing today", "low", BODY))
    with pytest.raises(UsageError, match="pending Intake item"):
        go(intake.add(PROJECT, "another pending idea here", "low", BODY))
    assert hosted.writes() == []
    hosted.tasks = [unrelated]
    created = go(intake.add(PROJECT, "Brand new request", "high", BODY))
    assert created["status"] == "pending" and created["name"] == "Brand new request"
    ((_, sent),) = hosted.writes()
    assert sent == {
        "action": "create",
        "project_id": PROJECT,
        "name": "Brand new request",
        "priority": "high",
        "description_html": HTML,
    }
    assert not {"source", "source_email"} & set(sent)


def test_add_with_force_skips_only_the_duplicate_check(tmp_path):
    hosted = Hosted(pending=[record(name="Same name here")])
    intake = session(hosted, tmp_path)
    assert (
        go(intake.add(PROJECT, "Same name here", "low", BODY, force=True))["issue"] == OTHER_ISSUE
    )


def test_add_needs_the_task_layout_and_a_priority(tmp_path):
    hosted = Hosted()
    intake = session(hosted, tmp_path)
    with pytest.raises(UsageError):
        go(intake.add(PROJECT, "X", "low", "no headings"))
    with pytest.raises(UsageError):
        go(intake.add(PROJECT, "X", "none", BODY))
    assert hosted.calls == []


def test_add_reports_a_stored_item_that_differs(tmp_path):
    class Altered(Hosted):
        async def __call__(self, name, arguments):
            result = await super().__call__(name, arguments)
            if arguments.get("action") == "create":
                result["issue_detail"]["name"] = "Something else"
            return result

    with pytest.raises(PartialWriteError):
        go(session(Altered(), tmp_path).add(PROJECT, "Brand new request", "low", BODY))


def test_same_topic_needs_equal_names_or_a_three_word_containment():
    assert same_topic("Fix Login, now!", "fix login now")
    assert same_topic("add intake tool", "Please add intake tool soon")
    assert not same_topic("Fix", "Fix the login")
    assert not same_topic("", "x")


def test_cli_add_and_list_work_end_to_end(tmp_path):
    fake = Fake(
        [
            {"intakes": True},
            {"issues": []},
            {"results": [], "next_page_results": False},
            record(OTHER_ISSUE, "Via the CLI"),
        ]
    )
    code, out, err = run(
        ["intake", "add", "--name", "Via the CLI", "--priority", "low", "--md", BODY],
        fake,
        tmp_path,
    )
    assert code == 0, err
    assert json.loads(out)["name"] == "Via the CLI"
    assert [c[0] for c in fake.calls] == ["project", "workitem", "intake", "intake"]


def test_raw_cannot_create_or_triage_intake_items():
    async def call(name, arguments):
        raise AssertionError("no call expected")

    verbs = VerbSession(call)
    for action, arguments in (
        ("create", {"project_id": PROJECT, "name": "N"}),
        ("update", {"project_id": PROJECT, "workitem_id": ISSUE, "status": 1}),
        ("delete", {"project_id": PROJECT, "workitem_id": ISSUE}),
    ):
        with pytest.raises(UsageError, match="intake"):
            go(verbs.raw("intake", action, arguments, configured=PROJECT, destructive=True))
    assert set(COVERED["intake"]) == {"list", "retrieve", "create", "update", "delete"}


def test_verb_arguments_are_closed_and_the_contract_names_the_hosted_actions():
    assert ARGUMENTS[("intake", "snooze")] == {"ref", "until"}
    assert not any("source" in names for key, names in ARGUMENTS.items() if key[0] == "intake")
    with pytest.raises(UsageError, match=r"intake\.update\.snoozed_till"):
        check_contract({"tools": [intake_tool(without="snoozed_till")]})


def intake_tool(without):
    names = "project_id workitem_id cursor per_page name description_html priority status"
    names += " snoozed_till duplicate_to"
    properties = {name: {} for name in names.split() if name != without}
    properties["action"] = {"enum": ["list", "retrieve", "create", "update", "delete"]}
    return {"name": "intake", "inputSchema": {"properties": properties}}


def test_cli_triage_runs_with_the_switch_on_and_prints_words(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    snoozed = record(status=0, snoozed_till="2999-01-05T00:00:00Z")
    duplicate = record(status=2, duplicate_to=TARGET)
    pending = record()
    fake = Fake(
        [
            {"intakes": True},
            {"id": ISSUE, "project": PROJECT},
            pending,
            {},
            snoozed,
            {"intakes": True},
            {"id": TARGET},
            pending,
            {},
            duplicate,
        ]
    )
    code, out, err = run(["intake", "snooze", "PTC-328", "--until", "2999-01-05"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["status"] == "snoozed"
    code, out, err = run(["intake", "duplicate", ISSUE, "--of", TARGET], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["status"] == "duplicate"


def test_switch_handles_unreadable_files_and_installed_projects(tmp_path):
    (tmp_path / "config").mkdir()
    local = tmp_path / "config/local.env"
    local.write_bytes(b"\xff\xfe PLANE_AGENT_CONFIG_WRITES=true")
    assert not owner_gate.enabled(tmp_path)
    (tmp_path / ".plane").mkdir()
    (tmp_path / ".plane/plane.sh").write_text("")
    local.write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    assert owner_gate.enabled(tmp_path)


def test_list_without_complete_returns_one_page_with_its_cursor_and_rejects_bad_options():
    async def call(name, arguments):
        assert arguments["per_page"] == 5 and arguments["cursor"] == "c0"
        return {"results": [record()], "next_page_results": True, "next_cursor": "c1"}

    intake = IntakeSession(call)
    page = go(intake.list(PROJECT, per_page=5, cursor="c0"))
    assert page["next_cursor"] == "c1" and page["results"][0]["status"] == "pending"
    for options in ({"per_page": 0}, {"complete": True, "cursor": "x"}):
        with pytest.raises(UsageError):
            go(intake.list(PROJECT, **options))


def test_a_record_from_another_project_or_without_an_id_is_refused():
    other = record(project=OTHER)
    with pytest.raises(UsageError, match="not in this project"):
        go(IntakeSession(Hosted(pending=[other])).show(PROJECT, ISSUE))
    with pytest.raises(ReadbackError):
        go(IntakeSession(Hosted(pending=[dict(record(), id=None)])).show(PROJECT, ISSUE))


def test_add_rereads_when_the_create_response_has_no_body_and_rejects_one_without_an_issue(
    tmp_path,
):
    class Terse(Hosted):
        async def __call__(self, name, arguments):
            result = await super().__call__(name, arguments)
            if arguments.get("action") == "create":
                self.created = {**result, "issue_detail": {"name": "Brand new request"}}
                return self.created
            return result

    hosted = Terse()
    assert go(session(hosted, tmp_path).add(PROJECT, "Brand new request", "low", BODY))["name"]
    assert hosted.calls[-1][1]["action"] == "retrieve"

    class Blank(Hosted):
        async def __call__(self, name, arguments):
            result = await super().__call__(name, arguments)
            return {} if arguments.get("action") == "create" else result

    with pytest.raises(ReadbackError):
        go(session(Blank(), tmp_path).add(PROJECT, "Brand new request", "low", BODY))


def test_triage_checks_the_target_and_the_stored_values(tmp_path):
    class NoTarget(Hosted):
        async def __call__(self, name, arguments):
            if name == "workitem" and arguments.get("action") == "retrieve":
                return {}
            return await super().__call__(name, arguments)

    hosted = NoTarget(pending=[record()])
    with pytest.raises(UsageError, match="not a task of this project"):
        go(session(hosted, tmp_path).duplicate(PROJECT, "PTC-328", "PTC-9"))
    assert hosted.writes() == []

    class Wrong(Hosted):
        async def __call__(self, name, arguments):
            result = await super().__call__(name, arguments)
            if arguments.get("action") == "update":
                result["snoozed_till"] = "2027-02-01T00:00:00Z"
                result["duplicate_to"] = OTHER_ISSUE
            return result

    for coroutine in (
        session(Wrong(pending=[record()]), tmp_path).snooze(PROJECT, "PTC-328", "2027-01-05"),
        session(Wrong(pending=[record()]), tmp_path).duplicate(PROJECT, "PTC-328", "PTC-9"),
    ):
        with pytest.raises(ReadbackError):
            go(coroutine)


def test_a_features_answer_without_intakes_counts_as_off(tmp_path):
    class Silent(Hosted):
        async def __call__(self, name, arguments):
            return {} if name == "project" else await super().__call__(name, arguments)

    with pytest.raises(UsageError, match="Intake is not enabled"):
        go(session(Silent(pending=[record()]), tmp_path).accept(PROJECT, "PTC-328"))


def test_facade_intake_tool_lists_through_the_shared_core(tmp_path):
    from plane_toolchain.facade import create_server
    from test_facade import unit_core

    async def attempt():
        core, host, _ = unit_core(tmp_path)
        server = create_server(core)
        async with core:
            result = await server.call_tool("intake", {"action": "list", "arguments": {}})
        assert not result.is_error
        assert host.calls[-1]["arguments"]["action"] == "list"

    go(attempt())


def test_list_returns_only_results_total_count_and_next_cursor_when_more_pages_exist():
    hosted = {
        "results": [record()],
        "next_page_results": True,
        "next_cursor": "c1",
        "prev_cursor": "c0",
        "prev_page_results": False,
        "grouped_by": None,
        "sub_grouped_by": None,
        "extra_stats": None,
        "total_pages": 3,
        "total_count": 9,
        "count": 1,
        "total_results": 9,
    }

    async def call(name, arguments):
        return hosted

    intake = IntakeSession(call)
    assert set(go(intake.list(PROJECT))) == {"results", "total_count", "next_cursor"}
    hosted["next_page_results"] = False
    page = go(intake.list(PROJECT))
    assert set(page) == {"results", "total_count"} and page["total_count"] == 9
