"""Flatfile CSV generation: offline, from the snapshot and the State."""

from __future__ import annotations

import csv
import io
import stat

import pytest

from plane_toolchain.migrate.__main__ import main
from plane_toolchain.migrate.csv_export import (
    COLUMNS,
    CsvError,
    export_all,
    export_project,
    marker,
    parse_marker,
)
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot, write_private_text
from plane_toolchain.migrate.state import State

PID = "11111111-1111-1111-1111-111111111111"
W1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1"
W2 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa2"
W3 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa3"


def build(tmp_path, items=None, archived=None, map_all=True):
    snap = Snapshot(tmp_path)
    snap.manifest["projects"]["AAA"] = {"id": PID, "name": "A"}
    snap.write(
        WORKSPACE,
        "members",
        [
            {"id": "u1", "email": "one@example.com", "display_name": "One"},
            {"id": "u2", "email": "two@example.com", "display_name": "Two"},
            {"id": "u3", "email": "three@example.com", "display_name": "Three"},
        ],
        count=3,
    )
    snap.write(
        "AAA", "states", [{"id": "s1", "name": "Todo"}, {"id": "s2", "name": "Done"}], count=2
    )
    snap.write(
        "AAA", "labels", [{"id": "l1", "name": "bug"}, {"id": "l2", "name": "ui, wide"}], count=2
    )
    snap.write("AAA", "cycles", [{"id": "c1", "name": "Sprint 1", "issue_ids": [W1]}], count=1)
    snap.write(
        "AAA",
        "modules",
        [
            {"id": "m1", "name": "Core", "issue_ids": [W1, W2]},
            {"id": "m2", "name": "Extra", "issue_ids": [W1]},
        ],
        count=2,
    )
    if items is None:
        items = [
            {
                "id": W2,
                "sequence_id": 2,
                "name": 'Say "hi", world',
                "description_stripped": "line one\nline, two\r\nnaïve ✓ 日本",
                "state": "s2",
                "priority": "high",
                "assignees": ["u1", "u3"],
                "labels": ["l1", "l2"],
                "start_date": "2024-01-02",
                "target_date": "2024-02-03",
                "created_by": "u1",
                "created_at": "2024-01-01T10:20:30.123456Z",
            },
            {
                "id": W1,
                "sequence_id": 1,
                "name": "First",
                "description_stripped": "",
                "state": "s1",
                "priority": None,
                "assignees": [],
                "labels": [],
                "created_by": "u2",
                "created_at": "2023-12-31T23:59:59Z",
            },
        ]
    snap.write("AAA", "work_items", items, count=len(items))
    if archived is not None:
        snap.write("AAA", "archived_work_items", archived, count=len(archived))
    state = State(tmp_path / "state.json")
    if map_all:
        state.put("project", PID, "cloud-p")
        for k, ids in (("state", ("s1", "s2")), ("label", ("l1", "l2"))):
            for i in ids:
                state.put(k, i, f"cloud-{i}")
        state.put("member", "u1", "cu1")
        state.put("member", "u2", "cu2")
    return snap, state


def read(path):
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"), newline="")))


def test_columns_order_and_sequence_order(tmp_path):
    snap, state = build(tmp_path)
    res = export_project(snap, state, "AAA")
    rows = read(res.path)
    assert tuple(rows[0]) == COLUMNS
    assert COLUMNS == (
        "Title", "Description", "State", "Priority", "Assignees", "Labels",
        "Start Date", "Target Date", "Cycle", "Module", "Created By", "Created At",
    )  # fmt: skip
    assert [r[0] for r in rows[1:]] == ["First", 'Say "hi", world']
    assert res.rows == 2
    assert res.path == tmp_path / "csv" / "AAA.csv"


