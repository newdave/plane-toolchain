"""Lifecycle transitions preserve unrelated task data and recover partial writes."""

import asyncio
from copy import deepcopy

import pytest
from plane_toolchain import lifecycle
from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import ReadbackError

PROJECT = "00000000-0000-0000-0000-000000000001"
TASK = "00000000-0000-0000-0000-000000000002"
STATES = [
    {"id": "active", "name": "In Progress", "group": "started"},
    {"id": "backlog", "name": "Backlog", "group": "backlog"},
    {"id": "done", "name": "Done", "group": "completed"},
]


def sparse(comment):
    """A comment as hosted create responses and list rows carry it: no external identity."""
    return {k: v for k, v in comment.items() if k not in {"external_source", "external_id"}}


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
            # Hosted Plane leaves the external identity out of create responses and list rows,
            # and returns it only from a retrieve of one comment.
            if action == "list":
                rows = [sparse(comment) for comment in self.comments]
                return {"results": rows, "next_page_results": False}
            if action == "retrieve":
                return next(c for c in self.comments if c["id"] == args["comment_id"])
            number = len(self.comments) + 1
            comment = dict(args, id="comment" if number == 1 else f"comment-{number}")
            self.comments.append(comment)
            return sparse(comment)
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
    assert result["outcome"] == "started" and result["start_date"] == expected
    assert host.item["target_date"] == "2027-01-01"


def test_start_already_complete_has_no_write():
    host = Hosted(state="active", start_date="2026-01-01")
    assert run(lifecycle.LifecycleSession(host.call).start(PROJECT, TASK)) == {
        "task": TASK,
        "id": TASK,
        "outcome": "unchanged",
        "state": {"name": "In Progress", "group": "started"},
        "start_date": "2026-01-01",
    }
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
    assert run(session.block(PROJECT, TASK, **kwargs))["outcome"] == "unchanged"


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
    assert run(session.unblock(PROJECT, TASK))["outcome"] == "unchanged"


@pytest.mark.parametrize("done,state", [(False, "active"), (True, "done")])
def test_finish_sets_today_reports_previous_date_and_only_moves_state_when_requested(done, state):
    host = Hosted(state="active")
    result = run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=done))
    assert host.item["target_date"] == "2026-12-05" and host.item["state"] == state
    assert result["previous_target_date"] == "2027-01-01"
    assert (
        run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=done))["outcome"]
        == "unchanged"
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
    assert (
        run(session.block(PROJECT, TASK, question="Q?", options=["A", "B"]))["outcome"] == "blocked"
    )
    assert len(host.comments) == 1
    assert (
        run(session.block(PROJECT, TASK, question="Q?", options=["A", "B"]))["outcome"]
        == "unchanged"
    )


def test_pause_already_in_backlog_still_records_missing_progress_once():
    host = Hosted()
    session = lifecycle.LifecycleSession(host.call)
    args = dict(done="A", remaining="B", next_step="C")
    run(session.pause(PROJECT, TASK, **args))
    assert len(host.comments) == 1
    assert run(session.pause(PROJECT, TASK, **args))["outcome"] == "unchanged"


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
        if name == "workitem_comment" and args["action"] == "retrieve":
            result = {k: v for k, v in result.items() if k != "external_id"}
        return result

    with pytest.raises(ReadbackError):
        run(
            lifecycle.LifecycleSession(call).pause(
                PROJECT, TASK, done="A", remaining="B", next_step="C"
            )
        )
    assert host.item["state"] == "active"


CALLS = {
    "start": [("workitem", "retrieve"), ("state", "list"), ("workitem", "update")],
    "pause": [
        ("workitem", "retrieve"),
        ("state", "list"),
        ("workitem_comment", "list"),
        ("workitem_comment", "create"),
        ("workitem_comment", "retrieve"),
        ("workitem", "update"),
    ],
    "block": [
        ("workitem", "retrieve"),
        ("label", "list"),
        ("state", "list"),
        ("workitem_comment", "list"),
        ("workitem_comment", "create"),
        ("workitem_comment", "retrieve"),
        ("workitem", "manage_label"),
        ("workitem", "update"),
        ("workitem", "retrieve"),
    ],
    "block_keep": [
        ("workitem", "retrieve"),
        ("label", "list"),
        ("workitem_comment", "list"),
        ("workitem_comment", "create"),
        ("workitem_comment", "retrieve"),
        ("workitem", "manage_label"),
        ("workitem", "retrieve"),
    ],
    "unblock": [
        ("workitem", "retrieve"),
        ("label", "list"),
        ("workitem", "manage_label"),
        ("workitem", "retrieve"),
    ],
    "finish": [("workitem", "retrieve"), ("workitem", "update")],
    "finish_done": [("workitem", "retrieve"), ("state", "list"), ("workitem", "update")],
}
QUESTION = dict(question="Q?", options=["A", "B"])
CASES = {
    "start": ({}, {}),
    "pause": ({}, dict(done="d", remaining="r", next_step="n")),
    "block": ({}, QUESTION),
    "block_keep": ({}, dict(QUESTION, keep_active=True)),
    "unblock": ({"labels": ["waiting", "other"]}, {}),
    "finish": ({}, {}),
    "finish_done": ({}, dict(done=True)),
}


