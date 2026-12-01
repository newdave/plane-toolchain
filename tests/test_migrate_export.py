"""Tests for the CE export (fake transport only; no network)."""

from __future__ import annotations

import json
import re
import stat

import httpx2
import pytest

from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import export as exp
from plane_toolchain.migrate.http import ReadClient
from plane_toolchain.migrate.snapshot import Snapshot

BASE = "https://ce.example.test"
KEY = "secret-key-CE"
P1 = "11111111-1111-1111-1111-111111111111"
P2 = "22222222-2222-2222-2222-222222222222"
W1, W2, W3 = "w1", "w2", "w3"
WA = "wa"  # archived-only work item


class FakeCE:
    """Routes CE GETs; records every request; per-path overrides for failures."""

    def __init__(self):
        self.calls: list[str] = []
        self.fail: dict[str, int] = {}  # path suffix -> status
        self.boom_on: str | None = None
        self.not_found: set[str] = set()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        assert request.headers["X-API-Key"] == KEY
        path = request.url.path.removeprefix("/api/v1/workspaces/ws/")
        self.calls.append(path)
        if self.boom_on and path.startswith(self.boom_on):
            raise httpx2.ConnectError("boom")
        for suffix in self.not_found:
            if path.endswith(suffix):
                return httpx2.Response(404, json={"error": "nope"})
        q = request.url.params
        if path == "members/":
            return httpx2.Response(
                200, json=[{"id": "u1", "display_name": "Ann", "email": "a@x", "role": 20}]
            )
        if path == "projects/":
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {"id": P1, "identifier": "AAA", "name": "Alpha"},
                        {"id": P2, "identifier": "BBB", "name": "Beta"},
                    ],
                    "next_page_results": False,
                },
            )
        m = re.fullmatch(r"projects/([^/]+)/(.*)", path)
        assert m, path
        pid, rest = m.groups()
        ident = {P1: "AAA", P2: "BBB"}[pid]
        if rest == "":
            return httpx2.Response(200, json={"id": pid, "identifier": ident, "name": "N"})
        if rest in ("states/", "labels/", "members/"):
            return httpx2.Response(
                200, json={"results": [{"id": f"{ident}-{rest[:-1]}"}], "next_page_results": False}
            )
        if rest == "work-items/":
            if ident == "BBB":
                return httpx2.Response(
                    200,
                    json={"results": [{"id": W3, "sequence_id": 1}], "next_page_results": False},
                )
            if q.get("cursor") is None:
                return httpx2.Response(
                    200,
                    json={
                        "results": [{"id": W1, "sequence_id": 1, "description_html": "<p>x</p>"}],
                        "next_cursor": "c2",
                        "next_page_results": True,
                    },
                )
            return httpx2.Response(
                200,
                json={
                    "results": [{"id": W2, "sequence_id": 2}],
                    "next_cursor": "c3",
                    "next_page_results": False,
                },
            )
        if rest == "archived-work-items/":
            return httpx2.Response(
                200,
                json={
                    "results": [{"id": WA, "archived_at": "2026-01-01"}],
                    "next_page_results": False,
                },
            )
        m = re.fullmatch(r"work-items/([^/]+)/(comments|links|relations)/", rest)
        if m:
            iid, what = m.groups()
            if what == "relations":
                return httpx2.Response(
                    200, json={"blocking": [{"id": "x"}], "blocked_by": [], "relates_to": []}
                )
            return httpx2.Response(
                200, json={"results": [{"id": f"{iid}-{what}"}], "next_page_results": False}
            )
        if rest in ("cycles/", "archived-cycles/"):
            cid = "cyc" if rest == "cycles/" else "cyc-arch"
            return httpx2.Response(
                200,
                json={
                    "results": [{"id": cid, "start_date": "2026-01-01"}],
                    "next_page_results": False,
                },
            )
        if rest in ("modules/", "archived-modules/"):
            mid = "mod" if rest == "modules/" else "mod-arch"
            return httpx2.Response(200, json={"results": [{"id": mid}], "next_page_results": False})
        m = re.fullmatch(r"(cycles|modules)/([^/]+)/(cycle-issues|module-issues)/", rest)
        if m:
            return httpx2.Response(
                200, json={"results": [{"id": W1}, {"id": W2}], "next_page_results": False}
            )
        if rest == "ce-pages/":
            return httpx2.Response(200, json=[{"id": "pg1", "name": "Page"}])
        if rest == "ce-pages/pg1/":
            return httpx2.Response(
                200,
                json={
                    "id": "pg1",
                    "description_html": "<p>b</p>",
                    "access": 0,
                    "is_locked": False,
                    "archived_at": None,
                },
            )
        raise AssertionError(f"unrouted {path}")


