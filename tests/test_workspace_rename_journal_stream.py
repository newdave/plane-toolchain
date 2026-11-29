"""The revert journal streams on stdin after the program (PTC-144), never inside it."""

import io
import json
import subprocess
import sys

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


def run_stream(orm, ns, records, count=None, data=None, **kw):
    """Run restore over a streamed journal; `count` is the host's record count."""
    lines = []
    args = {
        "old": OLD,
        "new": NEW,
        "journal_stream": True,
        "journal_records": len(records) if count is None else count,
    }
    stdin = stream(records, **kw) if data is None else io.BytesIO(data)
    ns["_main"](
        {"op": "restore", "args": args}, lambda: orm, lambda a: None, lines.append, stdin=stdin
    )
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
    events = run_stream(orm, ns, journal, data=data)
    assert events[0] == {"event": "refuse", "reason": "journal_invalid"}
    assert orm.snapshot() == before


def test_a_blank_line_mid_stream_does_not_pass_as_a_shorter_journal():
    ns, orm = snippet_namespace(), make_orm()
    journal = apply_all(orm, ns)
    before, start = orm.snapshot(), len(orm.log)
    data = stream(journal[:1], end=False).getvalue() + b"\n" + stream(journal[1:]).getvalue()
    events = run_stream(orm, ns, journal, data=data)
    assert events[0] == {"event": "refuse", "reason": "journal_invalid"}
    assert orm.snapshot() == before
    assert not [e for e in orm.log[start:] if e[0] in ("begin", "update")]


def test_a_record_count_that_differs_from_the_hosts_refuses_the_journal():
    ns, orm = snippet_namespace(), make_orm()
    journal = apply_all(orm, ns)
    for records, count in [(journal, len(journal) + 1), (journal, len(journal) - 1)]:
        events = run_stream(orm, ns, records, count=count)
        assert events[0] == {"event": "refuse", "reason": "journal_invalid"}
    for count in ("many", True):  # not a number; True must not pass for one record
        events = run_stream(orm, ns, journal[:1], count=count)
        assert events[0] == {"event": "refuse", "reason": "journal_invalid"}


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


def test_a_journal_over_50_mb_completes_a_revert_with_a_small_program(host):  # noqa: F811
    host.deploy()
    base = next(r for r in host.journal() if r.get("table") == "issues")
    rewritten = next(r for r in host.orm.models["issue"].rows if r["id"] == "i1")
    filler = "<p>" + "x" * BIG_BYTES + "</p>"  # no link: the rewrite leaves it alone
    for n in range(BIG_ROWS):  # journalled originals, and the rows as the rewrite left them
        fields = {**base["fields"], "description_html": base["fields"]["description_html"] + filler}
        wr.append_journal(host.directory, {**base, "id": f"big{n}", "fields": fields})
        host.orm.models["issue"].rows.append(
            {
                **rewritten,
                "id": f"big{n}",
                "description_html": rewritten["description_html"] + filler,
            }
        )
    assert (host.directory / "records.jsonl").stat().st_size >= 50_000_000
    assert "Revert complete" in host.deploy("revert")
    for n in range(BIG_ROWS):
        row = next(r for r in host.orm.models["issue"].rows if r["id"] == f"big{n}")
        assert row["description_html"] == base["fields"]["description_html"] + filler
    assert host.receipt()["restore_partial"] == 0
    index = host.ops().index("restore")
    assert host.shell.program_sizes[index] < PROGRAM_LIMIT
    assert len(host.shell.streamed[index]) >= 50_000_000  # the journal rode on stdin


EARLY_EXIT = (
    "import sys\n"
    "sys.stdin.buffer.read(int(sys.stdin.buffer.readline()))\n"  # the program, never the journal
    "sys.stderr.write('RuntimeError: boot failed\\n')\n"
    "sys.exit(1)\n"
)


@pytest.mark.parametrize("records", [20, 6000], ids=["under_the_pipe_buffer", "over_it"])
def test_a_snippet_that_exits_before_the_journal_keeps_its_exit_event(
    host,  # noqa: F811
    tmp_path,
    records,
):
    killer = host.fake.popen

    def popen(argv, **kw):
        if "-c" in argv and wr.KILLER in argv:  # the kill script: the fake container answers
            return killer(argv, **kw)
        child = subprocess.Popen([sys.executable, "-c", EARLY_EXIT], **kw)  # noqa: S603
        children.append(child)
        return child

    children = []

    def journal():
        children[0].wait()  # the snippet is gone before the first record is written
        for n in range(records):
            yield {"kind": "row", "id": str(n), "pad": "x" * 200}

    summary, events = wr.run_snippet(
        "plane-api",
        wr.snippet_source(),
        "restore",
        {"old": OLD, "new": NEW},
        tmp_path,
        popen,
        journal=journal(),
        journal_count=records,
    )
    for child in children:
        child.stdout.close()
    assert summary is None
    assert [(e["event"], e["code"]) for e in events] == [("exit", 1)]
    assert "boot failed" in str(events[0]["cause"])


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