def test_escaping_unicode_and_marker_last_line(tmp_path):
    snap, state = build(tmp_path)
    rows = read(export_project(snap, state, "AAA").path)
    desc = rows[2][1]
    assert desc == f"line one\nline, two\nnaïve ✓ 日本\n[ce:{W2}]"
    assert desc.split("\n")[-1] == marker(W2) == f"[ce:{W2}]"
    assert not (tmp_path / "csv" / "AAA.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_empty_description_is_only_marker(tmp_path):
    snap, state = build(tmp_path)
    rows = read(export_project(snap, state, "AAA").path)
    assert rows[1][1] == f"[ce:{W1}]"
    assert parse_marker(rows[1][1]) == W1
    assert parse_marker(rows[2][1]) == W2
    assert parse_marker("no marker") is None
    assert parse_marker(f"[ce:{W1}]\ntrailing") is None


def test_emails_dropped_people_and_values(tmp_path):
    snap, state = build(tmp_path)
    res = export_project(snap, state, "AAA")
    r = read(res.path)[2]
    assert r[2:8] == ["Done", "high", "one@example.com", "bug,ui, wide", "2024-01-02", "2024-02-03"]
    assert r[10:] == ["one@example.com", "2024-01-01"]
    assert res.dropped_people == ["Three"]
    first = read(res.path)[1]
    assert first[3] == "none" and first[4] == "" and first[6] == "" and first[7] == ""
    assert first[10:] == ["two@example.com", "2023-12-31"]


def test_first_module_and_cycle(tmp_path):
    snap, state = build(tmp_path)
    rows = read(export_project(snap, state, "AAA").path)
    assert rows[1][8:10] == ["Sprint 1", "Core"]  # W1 is in two modules
    assert rows[2][8:10] == ["", "Core"]


def test_archived_items_included_and_deduped(tmp_path):
    arch = [
        {"id": W3, "sequence_id": 3, "name": "Old", "archived_at": "2024-01-01", "state": "s1"},
        {"id": W1, "sequence_id": 1, "name": "dup"},
    ]
    snap, state = build(tmp_path, archived=arch)
    rows = read(export_project(snap, state, "AAA").path)
    assert [r[0] for r in rows[1:]] == ["First", 'Say "hi", world', "Old"]


def test_archived_unavailable_noted(tmp_path):
    snap, state = build(tmp_path)
    snap.write("AAA", "archived_work_items", {"unavailable": "x"}, count=0, unavailable="x")
    res = export_project(snap, state, "AAA")
    assert res.rows == 2 and res.notes


def test_extra_items_source(tmp_path):
    snap, state = build(tmp_path)
    extra = [{"id": W3, "sequence_id": 9, "name": "Extra"}]
    res = export_project(snap, state, "AAA", extra_items=lambda: extra)
    assert res.rows == 3


def test_file_private(tmp_path):
    snap, state = build(tmp_path)
    path = export_project(snap, state, "AAA").path
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


@pytest.mark.parametrize("drop", ["project", "state", "label"])
def test_refuses_before_setup(tmp_path, drop):
    snap, state = build(tmp_path, map_all=False)
    if drop != "project":
        state.put("project", PID, "cloud-p")
    if drop == "label":
        state.put("state", "s1", "x")
        state.put("state", "s2", "y")
    with pytest.raises(CsvError, match="setup --project AAA"):
        export_project(snap, state, "AAA")
    assert not (tmp_path / "csv").exists()


def test_export_all_unknown_and_empty(tmp_path):
    snap, state = build(tmp_path)
    with pytest.raises(CsvError):
        export_all(snap, state, "NOPE")
    with pytest.raises(CsvError, match="export first"):
        export_all(Snapshot(tmp_path / "empty"), State(tmp_path / "empty" / "s.json"))
    with pytest.raises(CsvError, match="export first"):
        export_project(Snapshot(tmp_path / "empty"), State(tmp_path / "empty" / "s.json"), "AAA")


def test_cli_prints_counts_and_names_not_emails(tmp_path, monkeypatch, capsys):
    build(tmp_path)
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path))
    assert main(["csv", "--project", "AAA"]) == 0
    out = capsys.readouterr()
    assert "AAA: 2 row(s)" in out.out and "Three" in out.out
    assert "@example.com" not in out.out + out.err


def test_comma_names_collected_and_csv_still_written(tmp_path):
    snap, state = build(tmp_path)
    snap.write("AAA", "modules", [{"id": "m1", "name": "A,B", "issue_ids": [W1]}], count=1)
    snap.write("AAA", "cycles", [{"id": "c1", "name": "S, 1", "issue_ids": [W2]}], count=1)
    res = export_project(snap, state, "AAA")
    assert res.comma_names == {"cycle": ["S, 1"], "label": ["ui, wide"], "module": ["A,B"]}
    assert res.path.exists()


def test_no_comma_names_when_clean(tmp_path):
    items = [{"id": W1, "sequence_id": 1, "name": "x", "labels": ["l1"]}]
    snap, state = build(tmp_path, items=items)
    snap.write("AAA", "modules", [], count=0)
    snap.write("AAA", "cycles", [], count=0)
    assert export_project(snap, state, "AAA").comma_names == {}


def test_cli_warns_about_comma_names(tmp_path, monkeypatch, capsys):
    build(tmp_path)
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path))
    assert main(["csv", "--project", "AAA"]) == 0
    out = capsys.readouterr().out
    assert "names containing a comma (rename before import): label 'ui, wide'" in out


def test_write_private_text_is_utf8(tmp_path, monkeypatch):
    import locale

    monkeypatch.setattr(locale, "getpreferredencoding", lambda *a, **k: "ascii")
    p = tmp_path / "d" / "t.txt"
    write_private_text(p, "naïve ✓ 日本\n")
    assert p.read_bytes().decode("utf-8") == "naïve ✓ 日本\n"


def test_cli_refuses_unmapped(tmp_path, monkeypatch, capsys):
    build(tmp_path, map_all=False)
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path))
    assert main(["csv"]) == 1
    assert "setup" in capsys.readouterr().err
