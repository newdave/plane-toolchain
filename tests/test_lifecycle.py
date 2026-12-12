"""Lifecycle transitions preserve unrelated task data and recover partial writes."""

import asyncio
from copy import deepcopy

import pytest
from plane_toolchain import lifecycle
from plane_toolchain.cli_commands import ReadbackError, UsageError

PROJECT = "00000000-0000-0000-0000-000000000001"
TASK = "00000000-0000-0000-0000-000000000002"
STATES = [
    {"id": "active", "name": "In Progress", "group": "started"},
    {"id": "backlog", "name": "Backlog", "group": "backlog"},
    {"id": "done", "name": "Done", "group": "completed"},
]


class Hosted:
    def __init__(self, **changes):
        self.item = dict(
            id=TASK,
            project=PROJECT,
            state="backlog",
            start_date=None,
            target_date="2027-01-01",
            labels=["other"],
            updated_at="snapshot",
        )
        self.item.update(changes)
        self.calls = []
        self.comments = []
        self.fail_state_once = False
        self.omit = None
        self.revision = 0

    async def call(self, name, args):
        self.calls.append((name, deepcopy(args)))
        action = args["action"]
        if name == "state":
            return {"results": STATES, "next_page_results": False}
        if name == "label":
            return {
                "results": [{"id": "waiting", "name": "awaiting-decision"}],
                "next_page_results": False,
            }
        if name == "workitem_comment":
            if action == "list":
                return {"results": self.comments, "next_page_results": False}
            comment = dict(args, id="comment")
            self.comments.append(comment)
            return comment
        if action == "manage_label":
            self.revision += 1
            self.item["updated_at"] = f"snapshot-{self.revision}"
            self.item["labels"] = [
                x for x in self.item["labels"] if x != args.get("remove_label_id")
            ]
            if args.get("add_label_id") and args["add_label_id"] not in self.item["labels"]:
                self.item["labels"].append(args["add_label_id"])
            return None
        if action == "update":
            if self.fail_state_once:
                self.fail_state_once = False
                raise RuntimeError("interrupted update")
            self.revision += 1
            self.item["updated_at"] = f"snapshot-{self.revision}"
            self.item.update(
                {k: v for k, v in args.items() if k not in {"action", "project_id", "workitem_id"}}
            )
            result = deepcopy(self.item)
            if self.omit:
                result.pop(self.omit, None)
            return result
        return deepcopy(self.item)


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(lifecycle, "today", lambda: "2026-12-05")


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize(
    "stored,expected",
    [
        (None, "2026-12-05"),
        ("2027-01-01", "2026-12-05"),
        ("2026-12-05", "2026-12-05"),
        ("2026-01-01", "2026-01-01"),
    ],
)
def test_start_preserves_earlier_dates_and_uses_one_item_read_and_write(stored, expected):
    host = Hosted(start_date=stored)
    result = run(lifecycle.LifecycleSession(host.call).start(PROJECT, TASK))
    assert host.item["state"] == "active" and host.item["start_date"] == expected
    calls = [a for n, a in host.calls if n == "workitem"]
    assert [a["action"] for a in calls] == ["retrieve", "update"]
    assert "started" in result
    assert host.item["target_date"] == "2027-01-01"


def test_start_already_complete_has_no_write():
    host = Hosted(state="active", start_date="2026-01-01")
    assert run(lifecycle.LifecycleSession(host.call).start(PROJECT, TASK)) == f"{TASK} unchanged"
    assert all(a["action"] != "update" for _, a in host.calls)


def test_identifier_is_resolved_in_one_item_read():
    host = Hosted()
    run(lifecycle.LifecycleSession(host.call).start(PROJECT, "PTC-7", explicit=PROJECT))
    reads = [a for n, a in host.calls if n == "workitem" and a["action"].startswith("retrieve")]
    assert len(reads) == 1 and reads[0]["action"] == "retrieve_by_identifier"


@pytest.mark.parametrize(
    "method,kwargs",
    [
        ("start", {}),
        ("pause", dict(done="done", remaining="remaining", next_step="next")),
        ("block", dict(question="Why?", options=["A", "B"])),
        ("unblock", {}),
        ("finish", dict(done=True)),
    ],
)
def test_conflict_refuses_every_write(method, kwargs):
    host = Hosted(state="active")
    with pytest.raises(lifecycle.ConflictError):
        run(
            getattr(lifecycle.LifecycleSession(host.call), method)(
                PROJECT, TASK, if_unchanged_since="older", **kwargs
            )
        )
    assert all(a["action"].startswith("retrieve") for _, a in host.calls)


