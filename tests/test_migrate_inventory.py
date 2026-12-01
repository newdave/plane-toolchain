"""Tests for the snapshot inventory (reads files only; no network)."""

from __future__ import annotations

import json
import stat

import pytest

from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import inventory as inv
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot


def fixture(tmp_path) -> Snapshot:
    s = Snapshot(tmp_path)
    s.manifest["projects"] = {
        "AAA": {"id": "p1", "name": "Alpha"},
        "BBB": {"id": "p2", "name": "Beta"},
    }
    s.write(WORKSPACE, "members", [{"id": "u1"}, {"id": "u2"}], count=2)
    s.write(
        "AAA",
        "work_items",
        [
            {
                "id": "w1",
                "description_html": '<p>a</p><img src="x"><img src="y">',
                "attachment_count": 2,
            },
            {"id": "w2", "description_html": "", "archived_at": "2026-01-01"},
            {"id": "w3"},
        ],
        count=3,
    )
    s.write("AAA", "archived_work_items", [{"id": "w9", "archived_at": "2026-02-01"}], count=1)
    s.write(
        "AAA",
        "comments",
        [
            {"issue_id": "w1", "items": [{"comment_html": "<img src='z'>"}, {"comment_html": "t"}]},
            {"issue_id": "w2", "items": []},
        ],
        count=2,
    )
    s.write("AAA", "links", [{"issue_id": "w1", "items": [{"id": "l"}]}], count=1)
    s.write(
        "AAA",
        "relations",
        [
            {
                "issue_id": "w1",
                "items": {
                    "blocking": [{"id": "a"}, {"id": "b"}],
                    "blocked_by": [],
                    "relates_to": [{"id": "c"}],
                },
            }
        ],
        count=1,
    )
    s.write("AAA", "states", [{}, {}], count=2)
    s.write("AAA", "labels", [{}], count=1)
    s.write("AAA", "cycles", [{"id": "c"}], count=1)
    s.write("AAA", "modules", [], count=0)
    s.write("AAA", "pages", [{"id": "pg", "description_html": "<img src=1>"}], count=1)
    s.write("BBB", "work_items", [{"id": "w"}], count=1)
    s.write("BBB", "archived_work_items", {"unavailable": "no"}, count=0, unavailable="no")
    s.write("BBB", "pages", {"unavailable": "gone"}, count=0, unavailable="gone")
    return s


def test_build_inventory_counts(tmp_path):
    result = inv.build_inventory(fixture(tmp_path))
    a = result["projects"]["AAA"]
    assert a["work_items_active"] == 2  # w1, w3; w2 has archived_at
    assert a["work_items_archived"] == 2  # w2 plus the archived list's w9
    assert a["comments"] == 2 and a["links"] == 1 and a["relations"] == 3
    assert a["states"] == 2 and a["labels"] == 1 and a["cycles"] == 1 and a["modules"] == 0
    assert a["pages"] == 1
    assert a["attachments"] == 2
    assert a["embedded_images"] == 4  # 2 in w1, 1 comment, 1 page
    assert a["unavailable"] == []
    b = result["projects"]["BBB"]
    assert b["work_items_archived"] == 0 and b["pages"] is None
    assert b["unavailable"] == ["archived_work_items", "pages"]
    assert result["workspace"]["members"] == 2
    assert result["totals"]["work_items_active"] == 3
    assert result["totals"]["pages"] == 1  # unavailable counts as zero in totals


def test_missing_kind_is_not_started(tmp_path):
    s = Snapshot(tmp_path)
    s.manifest["projects"] = {"AAA": {"id": "p", "name": "x"}}
    result = inv.build_inventory(s)
    assert result["projects"]["AAA"]["work_items_active"] is None
    assert "work_items" in result["projects"]["AAA"]["not_exported"]


