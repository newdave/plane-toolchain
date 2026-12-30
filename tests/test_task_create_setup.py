"""Task create sets the initial state, labels and assignees and can start the task (PTC-360)."""

import asyncio
import io
import json
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import date

import pytest
from plane_toolchain.cli import main
from plane_toolchain.errors import UsageError
from plane_toolchain.connection import ServerError
from plane_toolchain.markdown import to_html
from plane_toolchain.write_commands import WriteSession
from test_cli import ENV, OTHER, PROJECT
from test_write_commands import BODY

TODO = "00000000-0000-0000-0000-0000000000c1"
DOING = "00000000-0000-0000-0000-0000000000c2"
ALPHA = "00000000-0000-0000-0000-0000000000a1"
BETA = "00000000-0000-0000-0000-0000000000a2"
DECISION = "00000000-0000-0000-0000-0000000000a3"
ADA = "00000000-0000-0000-0000-0000000000b1"
GRACE = "00000000-0000-0000-0000-0000000000b2"


class Host:
    """A stateful hosted server that creates one task and applies the follow-up writes."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = dict(fail or {})
        self.task = None

    @asynccontextmanager
    async def connect(self, env=None):
        yield self.call

    async def call(self, tool, args):
        self.calls.append((tool, deepcopy(args)))
        action = args.get("action")
        if (tool, action) in self.fail:
            raise self.fail.pop((tool, action))
        if tool == "state":
            rows = [
                {"id": TODO, "name": "Todo", "group": "unstarted"},
                {"id": DOING, "name": "In Progress", "group": "started"},
            ]
            return {"results": rows}
        if tool == "label":
            rows = [{"id": ALPHA, "name": "alpha"}, {"id": BETA, "name": "beta"}]
            return {"results": [*rows, {"id": DECISION, "name": "awaiting-decision"}]}
        if tool == "member" and action == "list_project":
            rows = [{"id": ADA, "display_name": "Ada"}, {"id": GRACE, "display_name": "Grace"}]
            return {"results": rows}
        if tool == "member" and action == "me":
            return {"id": ADA, "display_name": "Ada"}
        assert tool == "workitem", (tool, action)
        if action == "create":
            self.task = dict(
                id=OTHER,
                sequence_id=7,
                project=PROJECT,
                state=TODO,
                start_date=None,
                labels=[],
                assignees=[],
                **{k: v for k, v in args.items() if k not in {"action", "project_id"}},
            )
            # Hosted Plane answers a create with a summary: no body, parent or sequence number.
            summary = {k: self.task[k] for k in ("id", "name", "priority")}
            return summary | {"identifier": "PTC-7"}
        if action == "retrieve":
            item = {k: deepcopy(self.task[k]) for k in args["fields"].split(",") if k in self.task}
            if "assignees" in item:
                item["assignees"] = [{"id": i, "display_name": "x"} for i in item["assignees"]]
            return item
        if action == "update":
            self.task.update({k: v for k, v in args.items() if k not in {"action", *IDS}})
            return {}
        if action == "manage_label":
            self.task["labels"] += [args["add_label_id"]]
            return None
        if action == "manage_assignee":
            self.task["assignees"] += [args["add_user_id"]]
            return None
        raise AssertionError(f"unexpected {tool} {action}")

    def writes(self):
        return [a for _, a in self.calls if a.get("action") in WRITES]


IDS = {"project_id", "workitem_id"}
WRITES = {"create", "update", "manage_label", "manage_assignee"}
BASE = ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY]


def run(host, tmp_path, *extra):
    out, err = io.StringIO(), io.StringIO()
    code = main([*BASE, *extra], env=ENV, root=tmp_path, connect=host.connect, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_state_labels_and_assignees_are_set_and_shown_as_stored(tmp_path):
    host = Host()
    argv = ["--state", "Todo", "--label", "alpha", "beta", "--assignee", "Ada", "me"]
    code, out, err = run(host, tmp_path, *argv)
    assert code == 0, err
    assert [w["action"] for w in host.writes()] == [
        "create",
        "update",
        "manage_label",
        "manage_label",
        "manage_assignee",
    ]
    assert host.writes()[1]["state"] == TODO
    result = json.loads(out)
    assert result["id"] == OTHER and result["state"] == TODO
    assert result["labels"] == sorted([ALPHA, BETA])
    assert [m["id"] for m in result["assignees"]] == [ADA]


def test_each_label_and_assignee_is_added_once(tmp_path):
    host = Host()
    code, out, err = run(host, tmp_path, "--label", "alpha", "alpha", "--assignee", "Ada", "Ada")
    assert code == 0, err
    assert [w["action"] for w in host.writes()].count("manage_label") == 1
    assert [w["action"] for w in host.writes()].count("manage_assignee") == 1


def test_start_applies_the_start_rules(tmp_path):
    host = Host()
    code, out, err = run(host, tmp_path, "--start")
    assert code == 0, err
    update = host.writes()[1]
    assert update["state"] == DOING and update["start_date"] == date.today().isoformat()
    result = json.loads(out)
    assert result["state"] == DOING and result["start_date"] == date.today().isoformat()


def test_start_cannot_be_combined_with_state(tmp_path):
    host = Host()
    code, _, err = run(host, tmp_path, "--start", "--state", "Todo")
    assert code == 2 and "--start" in err and host.calls == []


@pytest.mark.parametrize("name", ["awaiting-decision", "Awaiting-Decision"])
def test_awaiting_decision_is_refused_as_a_label_before_connecting(tmp_path, name):
    host = Host()
    code, _, err = run(host, tmp_path, "--label", "alpha", name)
    assert code == 2 and "task block" in err and host.calls == []


@pytest.mark.parametrize(
    "argv,word",
    [
        (["--state", "Nowhere"], "Nowhere"),
        (["--label", "alpha", "gamma"], "gamma"),
        (["--assignee", "Nobody"], "Nobody"),
    ],
)
def test_an_unknown_name_is_refused_before_the_task_is_created(tmp_path, argv, word):
    host = Host()
    code, _, err = run(host, tmp_path, *argv)
    assert code == 2 and word in err
    assert host.writes() == []


def test_the_core_refuses_the_label_and_the_combination_before_any_call():
    async def call(*args):
        pytest.fail("validation must precede hosted calls")

    kwargs = {"project": PROJECT, "name": "T", "priority": "high", "markdown": BODY}
    for extra in ({"labels": ["awaiting-decision"]}, {"state": "Todo", "start": True}):
        with pytest.raises(UsageError):
            asyncio.run(WriteSession(call).task_create(**kwargs, **extra))


def test_a_failed_follow_up_reports_the_new_task_and_what_was_not_applied(tmp_path):
    host = Host(fail={("workitem", "manage_label"): ServerError(502)})
    code, _, err = run(host, tmp_path, "--state", "Todo", "--label", "alpha", "--assignee", "Ada")
    assert code == 5
    assert OTHER in err and "labels" in err and "assignees" in err
    assert "Outcome unknown for labels" in err and "Not attempted: assignees" in err
    assert [w["action"] for w in host.writes()] == ["create", "update", "manage_label"]


def test_the_facade_core_accepts_the_new_arguments_in_one_call():
    async def go():
        host = Host()
        async with host.connect() as call:
            session = WriteSession(call)
            return await session.task_create(
                PROJECT,
                "Task",
                "high",
                BODY,
                state=None,
                labels=["beta"],
                assignees=["Grace"],
                start=True,
            )

    result = asyncio.run(go())
    assert result["state"] == DOING and result["labels"] == [BETA]
    assert [m["id"] for m in result["assignees"]] == [GRACE]
    assert to_html(BODY)  # the body converts as before


def test_create_trims_the_name_it_sends_and_compares():
    host = Host()
    created = asyncio.run(WriteSession(host.call).task_create(PROJECT, "  Ship it ", "high", BODY))
    sent = next(args for _, args in host.calls if args.get("action") == "create")
    assert sent["name"] == "Ship it" and created