def test_pause_comment_is_escaped_and_retry_reuses_it_after_state_failure():
    host = Hosted(state="active")
    host.fail_state_once = True
    session = lifecycle.LifecycleSession(host.call)
    kwargs = dict(done="<script>", remaining="A&B", next_step="Next")
    with pytest.raises(RuntimeError):
        run(session.pause(PROJECT, TASK, **kwargs))
    run(session.pause(PROJECT, TASK, **kwargs))
    assert len(host.comments) == 1
    assert "&lt;script&gt;" in host.comments[0]["comment_html"]
    assert "A&amp;B" in host.comments[0]["comment_html"]
    assert host.item["state"] == "backlog"


def test_block_adds_only_its_label_and_retry_completes_state_without_duplicate_comment():
    host = Hosted(state="active")
    host.fail_state_once = True
    session = lifecycle.LifecycleSession(host.call)
    kwargs = dict(question="Question?", options=["One", "Two"])
    with pytest.raises(RuntimeError):
        run(session.block(PROJECT, TASK, **kwargs))
    assert host.item["labels"] == ["other", "waiting"]
    run(session.block(PROJECT, TASK, **kwargs))
    assert host.item["state"] == "backlog" and len(host.comments) == 1
    assert run(session.block(PROJECT, TASK, **kwargs)) == f"{TASK} unchanged"


def test_block_on_backlog_still_posts_missing_question_and_adds_label():
    host = Hosted()
    run(
        lifecycle.LifecycleSession(host.call).block(
            PROJECT, TASK, question="Question?", options=["A", "B"]
        )
    )
    assert len(host.comments) == 1 and host.item["labels"] == ["other", "waiting"]


def test_block_keep_active_and_unblock_preserve_state_and_other_labels():
    host = Hosted(state="active")
    session = lifecycle.LifecycleSession(host.call)
    run(session.block(PROJECT, TASK, question="Question?", options=["A", "B"], keep_active=True))
    assert host.item["state"] == "active"
    run(session.unblock(PROJECT, TASK))
    assert host.item["state"] == "active" and host.item["labels"] == ["other"]
    assert run(session.unblock(PROJECT, TASK)) == f"{TASK} unchanged"


@pytest.mark.parametrize("done,state", [(False, "active"), (True, "done")])
def test_finish_sets_today_reports_previous_date_and_only_moves_state_when_requested(done, state):
    host = Hosted(state="active")
    result = run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=done))
    assert host.item["target_date"] == "2026-12-05" and host.item["state"] == state
    assert "2027-01-01" in result
    assert (
        run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=done))
        == f"{TASK} unchanged"
    )


def workitem_actions(host):
    return [a["action"] for n, a in host.calls if n == "workitem"]


def test_missing_written_field_is_proved_by_one_limited_readback():
    host = Hosted()
    host.omit = "state"
    run(lifecycle.LifecycleSession(host.call).start(PROJECT, TASK))
    assert workitem_actions(host) == ["retrieve", "update", "retrieve"]
    assert host.calls[-1][1]["fields"] == "state,start_date"


def test_null_written_field_is_proved_by_readback_and_mismatch_is_refused():
    host = Hosted()

    async def call(name, args):
        result = await host.call(name, args)
        if args["action"] == "update":
            result["state"] = None
        return result

    run(lifecycle.LifecycleSession(call).start(PROJECT, TASK))
    assert workitem_actions(host) == ["retrieve", "update", "retrieve"]

    lying_host = Hosted()

    async def lying(name, args):
        result = await lying_host.call(name, args)
        if args["action"] == "update":
            result["state"] = None
            lying_host.item["state"] = "backlog"
        return result

    with pytest.raises(ReadbackError):
        run(lifecycle.LifecycleSession(lying).finish(PROJECT, TASK, done=True))


def test_complete_matching_response_needs_no_readback_and_wrong_value_is_refused():
    host = Hosted()
    run(lifecycle.LifecycleSession(host.call).start(PROJECT, TASK))
    assert workitem_actions(host) == ["retrieve", "update"]

    async def wrong(name, args):
        result = await host.call(name, args)
        if args["action"] == "update":
            result["start_date"] = "2000-01-01"
        return result

    wrong_host = Hosted()
    host = wrong_host
    with pytest.raises(ReadbackError):
        run(lifecycle.LifecycleSession(wrong).start(PROJECT, TASK))


def test_comparison_normalises_nested_state_labels_and_timestamps():
    compare = lifecycle.LifecycleSession.compare
    result = {"state": {"id": "x"}, "target_date": "2026-12-05T00:00:00Z", "labels": [{"id": "a"}]}
    changes = {"state": "x", "target_date": "2026-12-05", "labels": ["a"]}
    assert compare(result, changes) is True
    assert compare({**result, "labels": [{"id": "b"}]}, changes) is False
    assert compare({**result, "state": {"id": None}}, changes) is False
    assert compare({**result, "state": None}, changes) is None