def make(tmp_path, ce=None):
    ce = ce or FakeCE()
    client = ReadClient(
        BASE,
        "ws",
        [KEY],
        6000,
        transport=httpx2.MockTransport(ce),
        sleep=lambda s: None,
    )
    return ce, client, Snapshot(tmp_path)


def run(tmp_path, ce=None, project=None):
    ce, client, snap = make(tmp_path, ce)
    logs: list[str] = []
    result = exp.Exporter(client, snap, logs.append).run(project)
    return ce, snap, result, logs


def test_full_export_two_projects(tmp_path):
    ce, snap, result, _ = run(tmp_path)
    assert result["projects"] == ["AAA", "BBB"]
    root = tmp_path / "snapshot"
    for ident in ("AAA", "BBB"):
        for kind in (
            "project", "states", "labels", "members", "work_items", "archived_work_items",
            "comments", "links", "relations", "cycles", "modules", "pages",
        ):  # fmt: skip
            assert (root / ident / f"{kind}.json").exists(), (ident, kind)
    assert (root / "workspace" / "members.json").exists()
    items = snap.read("AAA", "work_items")
    assert [w["id"] for w in items] == [W1, W2]  # pagination across pages
    assert snap.read("AAA", "archived_work_items")[0]["id"] == WA
    comments = snap.read("AAA", "comments")
    assert {c["issue_id"] for c in comments} == {W1, W2, WA}  # archived included
    assert comments[0]["items"][0]["id"].endswith("comments")
    assert snap.read("AAA", "relations")[0]["items"]["blocking"] == [{"id": "x"}]
    cycles = snap.read("AAA", "cycles")
    assert [c["id"] for c in cycles] == ["cyc", "cyc-arch"]
    assert cycles[0]["issue_ids"] == [W1, W2]
    assert snap.read("BBB", "modules")[0]["issue_ids"] == [W1, W2]
    page = snap.read("AAA", "pages")[0]
    assert page["description_html"] == "<p>b</p>" and "access" in page and "is_locked" in page
    man = json.loads((root / "manifest.json").read_text())
    assert man["started_at"] and man["finished_at"]
    assert man["projects"]["AAA"]["id"] == P1
    assert man["kinds"]["AAA/work_items"] == {"complete": True, "count": 2}
    assert result["unavailable"] == {}