def outcome_of(case):
    item, kwargs = CASES[case]
    host = Hosted(state="active", **item)
    verb = getattr(lifecycle.LifecycleSession(host.call), case.split("_")[0])
    return host, run(verb(PROJECT, TASK, **kwargs))


@pytest.mark.parametrize("case", sorted(CASES))
def test_lifecycle_results_add_no_hosted_request(case):
    host, _ = outcome_of(case)
    assert [(name, args["action"]) for name, args in host.calls] == CALLS[case]


@pytest.mark.parametrize("case", sorted(CASES))
def test_lifecycle_result_is_json_serialisable(case):
    import json

    _, result = outcome_of(case)
    assert json.loads(json.dumps(result)) == result
    assert result["task"] == TASK and result["id"] == TASK


def test_start_reports_the_stored_state_and_start_date():
    _, result = outcome_of("start")
    assert result == {
        "task": TASK,
        "id": TASK,
        "outcome": "started",
        "state": {"name": "In Progress", "group": "started"},
        "start_date": "2026-12-05",
    }


def test_pause_reports_comment_posted():
    _, result = outcome_of("pause")
    assert result["outcome"] == "paused" and result["comment_posted"] is True
    assert result["state"] == {"name": "Backlog", "group": "backlog"}


def test_block_reports_awaiting_decision_comment_and_state():
    _, result = outcome_of("block")
    assert result["outcome"] == "blocked" and result["awaiting_decision"] is True
    assert result["comment_posted"] is True
    assert result["state"] == {"name": "Backlog", "group": "backlog"}


def test_block_keep_active_reports_no_state_and_reads_no_states():
    host, result = outcome_of("block_keep")
    assert "state" not in result and result["awaiting_decision"] is True
    assert all(name != "state" for name, _ in host.calls)


def test_unblock_reports_awaiting_decision_false():
    _, result = outcome_of("unblock")
    assert result == {"task": TASK, "id": TASK, "outcome": "unblocked", "awaiting_decision": False}


def test_finish_reports_previous_target_date_and_done_state():
    _, result = outcome_of("finish_done")
    assert result == {
        "task": TASK,
        "id": TASK,
        "outcome": "finished",
        "target_date": "2026-12-05",
        "previous_target_date": "2027-01-01",
        "state": {"name": "Done", "group": "completed"},
    }


def test_finish_without_previous_target_date_has_no_previous_key():
    host = Hosted(target_date=None)
    result = run(lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK))
    assert result == {"task": TASK, "id": TASK, "outcome": "finished", "target_date": "2026-12-05"}
    assert lifecycle.summary(result) == f"{TASK} finished, target_date 2026-12-05"


def test_identifier_reference_is_echoed_and_id_is_the_uuid():
    host = Hosted()
    result = run(lifecycle.LifecycleSession(host.call).start(PROJECT, "PTC-7", explicit=PROJECT))
    assert result["task"] == "PTC-7" and result["id"] == TASK


def test_state_without_a_cached_name_falls_back_to_its_id():
    async def call(name, args):
        if name == "state":
            return {"results": [{"id": "active", "group": "started", "name": "In Progress"}]}
        return {"id": TASK, "project": PROJECT, "state": "active", "start_date": "2026-01-01"}

    session = lifecycle.LifecycleSession(call)
    assert session.state_view(PROJECT, "elsewhere") == {"id": "elsewhere"}


@pytest.mark.parametrize(
    "result,line",
    [
        ({"task": "T", "outcome": "unchanged"}, "T unchanged"),
        (
            {"task": "T", "outcome": "started", "start_date": "2026-12-05"},
            "T started, start_date 2026-12-05",
        ),
        ({"task": "T", "outcome": "paused"}, "T paused"),
        ({"task": "T", "outcome": "blocked"}, "T blocked"),
        ({"task": "T", "outcome": "unblocked"}, "T unblocked"),
        (
            {"task": "T", "outcome": "finished", "target_date": "D", "previous_target_date": "P"},
            "T finished, target_date D, previous target_date P",
        ),
    ],
)
def test_summary_keeps_the_cli_line(result, line):
    assert lifecycle.summary(result) == line


def test_lower_case_identifier_is_echoed_as_given_for_the_cli_line():
    host = Hosted()
    result = run(lifecycle.LifecycleSession(host.call).start(PROJECT, "ptc-7", explicit=PROJECT))
    assert result["task"] == "ptc-7"
    assert lifecycle.summary(result) == "ptc-7 started, start_date 2026-12-05"


def test_unchanged_start_trims_a_stored_timestamp_to_its_date():
    host = Hosted(state="active", start_date="2026-01-01T00:00:00Z")
    result = run(lifecycle.LifecycleSession(host.call).start(PROJECT, TASK))
    assert result["outcome"] == "unchanged" and result["start_date"] == "2026-01-01"