def test_state_name_match_group_fallback_and_ambiguity():
    async def states(name, args):
        return {
            "results": [
                {"id": "a", "name": "Doing", "group": "started"},
                {"id": "b", "name": "In Progress", "group": "started"},
            ]
        }

    session = lifecycle.LifecycleSession(states)
    assert run(session.state_for(PROJECT, "in progress", "started")) == "b"
    with pytest.raises(UsageError, match="Doing.*In Progress"):
        run(session.state_for(PROJECT, "Missing", "started"))


def test_no_transition_overwrites_unrelated_fields():
    host = Hosted(state="active")
    run(
        lifecycle.LifecycleSession(host.call).block(PROJECT, TASK, question="Q", options=["A", "B"])
    )
    for _, args in host.calls:
        assert not {"description_html", "assignees", "labels"}.intersection(args)


def test_block_records_missing_question_even_when_label_and_state_already_match():
    host = Hosted(labels=["waiting", "other"])
    session = lifecycle.LifecycleSession(host.call)
    assert "blocked" in run(session.block(PROJECT, TASK, question="Q?", options=["A", "B"]))
    assert len(host.comments) == 1
    assert (
        run(session.block(PROJECT, TASK, question="Q?", options=["A", "B"])) == f"{TASK} unchanged"
    )


def test_pause_already_in_backlog_still_records_missing_progress_once():
    host = Hosted()
    session = lifecycle.LifecycleSession(host.call)
    args = dict(done="A", remaining="B", next_step="C")
    run(session.pause(PROJECT, TASK, **args))
    assert len(host.comments) == 1
    assert run(session.pause(PROJECT, TASK, **args)) == f"{TASK} unchanged"


def test_state_group_fallback_and_missing_label_are_explicit():
    async def call(name, args):
        return {"results": [{"id": "a", "name": "Doing", "group": "started"}]}

    session = lifecycle.LifecycleSession(call)
    assert run(session.state_for(PROJECT, "In Progress", "started")) == "a"
    with pytest.raises(UsageError, match="label awaiting-decision not found"):
        run(session.label_id(PROJECT))


def test_update_without_returned_object_uses_one_readback():
    host = Hosted()

    async def call(name, args):
        result = await host.call(name, args)
        return None if args["action"] == "update" else result

    run(lifecycle.LifecycleSession(call).start(PROJECT, TASK))
    assert [a["action"] for n, a in host.calls if n == "workitem"] == [
        "retrieve",
        "update",
        "retrieve",
    ]


def test_comment_without_returned_object_uses_one_list_readback():
    host = Hosted(state="active")

    async def call(name, args):
        result = await host.call(name, args)
        return None if name == "workitem_comment" and args["action"] == "create" else result

    run(
        lifecycle.LifecycleSession(call).pause(
            PROJECT, TASK, done="A", remaining="B", next_step="C"
        )
    )
    assert len(host.comments) == 1


def test_mismatched_project_is_refused_before_writes():
    host = Hosted(project="00000000-0000-0000-0000-000000000099")
    with pytest.raises(UsageError, match="not in the --project"):
        run(lifecycle.LifecycleSession(host.call).start(PROJECT, "PTC-7", explicit=PROJECT))
    assert len(host.calls) == 1


def test_missing_label_readback_is_refused():
    host = Hosted(labels=["waiting"])

    async def call(name, args):
        result = await host.call(name, args)
        if args.get("fields") == "labels":
            return {}
        return result

    with pytest.raises(ReadbackError):
        run(lifecycle.LifecycleSession(call).unblock(PROJECT, TASK))


def test_same_pause_text_in_a_later_cycle_gets_a_new_comment():
    host = Hosted(state="active")
    session = lifecycle.LifecycleSession(host.call)
    args = dict(done="A", remaining="B", next_step="C")
    run(session.pause(PROJECT, TASK, **args))
    run(session.start(PROJECT, TASK))
    run(session.pause(PROJECT, TASK, **args))
    assert len(host.comments) == 2


def test_same_block_question_after_unblocking_gets_a_new_comment():
    host = Hosted(state="active")
    session = lifecycle.LifecycleSession(host.call)
    args = dict(question="Q", options=["A", "B"])
    run(session.block(PROJECT, TASK, **args))
    run(session.unblock(PROJECT, TASK))
    run(session.start(PROJECT, TASK))
    run(session.block(PROJECT, TASK, **args))
    assert len(host.comments) == 2