def test_render_table(tmp_path):
    text = inv.render_table(inv.build_inventory(fixture(tmp_path)))
    lines = text.splitlines()
    assert "AAA" in text and "BBB" in text and "TOTAL" in text
    assert "n/a" in text  # unavailable
    assert "unavailable: BBB/pages: gone" in text
    assert "unavailable: BBB/archived_work_items: no" in text
    assert any(line.startswith("TOTAL") and "3" in line for line in lines)
    assert any(line.startswith("BBB") and "n/a" in line for line in lines)
    assert any(line.startswith("Project") for line in lines)


def test_write_inventory_files(tmp_path):
    result = inv.build_inventory(fixture(tmp_path))
    inv.write_inventory(tmp_path, result)
    data = json.loads((tmp_path / "inventory.json").read_text())
    assert data["projects"]["AAA"]["comments"] == 2
    md = (tmp_path / "inventory.md").read_text()
    assert md.startswith("# CE inventory") and "| AAA |" in md
    for name in ("inventory.json", "inventory.md"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


def test_inventory_makes_no_network(tmp_path, monkeypatch):
    import httpx2

    def boom(*a, **k):
        raise AssertionError("network")

    monkeypatch.setattr(httpx2.Client, "send", boom)
    inv.build_inventory(fixture(tmp_path))


def test_cli_inventory(tmp_path, monkeypatch, capsys):
    fixture(tmp_path)
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path))
    assert cli.main(["inventory"]) == 0
    assert "AAA" in capsys.readouterr().out
    assert (tmp_path / "inventory.json").exists()


def test_cli_inventory_without_snapshot(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path))
    assert cli.main(["inventory"]) == 1
    assert "run export first" in capsys.readouterr().err


@pytest.mark.parametrize("cmd", ["import", "verify"])
def test_other_commands_still_placeholders(cmd, capsys):
    assert cli.main([cmd]) == 2


def test_attachments_na_when_no_count_field(tmp_path):
    s = Snapshot(tmp_path)
    s.manifest["projects"] = {"AAA": {"id": "p", "name": "x"}}
    s.write("AAA", "work_items", [{"id": "w"}], count=1)
    row = inv.build_inventory(s)["projects"]["AAA"]
    assert row["attachments"] is None
    assert row["embedded_images"] == 0
    s.write("AAA", "work_items", [{"id": "w", "attachment_count": 0}], count=1)
    assert inv.build_inventory(s)["projects"]["AAA"]["attachments"] == 0


def test_entry_errors_and_partial_unavailable_listed(tmp_path):
    s = Snapshot(tmp_path)
    s.manifest["projects"] = {"AAA": {"id": "p", "name": "x"}}
    s.write("AAA", "work_items", [{"id": "w1"}, {"id": "w2"}], count=2)
    s.write(
        "AAA",
        "comments",
        [{"issue_id": "w1", "items": [{"id": "c"}]}, {"issue_id": "w2", "error": "404"}],
        count=2,
    )
    s.write(
        "AAA",
        "cycles",
        [{"id": "cy", "issue_ids": [], "error": "404"}],
        count=1,
        extra={"partial_unavailable": ["archived-cycles/ not available (404)"]},
    )
    result = inv.build_inventory(s)
    row = result["projects"]["AAA"]
    assert row["comments"] == 1 and row["entry_errors"] == 2
    assert {e["id"] for e in row["errors"]} == {"w2", "cy"}
    assert result["partial_unavailable"] == {"AAA/cycles": ["archived-cycles/ not available (404)"]}
    for text in (inv.render_table(result), inv.render_markdown(result)):
        assert "partially unavailable: AAA/cycles: archived-cycles/ not available (404)" in text
        assert "entry error: AAA/comments w2: 404" in text


def test_inventory_files_written_atomically_private(tmp_path, monkeypatch):
    result = inv.build_inventory(fixture(tmp_path))
    inv.write_inventory(tmp_path, result)
    for name in ("inventory.json", "inventory.md"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".snap-*"))
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    before = (tmp_path / "inventory.md").read_text()
    with pytest.raises(OSError):
        inv.write_inventory(tmp_path, result)
    assert (tmp_path / "inventory.md").read_text() == before
    assert not list(tmp_path.glob(".snap-*"))
