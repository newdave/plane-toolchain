"""Workspace rename backend snippet: error and guard branches the happy-path suites skip."""

import io
import json
import sys
import types
import pytest
from support_workspace_rename_backend import (
    FakeLive,
    _row_record,
    apply_all,
    make_orm,
    restore,
    row,
    run_check,
    run_op,
    snippet_namespace,
)


def guard_update(orm, key, when, result=0):
    """Make filter(**kw).update(...) report `result` rows for filters where `when(kw)` holds."""
    manager = orm.models[key].all_objects
    original = manager.filter

    def spy(**kw):
        if when(kw):
            return types.SimpleNamespace(update=lambda **_: result)
        return original(**kw)

    manager.filter = spy


def errors(events):
    return [e for e in events if e["event"] == "error"]


def renamed():
    orm = make_orm()
    assert run_op("step_slug", orm)[0]
    return orm


def test_unknown_op_is_reported_and_fails():
    ok, events = run_op("no_such_op", make_orm())
    assert not ok and events == [{"event": "error", "reason": "unknown_op"}]


def test_step_rows_read_failed_when_a_page_read_raises():
    orm = renamed()

    def broken(**kw):
        raise RuntimeError("read failed")

    orm.models["issue"].all_objects.filter = broken
    ok, events = run_op("step_rows", orm, FakeLive())
    assert not ok
    assert errors(events) == [{"event": "error", "reason": "read_failed", "detail": "RuntimeError"}]
    assert events[-1]["ok"] is False and events[-1]["rewritten"] == 0


def test_step_slug_update_failed_when_the_slug_guard_matches_nothing():
    orm = make_orm()
    guard_update(orm, "workspace", lambda kw: kw.get("slug") == "old-slug")
    before = orm.snapshot()
    ok, events = run_op("step_slug", orm)
    assert not ok and orm.snapshot() == before
    assert errors(events)[0]["reason"] == "slug_update_failed"


def test_restore_slug_restore_failed_when_the_slug_guard_matches_nothing():
    orm = make_orm()
    records = apply_all(orm)
    guard_update(orm, "workspace", lambda kw: kw.get("slug") == "new-slug")
    ok, events = restore(orm, records)
    assert not ok
    assert errors(events)[0]["reason"] == "slug_restore_failed"
    assert row(orm, "workspace", "w1")["slug"] == "new-slug"
    assert events[-1] == {"event": "summary", "ok": False, "step": "restore"}


def test_restore_skips_a_row_that_moved_to_another_workspace():
    orm = make_orm()
    records = apply_all(orm)
    row(orm, "issue", "i1")["workspace_id"] = "w2"
    ok, events = restore(orm, records)
    assert not ok
    skip = next(e for e in events if e["event"] == "skip")
    assert skip["table"] == "issues" and skip["reason"] == "other_workspace"


def test_restore_skips_a_row_edited_between_the_read_and_the_guarded_write():
    orm = make_orm()
    records = apply_all(orm)
    guard_update(orm, "issue", lambda kw: "description_html" in kw)
    ok, events = restore(orm, records)
    assert not ok
    skip = next(e for e in events if e["event"] == "skip")
    assert skip["table"] == "issues" and skip["reason"] == "changed"


@pytest.mark.parametrize(
    "extra",
    [
        # step_rows journals every ROW_FIELDS column, so a subset is not its record
        _row_record("issues", "i1", {"description_html": "<p>x</p>"}),
        # all columns, but one binary value is not base64
        _row_record(
            "issues",
            "i1",
            {
                "description_html": "<p>x</p>",
                "description_json": {},
                "description_binary": "!",
                "description_stripped": None,
            },
        ),
    ],
    ids=["partial_row_fields", "bad_base64_row"],
)
def test_restore_refuses_row_records_that_step_rows_could_not_have_written(extra):
    orm = make_orm()
    records = apply_all(orm)
    before = orm.snapshot()
    ok, events = restore(orm, [*records, extra])
    assert not ok and orm.snapshot() == before
    assert events[0] == {"event": "refuse", "reason": "journal_invalid"}


def test_step_rows_leaves_a_row_with_non_text_html_alone():
    orm = renamed()
    row(orm, "issue", "i1")["description_html"] = None
    ok, _ = run_op("step_rows", orm, FakeLive())
    assert ok and row(orm, "issue", "i1")["description_html"] is None


def test_count_is_zero_for_values_it_does_not_scan():
    ns = snippet_namespace()
    assert ns["_count"](None, "html", "old-slug", ()) == 0
    assert ns["_count"](5, "json", "old-slug", ()) == 0


def test_check_skips_models_the_orm_does_not_have():
    orm = make_orm()
    del orm.models["webhook_log"]
    _, events = run_check(orm)
    assert not any(e.get("model") == "webhook_log" for e in events)


def test_step_slug_unacked_line_on_a_later_page_rolls_everything_back(monkeypatch):
    orm = make_orm()
    for n in (2, 3):
        orm.models["comment"].rows.append(
            {
                "id": f"c{n}",
                "workspace_id": "w1",
                "comment_html": f'<a href="/old-slug/{n}">a</a>',
                "comment_stripped": "a",
                "comment_json": {},
                "deleted_at": None,
            }
        )
    before = orm.snapshot()
    ns = snippet_namespace()
    ns["PAGE_SIZE"] = 1  # one comment per page, so the failing line is on the last page
    acks = []

    def ack():
        acks.append(1)
        if len(acks) > 3:  # the workspace line and comments c1, c2 are acked; c3 is not
            raise ns["JournalNotAcked"]("journal line not acknowledged")

    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(b"")))
    out = []
    ns["_main"](
        {"op": "step_slug", "args": {"old": "old-slug", "new": "new-slug"}},
        lambda: orm,
        lambda a: None,
        out.append,
        None,
        ack,
    )
    assert len(acks) == 4
    assert orm.snapshot() == before and ("rollback",) in orm.log
    events = [json.loads(line) for line in out]
    assert {"event": "error", "reason": "write_failed", "detail": "JournalNotAcked"} in events