def test_identifier_without_a_project_fails_closed():
    host = Hosted(project=None)
    with pytest.raises(ReadbackError):
        run(lifecycle.LifecycleSession(host.call).start(PROJECT, "PTC-7"))
    assert len(host.calls) == 1


def test_comment_response_must_confirm_retry_metadata():
    host = Hosted(state="active")

    async def call(name, args):
        result = await host.call(name, args)
        if name == "workitem_comment" and args["action"] == "create":
            result.pop("external_id")
        return result

    with pytest.raises(ReadbackError):
        run(
            lifecycle.LifecycleSession(call).pause(
                PROJECT, TASK, done="A", remaining="B", next_step="C"
            )
        )
    assert host.item["state"] == "active"


RELEASE = "00000000-0000-0000-0000-000000000003"


class WithRelease(Hosted):
    """A task and the next release's task, with blocked_by relations."""

    def __init__(self, release_state="backlog", **changes):
        super().__init__(**changes)
        self.release = dict(
            id=RELEASE, project=PROJECT, state=release_state, start_date=None, target_date=None
        )
        self.blocked_by = {}
        self.fail_finish_once = False

    async def call(self, name, args):
        if name == "workitem_relation":
            self.calls.append((name, deepcopy(args)))
            rows = self.blocked_by.setdefault(args["workitem_id"], [])
            if args["action"] == "create":
                rows.extend(i for i in args["workitem_ids"] if i not in rows)
                return None
            return {
                "dependencies": {"blocked_by": [{"id": i, "project_id": PROJECT} for i in rows]}
            }
        if name == "workitem" and args.get("workitem_id") == RELEASE:
            self.calls.append((name, deepcopy(args)))
            if args["action"] != "retrieve":
                raise AssertionError("the release task must never be written")
            return deepcopy(self.release)
        if self.fail_finish_once and args.get("action") == "update":
            self.fail_finish_once = False
            raise RuntimeError("interrupted update")
        return await super().call(name, args)


def test_finish_with_release_links_it_and_never_starts_the_release():
    host = WithRelease(state="active")
    result = run(
        lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE)
    )
    assert host.item["state"] == "done"
    assert host.blocked_by[RELEASE] == [TASK]
    assert host.release["state"] == "backlog" and host.release["start_date"] is None
    assert result.endswith(f"; release {RELEASE} is blocked by it")
    creates = [a for n, a in host.calls if n == "workitem_relation" and a["action"] == "create"]
    again = run(
        lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE)
    )
    assert again == f"{TASK} unchanged; release {RELEASE} is blocked by it"
    assert [
        a for n, a in host.calls if n == "workitem_relation" and a["action"] == "create"
    ] == creates


def test_finish_links_the_release_before_done_so_a_rerun_completes():
    host = WithRelease(state="active")
    host.fail_finish_once = True
    with pytest.raises(RuntimeError):
        run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE))
    assert host.blocked_by[RELEASE] == [TASK] and host.item["state"] == "active"
    run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE))
    assert host.item["state"] == "done" and host.blocked_by[RELEASE] == [TASK]


def test_finish_refuses_a_release_link_that_would_make_a_cycle():
    host = WithRelease(state="active")
    middle = "00000000-0000-0000-0000-000000000004"
    host.blocked_by[TASK] = [middle]
    host.blocked_by[middle] = [RELEASE]
    with pytest.raises(UsageError, match="cycle"):
        run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE))
    assert host.item["state"] == "active" and host.blocked_by.get(RELEASE, []) == []
    listed = [a["workitem_id"] for n, a in host.calls if n == "workitem_relation"]
    assert sorted(listed) == sorted([RELEASE, TASK, middle, RELEASE])


def test_finish_refuses_a_release_task_in_another_project():
    host = WithRelease(state="active")
    host.release["project"] = "00000000-0000-0000-0000-000000000009"
    with pytest.raises(UsageError, match="must be in the task's project"):
        run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE))
    assert host.item["state"] == "active" and host.blocked_by.get(RELEASE, []) == []


@pytest.mark.parametrize(
    "kwargs,state,message",
    [
        ({"done": False, "release": RELEASE}, "backlog", "release needs done"),
        ({"done": True, "release": TASK}, "backlog", "its own release task"),
        (
            {"done": True, "release": RELEASE},
            "done",
            "is closed; link the task for the next release",
        ),
    ],
)
def test_finish_refuses_a_bad_release_before_any_write(kwargs, state, message):
    host = WithRelease(release_state=state, state="active")
    with pytest.raises(UsageError, match=message):
        run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, **kwargs))
    assert host.item["state"] == "active" and host.blocked_by.get(RELEASE, []) == []
    assert "update" not in workitem_actions(host)
