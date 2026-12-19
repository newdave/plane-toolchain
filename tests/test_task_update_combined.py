"""One task update that combines field, label, assignee and parent changes (PTC-359)."""

import asyncio
import io
import json
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest
from plane_toolchain.cli import main
from plane_toolchain.connection import ClientRefused, RateLimited, ServerError
from plane_toolchain.connection import ToolError
from support_facade_host import ITEM, STARTED, USER
from test_cli import ENV, OTHER, PROJECT, W1, W2
from test_facade import unit_core

TODO = "00000000-0000-0000-0000-0000000000c1"
DOING = "00000000-0000-0000-0000-0000000000c2"
ALPHA = "00000000-0000-0000-0000-0000000000a1"
BETA = "00000000-0000-0000-0000-0000000000a2"
ADA = "00000000-0000-0000-0000-0000000000b1"
GRACE = "00000000-0000-0000-0000-0000000000b2"
IDS = {"project_id": PROJECT, "workitem_id": OTHER}
WRITES = {"update", "manage_label", "manage_assignee"}


class Host:
    """A stateful hosted server: one task, two parent candidates, states, labels, members."""

    def __init__(self, fail=None, **task):
        self.calls = []
        self.fail = dict(fail or {})
        self.task = dict(
            id=OTHER,
            project=PROJECT,
            name="Old",
            state=TODO,
            priority="low",
            labels=[ALPHA],
            assignees=[GRACE],
            parent=None,
        )
        self.task.update(task)
        self.others = {
            W1: {"id": W1, "project": PROJECT, "parent": None},
            W2: {"id": W2, "project": PROJECT, "parent": None},
        }

    @asynccontextmanager
    async def connect(self, env=None):
        yield self.call

    async def call(self, tool, args):
        self.calls.append((tool, deepcopy(args)))
        action = args.get("action")
        if (tool, action) in self.fail:
            raise self.fail.pop((tool, action))
        if tool == "state":
            return {"results": [{"id": TODO, "name": "Todo"}, {"id": DOING, "name": "Doing"}]}
        if tool == "label":
            return {"results": [{"id": ALPHA, "name": "alpha"}, {"id": BETA, "name": "beta"}]}
        if tool == "member" and action == "list_project":
            rows = [{"id": ADA, "display_name": "Ada"}, {"id": GRACE, "display_name": "Grace"}]
            return {"results": rows}
        if tool == "member" and action == "me":
            return {"id": ADA, "display_name": "Ada"}
        assert tool == "workitem"
        if action == "retrieve" and args["workitem_id"] != OTHER:
            return deepcopy(self.others[args["workitem_id"]])
        if action == "retrieve":
            keys = args["fields"].split(",") if "fields" in args else list(self.task)
            return {key: deepcopy(self.task[key]) for key in keys if key in self.task}
        if action == "update":
            self.task.update({k: v for k, v in args.items() if k not in {"action", *IDS}})
            return {}
        if action == "manage_label":
            labels = set(self.task["labels"] or []) - {args.get("remove_label_id")}
            self.task["labels"] = sorted(labels | ({args["add_label_id"]} - {None}))
            return None
        if action == "manage_assignee":
            people = set(self.task["assignees"] or []) - {args.get("remove_user_id")}
            self.task["assignees"] = sorted(people | ({args.get("add_user_id")} - {None}))
            return None
        raise AssertionError(f"unexpected {tool} {action}")

    def writes(self):
        return [args for tool, args in self.calls if args.get("action") in WRITES]


