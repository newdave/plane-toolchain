"""The revert journal streams on stdin after the program (PTC-144), never inside it."""

import io
import json

import pytest
from plane_toolchain import workspace_rename as wr
from support_workspace_rename_backend import (
    apply_all,
    make_orm,
    normal_snapshot,
    snippet_namespace,
)
from support_workspace_rename_deploy import NEW, OLD, host, snapshot  # noqa: F401

BIG_ROWS, BIG_BYTES = 25, 2_100_000  # 25 rows of ~2.1 MB each: over 50 MB of journal
PROGRAM_LIMIT = 200_000  # bytes; the shipped program is far below this and does not scale


def stream(records, end=True):
    data = b"".join(json.dumps(r).encode() + b"\n" for r in records)
    return io.BytesIO(data + (b"\n" if end else b""))


def run_stream(orm, ns, records, **kw):
    lines = []
    request = {"op": "restore", "args": {"old": OLD, "new": NEW, "journal_stream": True}}
    ns["_main"](request, lambda: orm, lambda args: None, lines.append, stdin=stream(records, **kw))
    return [json.loads(line) for line in lines]


def test_restore_reads_the_journal_from_stdin():
    ns, orm = snippet_namespace(), make_orm()
    original = orm.snapshot()
    records = apply_all(orm, ns)
    events = run_stream(orm, ns, records)
    assert events[-1]["ok"] is True
    assert normal_snapshot(orm.snapshot()) == normal_snapshot(original)


@pytest.mark.parametrize(
    "case,end,reason",
    [
        ("empty", True, "journal_empty"),
        ("cut_short", False, "journal_invalid"),  # the host died mid-stream: no end line
        ("late_bad", True, "journal_invalid"),  # a bad record after many good ones
    ],
)
def test_streamed_journal_is_validated_whole_before_any_write(case, end, reason):
    ns, orm = snippet_namespace(), make_orm()
    journal = apply_all(orm, ns)
    before, start = orm.snapshot(), len(orm.log)
    bad = {"kind": "row", "table": "webhook_logs", "id": "l1", "fields": {"x": 1}}
    records = {
        "empty": [],
        "cut_short": journal,
        "late_bad": [*journal, bad],
    }[case]
    events = run_stream(orm, ns, records, end=end)
    assert events[0] == {"event": "refuse", "reason": reason}
    assert orm.snapshot() == before
    assert not [e for e in orm.log[start:] if e[0] in ("begin", "update")]


def test_a_line_that_is_not_json_refuses_the_journal():
    ns, orm = snippet_namespace(), make_orm()
    journal = apply_all(orm, ns)
    before = orm.snapshot()
    data = stream(journal, end=False).getvalue() + b"{not json\n\n"
    lines = []
    request = {"op": "restore", "args": {"old": OLD, "new": NEW, "journal_stream": True}}
    ns["_main"](request, lambda: orm, lambda args: None, lines.append, stdin=io.BytesIO(data))
    assert json.loads(lines[0]) == {"event": "refuse", "reason": "journal_invalid"}
    assert orm.snapshot() == before


def test_iter_journal_is_lazy_and_scan_counts_without_holding_records(tmp_path):
    home = wr.secure_receipt_dir(tmp_path / "r")
    wr.append_journal(home, {"kind": "workspace", "id": "w1", "slug": OLD})
    wr.append_journal(home, {"kind": "row", "table": "issues", "id": "i1", "fields": {}})
    with (home / "records.jsonl").open("ab") as handle:
        handle.write(b'{"kind": "ro')  # torn last line
    reader = wr.iter_journal(home)
    assert iter(reader) is reader and next(reader)["kind"] == "workspace"
    assert wr.journal_scan(home) == (2, "w1")
    assert wr.load_journal(home) == list(wr.iter_journal(home))


def test_stream_journal_stops_quietly_when_the_snippet_closed_stdin():
    class Closed:
        def write(self, data):
            raise BrokenPipeError

        def flush(self):
            pass

    process = type("Process", (), {"stdin": Closed()})()
    wr.stream_journal(process, [{"kind": "workspace"}], lambda: None)


def test_a_journal_over_50_mb_streams_while_the_program_stays_small(host, tmp_path):  # noqa: F811
    host.deploy()
    base = next(r for r in host.journal() if r.get("table") == "issues")
    big = wr.secure_receipt_dir(tmp_path / "big")
    wr.append_journal(big, {"kind": "workspace", "id": "w1", "slug": OLD})
    for n in range(BIG_ROWS):
        fields = {**base["fields"], "description_html": "<p>" + "x" * BIG_BYTES + "</p>"}
        wr.append_journal(big, {**base, "id": f"big{n}", "fields": fields})
    assert (big / "records.jsonl").stat().st_size >= 50_000_000
    summary, _ = wr.run_snippet(
        "plane-api",
        wr.snippet_source(),
        "restore",
        {"old": OLD, "new": NEW, "workspace_id": "w1"},
        big,
        host.fake.popen,
        journal=wr.iter_journal(big),
    )
    assert summary["step"] == "restore" and summary["skipped"] == BIG_ROWS  # rows not in the orm
    assert host.shell.program_sizes[-1] < PROGRAM_LIMIT
    assert len(host.shell.streamed[-1]) >= 50_000_000  # the journal rode on stdin


def test_revert_killed_mid_stream_writes_nothing_and_resumes_to_the_same_end_state(
    host,  # noqa: F811
    monkeypatch,
):
    original = snapshot(host.orm)
    host.deploy()
    applied = snapshot(host.orm)
    real = wr.iter_journal

    passes = []

    def dies_after_two(directory, uid=None):
        passes.append(1)  # the preflight scan reads the journal first; the stream is the second
        for count, record in enumerate(real(directory, uid)):
            if len(passes) > 1 and count == 2:
                raise KeyboardInterrupt
            yield record

    monkeypatch.setattr(wr, "iter_journal", dies_after_two)
    with pytest.raises(KeyboardInterrupt):
        host.deploy("revert")
    assert snapshot(host.orm) == applied  # the snippet never got a whole journal: no write
    assert host.receipt()["restore_started"] is True  # the rerun restores again
    monkeypatch.setattr(wr, "iter_journal", real)
    assert "Revert complete" in host.deploy("revert")
    assert snapshot(host.orm) == original