def test_snapshot_permissions(tmp_path):
    run(tmp_path)
    root = tmp_path / "snapshot"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE((root / "AAA").stat().st_mode) == 0o700
    assert stat.S_IMODE((root / "AAA" / "work_items.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((root / "manifest.json").stat().st_mode) == 0o600
    assert (tmp_path / ".gitignore").read_text() == "*\n"


def test_only_one_project(tmp_path):
    ce, snap, result, _ = run(tmp_path, project="BBB")
    assert result["projects"] == ["BBB"]
    assert not any(p.startswith(f"projects/{P1}/") for p in ce.calls)
    assert not (tmp_path / "snapshot" / "AAA").exists()


def test_unknown_project(tmp_path):
    with pytest.raises(exp.ExportError, match="not found"):
        run(tmp_path, project="ZZZ")


def test_resume_skips_finished_kinds(tmp_path):
    ce = FakeCE()
    ce.boom_on = f"projects/{P1}/cycles/"
    ce2, client, snap = make(tmp_path, ce)
    with pytest.raises(Exception, match="failed"):
        exp.Exporter(client, snap, lambda s: None).run()
    assert snap.is_complete("AAA", "states")
    assert not snap.is_complete("AAA", "cycles")
    # Fresh process: new snapshot object from disk, healthy server.
    ce = FakeCE()
    ce_, snap2, result, logs = run(tmp_path, ce)
    assert not any(p.endswith("states/") for p in ce.calls if p.startswith(f"projects/{P1}/"))
    assert "skip AAA/states (complete)" in logs
    assert snap2.is_complete("AAA", "cycles") and snap2.is_complete("BBB", "pages")
    # workspace members + AAA project, states, labels, members finished before the crash
    assert result["skipped_kinds"] == 5
    man = json.loads((tmp_path / "snapshot" / "manifest.json").read_text())
    assert man["finished_at"]


def test_optional_404_recorded_unavailable(tmp_path):
    ce = FakeCE()
    ce.not_found = {"archived-work-items/", "ce-pages/"}
    ce, snap, result, logs = run(tmp_path, ce)
    assert snap.read("AAA", "archived_work_items")["unavailable"].startswith(
        "CE route not available (404)"
    )
    assert snap.read("BBB", "pages")["unavailable"]
    assert set(result["unavailable"]) == {
        f"{i}/{k}" for i in ("AAA", "BBB") for k in ("archived_work_items", "pages")
    }
    assert any(line.startswith("unavailable AAA/pages") for line in logs)
    # Comments for archived items are absent, since the archived list is unavailable.
    assert {c["issue_id"] for c in snap.read("AAA", "comments")} == {W1, W2}
    # Unavailable kinds count as finished: a rerun does not retry them.
    ce2 = FakeCE()
    run(tmp_path, ce2)
    assert not any("ce-pages" in p for p in ce2.calls)


def test_required_404_is_fatal(tmp_path):
    ce = FakeCE()
    ce.not_found = {"states/"}
    with pytest.raises(Exception, match="404"):
        run(tmp_path, ce)
    assert not Snapshot(tmp_path).is_complete("AAA", "states")


def test_archived_cycle_route_missing_keeps_active(tmp_path):
    ce = FakeCE()
    ce.not_found = {"archived-cycles/"}
    ce, snap, result, _ = run(tmp_path, ce)
    assert [c["id"] for c in snap.read("AAA", "cycles")] == ["cyc"]


def test_active_cycle_404_unavailable(tmp_path):
    ce = FakeCE()
    ce.not_found = {"/cycles/"}
    ce, snap, result, _ = run(tmp_path, ce)
    assert "AAA/cycles" in result["unavailable"]


def test_snapshot_rejects_bad_scope(tmp_path):
    snap = Snapshot(tmp_path)
    for scope in ("", "..", "a/b"):
        with pytest.raises(ValueError):
            snap.path(scope, "x")


def test_write_failure_leaves_no_partial(tmp_path, monkeypatch):
    snap = Snapshot(tmp_path)
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        snap.write("AAA", "x", [1], count=1)
    assert not list((tmp_path / "snapshot" / "AAA").glob("*.json")) + list(
        (tmp_path / "snapshot" / "AAA").glob(".snap-*")
    )


def test_exporter_never_writes(tmp_path):
    # FakeCE asserts GET; ReadClient has no write methods.
    assert not hasattr(ReadClient, "post") and not hasattr(ReadClient, "patch")
    run(tmp_path)


def test_cli_export(tmp_path, monkeypatch, capsys):
    ce = FakeCE()
    real = ReadClient

    def factory(base, ws, keys, rpm=60, **kw):
        return real(base, ws, keys, 6000, transport=httpx2.MockTransport(ce), sleep=lambda s: None)

    monkeypatch.setattr(cli, "ReadClient", factory)
    env = {
        "PLANE_CE_URL": BASE,
        "PLANE_CE_WORKSPACE": "ws",
        "PLANE_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert cli.main(["export", "--project", "AAA"]) == 0
    out = capsys.readouterr().out
    assert "export complete" in out and KEY not in out
    assert (tmp_path / "snapshot" / "AAA" / "work_items.json").exists()


def test_cli_export_stage_structure(tmp_path, monkeypatch, capsys):
    ce = FakeCE()
    real = ReadClient

    def factory(base, ws, keys, rpm=60, **kw):
        return real(base, ws, keys, 6000, transport=httpx2.MockTransport(ce), sleep=lambda s: None)

    monkeypatch.setattr(cli, "ReadClient", factory)
    for k, v in {
        "PLANE_CE_URL": BASE,
        "PLANE_CE_WORKSPACE": "ws",
        "PLANE_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(k, v)
    assert cli.main(["export", "--stage", "structure"]) == 0
    assert (tmp_path / "snapshot" / "AAA" / "states.json").exists()
    assert not (tmp_path / "snapshot" / "AAA" / "work_items.json").exists()


def test_structure_stage_skips_item_details(tmp_path):
    ce, client, snap = make(tmp_path)
    exp.Exporter(client, snap, lambda s: None).run(stage="structure")
    for ident in ("AAA", "BBB"):
        for kind in exp.STRUCTURE_KINDS:
            assert snap.is_complete(ident, kind), (ident, kind)
        for kind in exp.DETAIL_KINDS:
            assert not snap.is_complete(ident, kind), (ident, kind)
    assert not any(p.endswith(("/comments/", "/links/", "/relations/")) for p in ce.calls)
    assert not any(p.endswith("work-items/") or "ce-pages" in p for p in ce.calls)


def test_details_stage_after_structure_completes_everything(tmp_path):
    ce, client, snap = make(tmp_path)
    exp.Exporter(client, snap, lambda s: None).run(stage="structure")
    exp.Exporter(client, snap, lambda s: None).run(stage="details")
    for ident in ("AAA", "BBB"):
        for kind in exp.STRUCTURE_KINDS + exp.DETAIL_KINDS:
            assert snap.is_complete(ident, kind), (ident, kind)


def test_full_export_does_structure_of_every_project_before_details(tmp_path):
    _, _, _, logs = run(tmp_path)
    first_detail = next(i for i, s in enumerate(logs) if "/work_items" in s)
    last_structure = max(i for i, s in enumerate(logs) if "BBB/modules" in s)
    assert last_structure < first_detail


def test_unknown_stage_rejected(tmp_path):
    _, client, snap = make(tmp_path)
    with pytest.raises(ValueError):
        exp.Exporter(client, snap, lambda s: None).run(stage="bogus")


def test_cli_export_missing_key(monkeypatch, capsys):
    for k in ("PLANE_CE_URL", "PLANE_CE_WORKSPACE", "PLANE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert cli.main(["export"]) == 2
    assert "error" in capsys.readouterr().err


def test_cli_export_failure_exit_code(tmp_path, monkeypatch, capsys):
    ce = FakeCE()
    ce.fail = {}
    ce.boom_on = "projects/"
    real = ReadClient
    monkeypatch.setattr(
        cli,
        "ReadClient",
        lambda base, ws, keys, rpm=60, **kw: real(
            base, ws, keys, 6000, transport=httpx2.MockTransport(ce), sleep=lambda s: None
        ),
    )
    for k, v in {
        "PLANE_CE_URL": BASE,
        "PLANE_CE_WORKSPACE": "ws",
        "PLANE_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(k, v)
    assert cli.main(["export"]) == 1
    assert KEY not in capsys.readouterr().err


def test_per_item_resume_skips_fetched_ids(tmp_path):
    ce = FakeCE()
    ce.boom_on = f"projects/{P1}/work-items/{W2}/comments/"
    _, client, snap = make(tmp_path, ce)
    with pytest.raises(Exception, match="failed"):
        exp.Exporter(client, snap, lambda s: None).run()
    assert not snap.is_complete("AAA", "comments")
    assert set(snap.read_partial("AAA", "comments")) == {W1}
    assert (tmp_path / "snapshot" / "AAA" / "comments.partial.json").exists()
    ce2 = FakeCE()
    _, snap2, _, _ = run(tmp_path, ce2)
    assert not any(p == f"projects/{P1}/work-items/{W1}/comments/" for p in ce2.calls)
    assert any(p == f"projects/{P1}/work-items/{W2}/comments/" for p in ce2.calls)
    assert snap2.is_complete("AAA", "comments")
    assert {c["issue_id"] for c in snap2.read("AAA", "comments")} == {W1, W2, WA}
    assert not (tmp_path / "snapshot" / "AAA" / "comments.partial.json").exists()


def test_partial_saved_every_n(tmp_path, monkeypatch):
    monkeypatch.setattr(exp, "PARTIAL_EVERY", 1)
    ce = FakeCE()
    ce.boom_on = f"projects/{P1}/work-items/{WA}/links/"
    _, client, snap = make(tmp_path, ce)
    with pytest.raises(Exception, match="failed"):
        exp.Exporter(client, snap, lambda s: None).run()
    assert set(snap.read_partial("AAA", "links")) == {W1, W2}


def test_per_item_404_recorded_and_kind_kept(tmp_path):
    ce = FakeCE()
    ce.not_found = {f"work-items/{W2}/comments/", f"work-items/{W1}/relations/"}
    _, snap, result, _ = run(tmp_path, ce)
    comments = {c["issue_id"]: c for c in snap.read("AAA", "comments")}
    assert comments[W2] == {"issue_id": W2, "error": "404"}
    assert comments[W1]["items"]
    rel = {c["issue_id"]: c for c in snap.read("AAA", "relations")}
    assert rel[W1]["error"] == "404" and rel[W2]["items"]
    assert result["unavailable"] == {}
    assert snap.is_complete("AAA", "comments")


def test_group_item_list_404_recorded_per_row(tmp_path):
    ce = FakeCE()
    ce.not_found = {"cycles/cyc/cycle-issues/"}
    _, snap, result, _ = run(tmp_path, ce)
    cycles = {c["id"]: c for c in snap.read("AAA", "cycles")}
    assert cycles["cyc"]["error"] == "404" and cycles["cyc"]["issue_ids"] == []
    assert cycles["cyc-arch"]["issue_ids"] == [W1, W2]
    assert "AAA/cycles" not in result["unavailable"]


def test_top_level_group_404_is_unavailable(tmp_path):
    ce = FakeCE()
    ce.not_found = {"/cycles/"}
    _, snap, result, _ = run(tmp_path, ce)
    assert "AAA/cycles" in result["unavailable"]


def test_archived_group_404_is_durable_and_shown(tmp_path, monkeypatch, capsys):
    ce = FakeCE()
    ce.not_found = {"archived-cycles/", "archived-modules/"}
    _, snap, result, _ = run(tmp_path, ce)
    assert [c["id"] for c in snap.read("AAA", "cycles")] == ["cyc"]
    assert set(result["partial_unavailable"]) == {
        f"{i}/{k}" for i in ("AAA", "BBB") for k in ("cycles", "modules")
    }
    man = json.loads((tmp_path / "snapshot" / "manifest.json").read_text())
    assert "archived-cycles/" in man["kinds"]["AAA/cycles"]["partial_unavailable"][0]
    assert man["kinds"]["AAA/cycles"]["complete"] is True
    assert "unavailable" not in man["kinds"]["AAA/cycles"]
    # Durable across a fresh load, and visible in the CLI.
    assert Snapshot(tmp_path).partial_unavailable() == result["partial_unavailable"]
    real = ReadClient
    monkeypatch.setattr(
        cli,
        "ReadClient",
        lambda base, ws, keys, rpm=60, **kw: real(
            base, ws, keys, 6000, transport=httpx2.MockTransport(FakeCE()), sleep=lambda s: None
        ),
    )
    for key, val in {
        "PLANE_CE_URL": BASE,
        "PLANE_CE_WORKSPACE": "ws",
        "PLANE_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path / "other"),
    }.items():
        monkeypatch.setenv(key, val)
    assert cli.main(["export"]) == 0
    assert "partially unavailable" not in capsys.readouterr().out


def test_cli_prints_partial_unavailable(tmp_path, monkeypatch, capsys):
    ce = FakeCE()
    ce.not_found = {"archived-modules/"}
    real = ReadClient
    monkeypatch.setattr(
        cli,
        "ReadClient",
        lambda base, ws, keys, rpm=60, **kw: real(
            base, ws, keys, 6000, transport=httpx2.MockTransport(ce), sleep=lambda s: None
        ),
    )
    for key, val in {
        "PLANE_CE_URL": BASE,
        "PLANE_CE_WORKSPACE": "ws",
        "PLANE_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, val)
    assert cli.main(["export"]) == 0
    out = capsys.readouterr().out
    assert "partially unavailable: AAA/modules: archived-modules/ not available (404)" in out


def test_error_body_never_stored_or_printed(tmp_path, monkeypatch, capsys):
    marker = "SECRET-BODY-MARKER"
    inner = FakeCE()

    def handler(request):
        path = request.url.path
        if path.endswith("/archived-work-items/"):
            return httpx2.Response(404, text=marker)
        return inner(request)

    real = ReadClient
    monkeypatch.setattr(
        cli,
        "ReadClient",
        lambda base, ws, keys, rpm=60, **kw: real(
            base, ws, keys, 6000, transport=httpx2.MockTransport(handler), sleep=lambda s: None
        ),
    )
    for key, val in {
        "PLANE_CE_URL": BASE,
        "PLANE_CE_WORKSPACE": "ws",
        "PLANE_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, val)
    assert cli.main(["export"]) == 0
    captured = capsys.readouterr()
    assert marker not in captured.out + captured.err
    for f in (tmp_path / "snapshot").rglob("*.json"):
        assert marker not in f.read_text()
    assert "unavailable: AAA/archived_work_items" in captured.out