def run(host, tmp_path, *argv):
    out, err = io.StringIO(), io.StringIO()
    code = main(
        ["task", "update", OTHER, *argv],
        env=ENV,
        root=tmp_path,
        connect=host.connect,
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue()


KINDS = {
    "fields": ["--state", "Doing", "--name", "New"],
    "labels": ["--add-label", "beta", "--remove-label", "alpha"],
    "assignees": ["--assign", "Ada"],
    "parent": ["--parent", W1],
}
UPDATE = {"action": "update", **IDS}
EXPECTED = {
    "fields": [{**UPDATE, "name": "New", "state": DOING}],
    "labels": [{"action": "manage_label", **IDS, "add_label_id": BETA, "remove_label_id": ALPHA}],
    "assignees": [{"action": "manage_assignee", **IDS, "add_user_id": ADA}],
    "parent": [{**UPDATE, "parent": W1}],
}
STORED = {
    "fields": {"name": "New", "state": DOING},
    "labels": {"labels": [BETA]},
    "assignees": {"assignees": [{"id": ADA, "display_name": None}, GRACE]},
    "parent": {"parent": W1},
}
PAIRS = [
    ("fields", "labels"),
    ("fields", "assignees"),
    ("fields", "parent"),
    ("labels", "assignees"),
    ("labels", "parent"),
    ("assignees", "parent"),
    ("fields", "labels", "assignees", "parent"),
]


def expected_writes(kinds):
    """The documented write order: fields and parent in one update, labels, then assignees."""
    update = {}
    for kind in ("fields", "parent"):
        if kind in kinds:
            update.update(EXPECTED[kind][0])
    writes = [update] if update else []
    for kind in ("labels", "assignees"):
        if kind in kinds:
            writes += EXPECTED[kind]
    return writes


@pytest.mark.parametrize("kinds", PAIRS, ids="+".join)
def test_combined_update_writes_in_order_and_reads_back_once(tmp_path, kinds):
    host = Host()
    argv = [arg for kind in kinds for arg in KINDS[kind]]
    code, out, err = run(host, tmp_path, *argv)
    assert code == 0, err
    assert host.writes() == expected_writes(kinds)
    task_reads = [
        args
        for tool, args in host.calls
        if args.get("action") == "retrieve" and args.get("workitem_id") == OTHER
    ]
    assert len(task_reads) == 2
    assert task_reads[-1]["fields"].startswith("id,")
    result = json.loads(out)
    assert result["id"] == OTHER
    for kind in kinds:
        for field, value in STORED[kind].items():
            stored = result[field]
            if field == "assignees":
                assert {v["id"] if isinstance(v, dict) else v for v in stored} == {ADA, GRACE}
            else:
                assert stored == value


def test_assign_and_unassign_together_send_both_and_drop_neither(tmp_path):
    host = Host()
    code, out, err = run(host, tmp_path, "--assign", "Ada", "--unassign", "Grace")
    assert code == 0, err
    assert host.writes() == [
        {"action": "manage_assignee", **IDS, "add_user_id": ADA},
        {"action": "manage_assignee", **IDS, "remove_user_id": GRACE},
    ]
    assert host.task["assignees"] == [ADA]


def test_changes_already_in_place_are_not_written(tmp_path):
    host = Host(labels=[BETA], assignees=[ADA])
    code, _, err = run(host, tmp_path, "--add-label", "beta", "--assign", "Ada", "--state", "Doing")
    assert code == 0, err
    assert host.writes() == [{**UPDATE, "state": DOING}]


def test_clear_parent_combines_with_a_priority_change(tmp_path):
    host = Host(parent=W2)
    code, out, err = run(host, tmp_path, "--clear-parent", "--priority", "high")
    assert code == 0, err
    assert host.writes() == [{**UPDATE, "priority": "high", "parent": None}]
    assert json.loads(out)["parent"] is None


@pytest.mark.parametrize(
    "argv,word",
    [
        (["--state", "Nowhere", "--assign", "Ada"], "Nowhere"),
        (["--add-label", "gamma", "--state", "Doing"], "gamma"),
        (["--assign", "Nobody", "--add-label", "beta"], "Nobody"),
        (["--parent", "00000000-0000-0000-0000-0000000000ff", "--name", "X"], "not found"),
    ],
)
def test_an_unknown_name_is_refused_before_any_write(tmp_path, argv, word):
    host = Host()
    host.others["00000000-0000-0000-0000-0000000000ff"] = {"id": W2}
    code, _, err = run(host, tmp_path, *argv)
    assert code == 2 and word in err
    assert host.writes() == []


def test_assign_and_unassign_resolving_to_one_member_are_refused_before_any_write(tmp_path):
    host = Host()
    code, _, err = run(host, tmp_path, "--assign", "me", "--unassign", "Ada")
    assert code == 2 and "same member" in err
    assert host.writes() == []


def test_assign_and_unassign_of_the_same_text_are_refused_before_connecting(tmp_path):
    host = Host()
    code, _, err = run(host, tmp_path, "--assign", "Ada", "--unassign", "ada")
    assert code == 2 and "same member" in err
    assert host.calls == []


@pytest.mark.parametrize(
    "extra", [["--add-label", "beta"], ["--assign", "Ada"], ["--clear-parent"]]
)
@pytest.mark.parametrize("body", [["--html", "x"], ["--section", "Scope", "--md", "- a"]])
def test_a_body_or_section_change_still_stands_alone(tmp_path, extra, body):
    host = Host()
    code, _, err = run(host, tmp_path, *extra, *body)
    assert code == 2 and "cannot be combined" in err
    assert host.calls == []


def test_a_refused_write_reports_what_was_applied_and_what_was_not(tmp_path):
    host = Host(fail={("workitem", "manage_label"): ClientRefused(400)})
    argv = ["--state", "Doing", "--add-label", "beta", "--assign", "Ada"]
    code, _, err = run(host, tmp_path, *argv)
    assert code == 5
    assert "applied state" in err
    assert "add_label refused, not applied" in err
    assert "not attempted assign" in err
    assert [w["action"] for w in host.writes()] == ["update", "manage_label"]


def test_an_unknown_outcome_is_reported_and_never_retried(tmp_path):
    host = Host(fail={("workitem", "update"): ServerError(502)})
    code, _, err = run(host, tmp_path, "--name", "New", "--assign", "Ada")
    assert code == 5
    assert "applied nothing" in err and "name outcome unknown" in err
    assert "not attempted assign" in err
    assert [w["action"] for w in host.writes()] == ["update"]


def test_a_failed_final_readback_reports_the_changes_as_sent_but_unconfirmed(tmp_path):
    host = Host()
    reads = []

    async def call(tool, args):
        if args.get("action") == "retrieve" and args.get("workitem_id") == OTHER:
            reads.append(args)
            if len(reads) == 2:
                raise ServerError(503)
        return await Host.call(host, tool, args)

    host.call = call
    code, _, err = run(host, tmp_path, "--state", "Doing", "--assign", "Ada")
    assert code == 5
    assert "applied state, assign" in err and "nothing is confirmed" in err


def test_a_readback_that_disagrees_names_the_unconfirmed_field(tmp_path):
    host = Host()
    original = host.call

    async def call(tool, args):
        result = await original(tool, args)
        if args.get("action") == "manage_label":
            host.task["labels"] = [ALPHA]
        return result

    host.call = call
    code, _, err = run(host, tmp_path, "--add-label", "beta", "--state", "Doing")
    assert code == 5 and "not confirmed by readback labels" in err


def test_the_facade_applies_a_combined_update_in_one_call(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            result = await core.execute(
                "task", "update", {"ref": ITEM, "state": "In Progress", "assign": "me"}
            )
        writes = [c["arguments"] for c in host.calls if c["arguments"].get("action") in WRITES]
        assert [a["action"] for a in writes] == ["update", "manage_assignee"]
        assert host.item["state"] == STARTED and host.item["assignees"] == [USER]
        return result

    result = asyncio.run(go())
    assert "assignees" in str(result) and STARTED in str(result)


def test_the_facade_passes_the_partial_message_on(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        original = host.call

        async def call(name, arguments):
            if arguments.get("action") == "manage_assignee":
                raise ClientRefused(400)
            return await original(name, arguments)

        host.call = call  # type: ignore[method-assign]
        async with core:
            with pytest.raises(ToolError, match="applied state; assign refused, not applied"):
                await core.execute(
                    "task", "update", {"ref": ITEM, "state": "In Progress", "assign": "me"}
                )

    asyncio.run(go())


# Settling uncertain writes by reading the field back (PTC-362).


class Lossy(Host):
    """A host whose first write to a field raises, and that stores it or not as told."""

    def __init__(self, *, stored, **task):
        super().__init__(**task)
        self.stored = stored

    async def call(self, tool, args):
        action = args.get("action")
        if action in WRITES and not getattr(self, "raised", False):
            self.raised = True
            if self.stored:
                await super().call(tool, args)
            else:
                self.calls.append((tool, deepcopy(args)))
            raise RateLimited(1)
        return await super().call(tool, args)


SETTLE = {
    "state": (["--state", "Doing"], {"state": DOING}),
    "label": (["--add-label", "beta"], {"labels": sorted([ALPHA, BETA])}),
    "assignee": (["--assign", "Ada"], {"assignees": sorted([ADA, GRACE])}),
    "parent": (["--parent", W1], {"parent": W1}),
}


def attempts(host):
    return [args for tool, args in host.calls if args.get("action") in WRITES]


@pytest.mark.parametrize("kind", SETTLE)
def test_stored_change_after_a_429_is_reported_without_repeating_the_write(tmp_path, kind):
    argv, stored = SETTLE[kind]
    host = Lossy(stored=True)
    code, out, err = run(host, tmp_path, *argv)
    assert code == 0, err
    assert len(attempts(host)) == 1
    assert {k: host.task[k] for k in stored} == stored


@pytest.mark.parametrize("kind", SETTLE)
def test_missing_change_after_a_429_is_retried_exactly_once(tmp_path, kind):
    argv, stored = SETTLE[kind]
    host = Lossy(stored=False)
    code, out, err = run(host, tmp_path, *argv)
    assert code == 0, err
    assert len(attempts(host)) == 2
    assert {k: host.task[k] for k in stored} == stored


def test_a_failed_check_read_returns_the_uncertain_error(tmp_path):
    host = Lossy(stored=True)
    real = host.call

    async def call(tool, args):
        if args.get("action") == "retrieve" and getattr(host, "raised", False):
            raise ToolError("Plane MCP tool failed; remote outcome must be checked")
        return await real(tool, args)

    host.call = call
    code, _, err = run(host, tmp_path, "--add-label", "beta")
    assert code == 4
    assert "rate limit" in err
    assert len(attempts(host)) == 1


def test_a_value_that_is_neither_old_nor_new_is_returned_uncertain(tmp_path):
    host = Lossy(stored=False)
    real = host.call

    async def call(tool, args):
        result = await real(tool, args)
        if args.get("action") == "retrieve" and getattr(host, "raised", False):
            return {**result, "state": "00000000-0000-0000-0000-0000000000ff"}
        return result

    host.call = call
    code, _, err = run(host, tmp_path, "--state", "Doing", "--assign", "Ada")
    assert code == 5
    assert len(attempts(host)) == 1


def test_a_refusal_is_never_settled(tmp_path):
    host = Host(fail={("workitem", "update"): ClientRefused(422)})
    code, _, _ = run(host, tmp_path, "--state", "Doing")
    assert code == 4
    assert len(attempts(host)) == 1


def test_a_long_rate_limit_wait_is_not_waited_for(tmp_path):
    host = Host(fail={("workitem", "update"): RateLimited(600)})
    code, _, _ = run(host, tmp_path, "--state", "Doing")
    assert code == 4
    assert [a["action"] for _, a in host.calls if a.get("action") == "retrieve"] == ["retrieve"]


def test_names_and_bodies_are_not_settled(tmp_path):
    host = Host(fail={("workitem", "update"): RateLimited(1)})
    code, _, _ = run(host, tmp_path, "--name", "New")
    assert code != 0
    assert len(attempts(host)) == 1
    assert not any(a.get("action") == "retrieve" for _, a in host.calls[-1:])


def test_an_unresolved_rate_limit_in_a_combined_update_is_an_unknown_outcome(tmp_path):
    host = Host()
    real = host.call

    async def call(tool, args):
        if args.get("action") == "manage_label":
            host.calls.append((tool, deepcopy(args)))
            raise RateLimited(1)
        return await real(tool, args)

    host.call = call
    code, _, err = run(host, tmp_path, "--state", "Doing", "--add-label", "beta")
    assert code == 5
    assert "applied state" in err and "add_label outcome unknown" in err
    # The read proved the old value, so the write was repeated once and then given up.
    assert [w["action"] for w in host.writes()] == ["update", "manage_label", "manage_label"]