@pytest.mark.parametrize(
    "case,item,kwargs",
    [
        ("start", {}, {}),
        ("finish", {}, {"done": True}),
        ("unblock", {"labels": ["waiting"]}, {}),
    ],
)
class TestEvidenceComment:
    def verb(self, host, case):
        return getattr(lifecycle.LifecycleSession(host.call), case)

    def test_posts_once_after_the_verified_change_and_reports_its_id(self, case, item, kwargs):
        host = Hosted(**item)
        result = run(self.verb(host, case)(PROJECT, TASK, comment="**Evidence:** PR #1", **kwargs))
        names = [(n, a["action"]) for n, a in host.calls]
        assert names.count(("workitem_comment", "create")) == 1
        assert max(i for i, c in enumerate(names) if c[0] == "workitem") < names.index(
            ("workitem_comment", "create")
        )
        assert result["comment_posted"] is True and result["comment_id"] == "comment"
        assert "<strong>Evidence:</strong>" in host.comments[0]["comment_html"]

    def test_omitted_comment_adds_no_comment_request_or_field(self, case, item, kwargs):
        host = Hosted(**item)
        result = run(self.verb(host, case)(PROJECT, TASK, **kwargs))
        assert not [n for n, _ in host.calls if n == "workitem_comment"]
        assert "comment_id" not in result and "comment_posted" not in result

    def test_failed_comment_after_the_change_is_reported_not_raised(self, case, item, kwargs):
        host = Hosted(**item)
        real = host.call

        async def failing(name, args):
            if name == "workitem_comment" and args["action"] == "create":
                raise RuntimeError("comment down")
            return await real(name, args)

        result = run(
            getattr(lifecycle.LifecycleSession(failing), case)(
                PROJECT, TASK, comment="proof", **kwargs
            )
        )
        assert result["outcome"] != "unchanged"
        assert result["comment_posted"] is False and result["comment_error"] == "RuntimeError"
        assert "do not repeat the change" in lifecycle.summary(result)

    def test_retry_after_failed_comment_posts_it_without_repeating_the_change(
        self, case, item, kwargs
    ):
        host = Hosted(**item)
        real = host.call
        down = [True]

        async def flaky(name, args):
            if name == "workitem_comment" and args["action"] == "create" and down[0]:
                raise RuntimeError("comment down")
            return await real(name, args)

        session = lifecycle.LifecycleSession(flaky)
        verb = getattr(session, case)
        run(verb(PROJECT, TASK, comment="proof", **kwargs))
        down[0] = False
        again = run(verb(PROJECT, TASK, comment="proof", **kwargs))
        assert again["outcome"] == "unchanged" and again["comment_posted"] is True
        assert len(host.comments) == 1

    def test_empty_comment_is_refused_before_any_request(self, case, item, kwargs):
        host = Hosted(**item)
        with pytest.raises(UsageError):
            run(self.verb(host, case)(PROJECT, TASK, comment="  ", **kwargs))
        assert host.calls == []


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
    assert result["outcome"] == "finished"
    assert result["release"] == {"task": RELEASE, "blocked_by": TASK}
    creates = [a for n, a in host.calls if n == "workitem_relation" and a["action"] == "create"]
    again = run(
        lifecycle.LifecycleSession(host.call).finish(PROJECT, TASK, done=True, release=RELEASE)
    )
    assert again["outcome"] == "unchanged" and again["release"]["task"] == RELEASE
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


def test_finish_with_release_and_comment_links_then_changes_state_then_comments():
    host = WithRelease(state="active")
    result = run(
        lifecycle.LifecycleSession(host.call).finish(
            PROJECT, TASK, done=True, release=RELEASE, comment="**Evidence:** PR #1"
        )
    )
    assert result["outcome"] == "finished"
    assert result["release"] == {"task": RELEASE, "blocked_by": TASK}
    assert result["comment_posted"] is True and result["comment_id"] == "comment"
    assert host.blocked_by[RELEASE] == [TASK]
    assert host.item["state"] != "active"
    actions = [(n, a.get("action")) for n, a in host.calls]
    link = actions.index(("workitem_relation", "create"))
    update = actions.index(("workitem", "update"))
    post = actions.index(("workitem_comment", "create"))
    assert link < update < post


def test_a_block_retried_after_its_comment_was_posted_reuses_it_and_completes():
    """The comment is found by its text and proved by a read, as list rows carry no identity."""
    host = Hosted(state="active")
    failures = [RuntimeError("interrupted label write")]

    async def call(name, args):
        if args["action"] == "manage_label" and failures:
            raise failures.pop()
        return await host.call(name, args)

    session = lifecycle.LifecycleSession(call)
    with pytest.raises(RuntimeError):
        run(session.block(PROJECT, TASK, question="Q?", options=["A", "B"]))
    result = run(session.block(PROJECT, TASK, question="Q?", options=["A", "B"]))
    assert result["outcome"] == "blocked" and result["comment_posted"] is False
    assert len(host.comments) == 1 and "waiting" in host.item["labels"]
