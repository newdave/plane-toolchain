"""The shared name resolver picks states and labels within the task's own project."""

import asyncio

import pytest
from plane_toolchain import lifecycle
from plane_toolchain.cli_commands import UsageError
from plane_toolchain.lean_reads import ReadSession
from plane_toolchain.names import NameResolver

PROJECT = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"
S1 = "00000000-0000-0000-0000-0000000000a1"
S2 = "00000000-0000-0000-0000-0000000000a2"
S3 = "00000000-0000-0000-0000-0000000000a3"


class Hosted:
    """Serve per-project lists that a test can change between calls."""

    def __init__(self):
        self.rows = {
            (PROJECT, "state"): [
                {"id": S1, "name": "Backlog", "group": "backlog"},
                {"id": S2, "name": "Done", "group": "completed"},
            ],
            (PROJECT, "label"): [{"id": "l1", "name": "awaiting-decision"}],
            (OTHER, "state"): [{"id": S3, "name": "Backlog", "group": "backlog"}],
        }
        self.calls = []

    async def __call__(self, name, arguments):
        self.calls.append((name, arguments))
        rows = self.rows.get((arguments["project_id"], name), [])
        return {"results": [dict(row) for row in rows], "next_page_results": False}


def run(coroutine):
    return asyncio.run(coroutine)


def test_name_and_uuid_resolve_in_the_tasks_project():
    names = NameResolver(Hosted())
    assert run(names.state_id(PROJECT, "backlog")) == S1
    assert run(names.state_id(PROJECT, S2.upper())) == S2
    assert run(names.state_id(OTHER, "Backlog")) == S3


def test_uuid_from_another_project_is_refused():
    with pytest.raises(UsageError, match="not a state of this project"):
        run(NameResolver(Hosted()).state_id(PROJECT, S3))


def test_unknown_name_lists_the_project_states():
    with pytest.raises(UsageError, match="Unknown state NoSuch.*Backlog, Done"):
        run(NameResolver(Hosted()).state_id(PROJECT, "NoSuch"))


def test_ambiguous_name_lists_candidates():
    host = Hosted()
    host.rows[(PROJECT, "state")].append({"id": S3, "name": "backlog", "group": "unstarted"})
    with pytest.raises(UsageError, match=f"ambiguous.*{S1}.*{S3}"):
        run(NameResolver(host).state_id(PROJECT, "Backlog"))


def test_state_for_stays_inside_its_group():
    host = Hosted()
    host.rows[(PROJECT, "state")] = [
        {"id": S1, "name": "Done", "group": "cancelled"},
        {"id": S2, "name": "Finished", "group": "completed"},
    ]
    assert run(lifecycle.LifecycleSession(host).state_for(PROJECT, "Done", "completed")) == S2


def test_state_for_reports_duplicate_names_within_the_group():
    host = Hosted()
    host.rows[(PROJECT, "state")] = [
        {"id": S1, "name": "Done", "group": "completed"},
        {"id": S2, "name": "done", "group": "completed"},
    ]
    with pytest.raises(UsageError, match="Cannot resolve Done"):
        run(lifecycle.LifecycleSession(host).state_for(PROJECT, "Done", "completed"))


def test_renamed_state_is_found_after_a_cache_miss():
    host = Hosted()
    names = NameResolver(host)
    assert run(names.state_id(PROJECT, "Backlog", fresh=False)) == S1
    host.rows[(PROJECT, "state")][0]["name"] = "Icebox"
    assert run(names.state_id(PROJECT, "Icebox", fresh=False)) == S1
    assert len(host.calls) == 2


def test_both_sessions_share_one_cache():
    host = Hosted()
    names = NameResolver(host)
    reader = ReadSession(host, names)
    life = lifecycle.LifecycleSession(host, names)
    assert run(reader._name(PROJECT, "state", S1)) == "Backlog"
    assert run(life.names.rows(PROJECT, "state")) is names.cache[(PROJECT, "state")]
    assert len(host.calls) == 1


def test_display_refetches_on_a_miss_but_only_once_per_value():
    host = Hosted()
    names = NameResolver(host)
    assert run(names.display(PROJECT, "state", S1)) == "Backlog"
    host.rows[(PROJECT, "state")].append({"id": "new", "name": "Fresh", "group": "started"})
    assert run(names.display(PROJECT, "state", "new")) == "Fresh"
    assert run(names.display(PROJECT, "state", "gone")) == "gone"
    assert run(names.display(PROJECT, "state", "gone")) == "gone"
    assert len(host.calls) == 3


def test_awaiting_decision_label_match_is_exact():
    host = Hosted()
    host.rows[(PROJECT, "label")] = [{"id": "l2", "name": "Awaiting-Decision"}]
    with pytest.raises(UsageError, match="label awaiting-decision not found"):
        run(lifecycle.LifecycleSession(host).label_id(PROJECT))


def test_cached_returns_row_without_a_request():
    host = Hosted()
    names = NameResolver(host)
    run(names.rows(PROJECT, "state"))
    before = len(host.calls)
    assert names.cached(PROJECT, "state", S2.upper()) == {
        "id": S2,
        "name": "Done",
        "group": "completed",
    }
    assert names.cached(PROJECT, "state", "missing") is None
    assert len(host.calls) == before


def test_cached_returns_none_when_not_loaded():
    host = Hosted()
    assert NameResolver(host).cached(PROJECT, "state", S1) is None
    assert host.calls == []
