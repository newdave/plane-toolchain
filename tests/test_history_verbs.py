"""The work item type, task history and PQL reference reads."""

import asyncio
import json

import pytest
from support_facade_host import ITEM, TYPE_BUG, TYPE_TASK, USER
from test_cli import W1, Fake, run
from test_facade import unit_core

from plane_toolchain.connection import ToolError
from plane_toolchain.verbs import ARGUMENTS, CONTRACT

TYPE = {"id": TYPE_TASK, "name": "Task", "description": "Planned work", "is_active": True}
RETIRED = {"id": TYPE_BUG, "name": "Bug", "description": "", "is_active": False, "extra": 1}
CREATED = {
    "id": "a1",
    "created_at": "2026-12-18T19:22:28+11:00",
    "actor_id": USER,
    "verb": "created",
    "field": None,
    "old_value": "",
    "new_value": None,
    "comment": "created the work item",
    "created_via": {"kind": "api_token"},
    "attachments": [],
}
STATE = dict(
    CREATED,
    id="a2",
    verb="updated",
    field="state",
    old_value="Backlog",
    new_value="Done",
    comment="updated the state to",
)
MEMBERS = [{"id": USER, "display_name": "Ada"}]


def page(*rows, more=None):
    return {
        "results": list(rows),
        "next_page_results": more is not None,
        "next_cursor": more,
    }


def test_the_new_verbs_are_declared_and_the_hosted_tools_are_contracted():
    assert ARGUMENTS[("task", "types")] == set()
    assert ARGUMENTS[("task", "history")] == {"ref", "per_page", "cursor", "complete"}
    assert ARGUMENTS[("task", "pql")] == {"detail"}
    assert CONTRACT["workitem_type"] == {"list": {"project_id", "cursor"}}
    assert CONTRACT["workitem_activity"]["list"] == {
        "project_id",
        "workitem_id",
        "cursor",
        "per_page",
    }
    # get_pql_reference has no action parameter, so the action contract cannot describe it.
    assert "get_pql_reference" not in CONTRACT


def test_task_types_follows_every_page_and_keeps_only_the_lean_fields(tmp_path):
    fake = Fake([page(TYPE, more="next"), page(RETIRED)])
    code, out, err = run(["task", "types"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == [
        {"id": TYPE_TASK, "name": "Task", "description": "Planned work", "is_active": True},
        {"id": TYPE_BUG, "name": "Bug", "is_active": False},
    ]
    assert [call[0] for call in fake.calls] == ["workitem_type", "workitem_type"]
    assert all(call[1]["action"] == "list" and "project_id" in call[1] for call in fake.calls)
    assert "cursor" not in fake.calls[0][1] and fake.calls[1][1]["cursor"] == "next"
    assert all("per_page" not in call[1] for call in fake.calls)


def test_task_types_of_a_project_with_no_types_is_an_empty_list(tmp_path):
    fake = Fake([page()])
    code, out, err = run(["task", "types"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == []


def test_task_types_refuses_a_page_that_repeats_a_cursor(tmp_path):
    fake = Fake([page(TYPE, more="same"), page(TYPE, more="same")])
    code, _, err = run(["task", "types"], fake, tmp_path)
    assert code == 2 and "repeated a page" in err


def test_task_history_lists_lean_rows_with_the_actor_by_name(tmp_path):
    fake = Fake([page(CREATED, STATE), MEMBERS])
    code, out, err = run(["task", "history", W1, "--per-page", "2"], fake, tmp_path)
    assert code == 0, err
    first = fake.calls[0]
    assert first[0] == "workitem_activity"
    assert first[1]["action"] == "list" and first[1]["workitem_id"] == W1
    assert first[1]["per_page"] == 2 and "cursor" not in first[1]
    result = json.loads(out)
    assert result["total_count"] == 2 and "next_cursor" not in result
    assert result["results"][0] == {
        "id": "a1",
        "created_at": "2026-12-18T19:22:28+11:00",
        "verb": "created",
        "comment": "created the work item",
        "actor": "Ada",
    }
    assert result["results"][1]["field"] == "state"
    assert (result["results"][1]["old_value"], result["results"][1]["new_value"]) == (
        "Backlog",
        "Done",
    )
    assert "created_via" not in result["results"][1] and "attachments" not in result["results"][1]


def test_task_history_passes_the_cursor_and_reports_the_next_one(tmp_path):
    fake = Fake([page(CREATED, more="after"), MEMBERS])
    code, out, err = run(["task", "history", W1, "--cursor", "before"], fake, tmp_path)
    assert code == 0, err
    assert fake.calls[0][1]["cursor"] == "before"
    assert json.loads(out)["next_cursor"] == "after"


def test_task_history_all_returns_a_plain_list_across_pages(tmp_path):
    fake = Fake([page(CREATED, more="two"), page(STATE), MEMBERS])
    code, out, err = run(["task", "history", W1, "--all"], fake, tmp_path)
    assert code == 0, err
    assert [row["id"] for row in json.loads(out)] == ["a1", "a2"]
    assert fake.calls[1][1]["cursor"] == "two"


def test_task_history_refuses_all_with_a_cursor(tmp_path):
    fake = Fake()
    code, _, err = run(["task", "history", W1, "--all", "--cursor", "x"], fake, tmp_path)
    assert code == 2 and "--all" in err and fake.calls == []


def test_task_pql_sends_no_action_and_defaults_to_the_brief_reference(tmp_path):
    answer = {"detail": "brief", "reference": "PQL quick reference"}
    fake = Fake([answer, dict(answer, detail="full")])
    code, out, err = run(["task", "pql"], fake, tmp_path)
    assert code == 0, err
    assert fake.calls == [("get_pql_reference", {"detail": "brief"})]
    assert json.loads(out) == answer
    code, _, err = run(["task", "pql", "--detail", "full"], fake, tmp_path)
    assert code == 0, err
    assert fake.calls[1] == ("get_pql_reference", {"detail": "full"})


def test_task_pql_refuses_an_unknown_detail_level(tmp_path):
    fake = Fake()
    code, _, _ = run(["task", "pql", "--detail", "long"], fake, tmp_path)
    assert code == 2 and fake.calls == []


def test_the_facade_serves_all_three_reads(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            types = await core.execute("task", "types", {})
            assert [row["name"] for row in types] == ["Task", "Bug"]
            assert types[1] == {"id": TYPE_BUG, "name": "Bug", "is_active": False}
            history = await core.execute("task", "history", {"ref": ITEM})
            assert [row["verb"] for row in history["results"]] == ["created", "updated"]
            assert history["results"][1]["new_value"] == "Done"
            assert "created_via" not in history["results"][0]
            brief = await core.execute("task", "pql", {})
            assert brief == {"detail": "brief", "reference": "PQL reference (brief)"}
            full = await core.execute("task", "pql", {"detail": "full"})
            assert full["detail"] == "full"
            with pytest.raises(ToolError, match="brief or full"):
                await core.execute("task", "pql", {"detail": "long"})
        sent = [call["arguments"] for call in host.calls if call["tool"] == "get_pql_reference"]
        assert sent == [{"detail": "brief"}, {"detail": "full"}]

    asyncio.run(go())
