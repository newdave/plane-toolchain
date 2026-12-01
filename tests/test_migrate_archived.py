"""Archived work items from the CE UI JSON export: offline, fixture zips built in-test."""

from __future__ import annotations

import csv
import io
import json
import zipfile

import httpx2
import pytest

from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import archived as ar
from plane_toolchain.migrate import backfill as bf
from plane_toolchain.migrate.csv_export import export_project, marker, parse_marker
from plane_toolchain.migrate.http import WriteClient
from plane_toolchain.migrate.inventory import build_inventory, render_table
from plane_toolchain.migrate.rewrite import RewriteContext
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot
from plane_toolchain.migrate.state import State

PID = "11111111-1111-1111-1111-111111111111"
W1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1"
KEY = "secret-key-CLOUD"


def build(tmp_path):
    snap = Snapshot(tmp_path)
    snap.manifest["projects"]["AAA"] = {"id": PID, "name": "A"}
    snap.write(
        WORKSPACE,
        "members",
        [
            {
                "id": "u1",
                "email": "ann@example.test",
                "display_name": "annl",
                "first_name": "Ann",
                "last_name": "Lee",
            },
            {
                "id": "u2",
                "email": "bob@example.test",
                "display_name": "bobr",
                "first_name": " Bob ",
                "last_name": "Ray",
            },
            {
                "id": "u3",
                "email": "d1@example.test",
                "display_name": "d1",
                "first_name": "Cy",
                "last_name": "Dup",
            },
            {
                "id": "u4",
                "email": "d2@example.test",
                "display_name": "d2",
                "first_name": "Cy",
                "last_name": "Dup",
            },
        ],
        count=4,
    )
    snap.write(
        "AAA",
        "states",
        [
            {"id": "s1", "name": "Todo", "group": "unstarted"},
            {"id": "s2", "name": "Done", "group": "completed"},
        ],
        count=2,
    )
    snap.write("AAA", "labels", [{"id": "l1", "name": "Bug"}], count=1)
    snap.write("AAA", "cycles", [], count=0)
    snap.write("AAA", "modules", [], count=0)
    snap.write(
        "AAA",
        "work_items",
        [{"id": W1, "sequence_id": 1, "name": "Active", "state": "s1"}],
        count=1,
    )
    snap.write("AAA", "archived_work_items", {"unavailable": "x"}, count=0, unavailable="x")
    state = State(tmp_path / "state.json")
    state.put("project", PID, "cloud-p")
    for kind, ids in (("state", ("s1", "s2")), ("label", ("l1",)), ("member", ("u1", "u2"))):
        for i in ids:
            state.put(kind, i, "c" + i)
    return snap, state


def row(seq, **kw):
    base = {
        "ID": f"AAA-{seq}",
        "Project Identifier": "AAA",
        "Sequence ID": seq,
        "Name": f"Item {seq}",
        "Description": "plain text",
        "Priority": "High",
        "State": "Done",
        "Labels": ["bug"],
        "Module Name": [],
        "Cycle Name": "",
        "Assignees": ["Ann Lee"],
        "Created By": "bob  RAY",
        "Start Date": "2024-01-02",
        "Target Date": "2024-02-03",
        "Created At": "2024-01-01 10:20:30",
        "Archived At": "2024-05-05 00:00:00",
        "Parent": "",
        "Relations": {},
        "Comments": [],
        "Link": [],
    }
    base.update(kw)
    return base


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            data = content if isinstance(content, bytes) else json.dumps(content).encode()
            zf.writestr(name, data)
    return buf.getvalue()


# --- import ---------------------------------------------------------------------


def test_import_stores_normalised_rows(tmp_path):
    snap, _ = build(tmp_path)
    rows = [
        row(1),  # active in the API snapshot: skipped
        row(
            5,
            Assignees=["Ann Lee", "Cy Dup", "Nobody Here"],
            Priority="Urgent",
            **{"Module Name": ["Core", "Other"], "Cycle Name": "S1"},
        ),
        row(6, **{"Archived At": ""}),  # not archived
        row(
            7,
            Parent="AAA-5",
            Relations={"blocking": "AAA-1", "relates_to": ["AAA-5"]},
            Comments=[
                {"comment": "hi", "created_at": "2024-03-01 09:00:00", "created_by": "Ann Lee"}
            ],
            Link=["https://x.example.test"],
            State="Mystery",
            Labels=["bug", "nolabel"],
        ),
    ]
    res = ar.import_archived(snap, make_zip({"anything.json": rows}))
    assert res.imported == {"AAA": 2}
    assert res.skipped_active == {"AAA": 1}
    assert res.unmatched_people == ["Cy Dup", "Nobody Here"]
    stored = Snapshot(tmp_path).read("AAA", "archived_export")
    assert [r["id"] for r in stored] == ["AAA-5", "AAA-7"]
    r5, r7 = stored
    assert r5["assignees"] == ["u1"] and r5["created_by"] == "u2"
    assert r5["state"] == "s2" and r5["priority"] == "urgent" and r5["labels"] == ["l1"]
    assert r5["cycle_name"] == "S1" and r5["module_name"] == "Core"
    assert r5["dropped_names"] == ["Cy Dup", "Nobody Here"]
    assert r5["archived_at"].startswith("2024-05-05")
    assert r7["parent"] == "AAA-5" and r7["state"] is None and r7["labels"] == ["l1"]
    assert r7["relations"] == {"blocking": ["AAA-1"], "relates_to": ["AAA-5"]}
    assert r7["comments"][0]["created_by"] == "Ann Lee"
    assert r7["links"] == ["https://x.example.test"]
    assert any("Mystery" in n for n in res.notes) and any("nolabel" in n for n in res.notes)
    assert r5["module_names"] == ["Core", "Other"]
    assert snap.is_complete("AAA", "archived_export")


def test_import_detects_content_not_names_and_combines(tmp_path):
    snap, _ = build(tmp_path)
    snap.manifest["projects"]["BBB"] = {"id": "p2", "name": "B"}
    rows = [row(5), row(2, ID="BBB-2", **{"Project Identifier": "BBB", "Sequence ID": 2})]
    res = ar.import_archived(
        snap,
        make_zip({"notes.txt": b"hello", "d/weird": [], "x.json": rows, "y.json": [row(5)]}),
    )
    assert res.imported == {"AAA": 1, "BBB": 1}


def test_import_real_ce_date_formats(tmp_path):
    snap, _ = build(tmp_path)
    stamp = "Mon, 01 Dec 2026 07:35:39 UTC+0000"
    rows = [
        row(
            5,
            **{
                "Start Date": "Mon, 01 Dec 2026",
                "Target Date": "Fri, 05 Jan 2024",
                "Created At": stamp,
                "Archived At": "Tue, 02 Dec 2026 11:00:00 +0000",
            },
            Comments=[
                {"comment": "a", "created_at": stamp, "created_by": "Ann Lee"},
                {"comment": "b", "created_at": "Mon, 01 Dec 2026", "created_by": "Ann Lee"},
            ],
        ),
        row(
            6,
            **{
                "Created At": "Mon, 01 Dec 2026 07:35:39 ",
                "Archived At": "Mon, 01 Dec 2026 07:35:39",
            },
        ),
    ]
    res = ar.import_archived(snap, make_zip({"a.json": rows}))
    r5, r6 = snap.read("AAA", "archived_export")
    assert (r5["start_date"], r5["target_date"]) == ("2026-12-01", "2024-01-05")
    assert (r5["created_at"], r5["archived_at"]) == ("2026-12-01", "2026-12-02")
    assert [c["created_at"] for c in r5["comments"]] == ["2026-12-01", "2026-12-01"]
    assert r6["created_at"] == "2026-12-01" and r6["archived_at"] == "2026-12-01"
    assert not any("unparseable" in n for n in res.notes)


def test_import_unparseable_archived_at_is_sentinel_and_reported(tmp_path):
    snap, _ = build(tmp_path)
    res = ar.import_archived(
        snap, make_zip({"a.json": [row(6, **{"Archived At": "Zzz, 99 Foo 2026"})]})
    )
    (r6,) = snap.read("AAA", "archived_export")
    assert r6["archived_at"] == ar.ARCHIVED_UNKNOWN
    assert any("AAA-6" in n and "Archived At" in n for n in res.notes)


def test_import_empty_project_is_recorded(tmp_path):
    snap, _ = build(tmp_path)
    res = ar.import_archived(snap, make_zip({"a.json": []}))
    assert res.imported == {"AAA": 0}
    assert snap.read("AAA", "archived_export") == []


def test_import_unknown_project_and_unusable_rows_reported(tmp_path):
    snap, _ = build(tmp_path)
    res = ar.import_archived(
        snap,
        make_zip(
            {"a.json": [row(9, ID="ZZZ-9", **{"Project Identifier": "ZZZ"}), {"ID": "??"}, 3]}
        ),
    )
    assert res.imported == {"AAA": 0}
    assert any("ZZZ" in n for n in res.notes)
    assert any("unusable" in n for n in res.notes)


def test_import_dates_lenient_and_unparseable_reported(tmp_path):
    snap, _ = build(tmp_path)
    rows = [
        row(
            5,
            **{"Start Date": "02 Jan 2024", "Target Date": "garbage", "Created At": "Jan 1, 2024"},
        ),
        row(6, **{"Archived At": "sometime"}),
    ]
    res = ar.import_archived(snap, make_zip({"a.json": rows}))
    r5, r6 = snap.read("AAA", "archived_export")
    assert r5["start_date"].startswith("2024-01-02") and r5["created_at"].startswith("2024-01-01")
    assert r5["target_date"] == ""
    assert r6["archived_at"] == ar.ARCHIVED_UNKNOWN
    assert any("garbage" in n and "AAA-5" in n for n in res.notes)


@pytest.mark.parametrize(
    "name", ["../evil.json", "/abs.json", "a/../../b.json", "C:/x.json", "a\\..\\b.json"]
)
def test_import_rejects_bad_member_paths(tmp_path, name):
    snap, _ = build(tmp_path)
    with pytest.raises(ar.ArchivedError, match="unsafe"):
        ar.import_archived(snap, make_zip({name: [row(5)]}))
    assert snap.read("AAA", "archived_export") is None


def test_import_rejects_oversize_declared_and_actual(tmp_path, monkeypatch):
    snap, _ = build(tmp_path)
    monkeypatch.setattr(ar, "MAX_TOTAL_BYTES", 50)
    with pytest.raises(ar.ArchivedError, match="200 MB|too large|limit"):
        ar.import_archived(snap, make_zip({"a.json": [row(5)]}))


def test_import_rejects_lying_size_header(tmp_path, monkeypatch):
    snap, _ = build(tmp_path)
    data = make_zip({"a.json": [row(5)]})
    real = zipfile.ZipFile.infolist

    def lying(self):
        infos = real(self)
        for i in infos:
            i.file_size = 1
        return infos

    monkeypatch.setattr(zipfile.ZipFile, "infolist", lying)
    monkeypatch.setattr(
        zipfile.ZipFile, "open", lambda self, info: io.BytesIO(b"[" + b" " * 200 + b"]")
    )
    monkeypatch.setattr(ar, "MAX_TOTAL_BYTES", 100)
    with pytest.raises(ar.ArchivedError, match="limit"):
        ar.import_archived(snap, data)


def test_import_rejects_bad_zip_bad_json_and_no_export(tmp_path):
    snap, _ = build(tmp_path)
    with pytest.raises(ar.ArchivedError, match="not a zip"):
        ar.import_archived(snap, b"nope")
    with pytest.raises(ar.ArchivedError, match="JSON"):
        ar.import_archived(snap, make_zip({"a.json": b"{not json"}))
    with pytest.raises(ar.ArchivedError, match="no work item export"):
        ar.import_archived(snap, make_zip({"a.json": {"x": 1}, "b.txt": b"x"}))


def test_import_skips_mac_resource_forks(tmp_path):
    snap, _ = build(tmp_path)
    res = ar.import_archived(snap, make_zip({"__MACOSX/._a.json": b"\x00\x01", "a.json": [row(5)]}))
    assert res.imported == {"AAA": 1}


def test_import_never_extracts_to_disk(tmp_path, monkeypatch):
    snap, _ = build(tmp_path)
    monkeypatch.setattr(zipfile.ZipFile, "extract", lambda *a, **k: pytest.fail("extract"))
    monkeypatch.setattr(zipfile.ZipFile, "extractall", lambda *a, **k: pytest.fail("extract"))
    ar.import_archived(snap, make_zip({"a.json": [row(5)]}))


# --- markers and csv ------------------------------------------------------------


def test_parse_marker_accepts_uuid_and_project_sequence():
    assert parse_marker(f"x\n{marker(W1)}") == W1
    assert parse_marker("x\n[ce:AAA-12]") == "AAA-12"
    assert parse_marker("x\n[ce:nonsense]") is None


def test_csv_merges_archived_rows(tmp_path):
    snap, state = build(tmp_path)
    ar.import_archived(
        snap,
        make_zip(
            {
                "a.json": [
                    row(
                        5,
                        Assignees=["Ann Lee", "Nobody Here"],
                        **{"Cycle Name": "S1", "Module Name": ["Core"]},
                    )
                ]
            }
        ),
    )
    res = export_project(snap, state, "AAA")
    assert res.rows == 2
    assert "Nobody Here" in res.dropped_people
    assert not any("not imported" in n for n in res.notes)
    out = list(csv.DictReader(io.StringIO(res.path.read_text())))
    arch = next(r for r in out if r["Title"] == "Item 5")
    assert arch["Description"] == "plain text\n[ce:AAA-5]"
    assert arch["State"] == "Done" and arch["Priority"] == "high"
    assert arch["Assignees"] == "ann@example.test" and arch["Labels"] == "Bug"
    assert arch["Cycle"] == "S1" and arch["Module"] == "Core"
    assert arch["Created By"] == "bob@example.test"
    assert arch["Start Date"] == "2024-01-02" and arch["Created At"] == "2024-01-01"
    assert parse_marker(arch["Description"]) == "AAA-5"


def test_csv_notes_when_export_not_imported(tmp_path):
    snap, state = build(tmp_path)
    res = export_project(snap, state, "AAA")
    assert res.rows == 1
    assert any("import-archived" in n for n in res.notes)


# --- backfill -------------------------------------------------------------------


class Cloud:
    def __init__(self):
        self.requests = []
        self.items = {
            "cw1": {"id": "cw1", "description_html": f"<p>{marker(W1)}</p>", "state": "cs1"},
            "cw5": {
                "id": "cw5",
                "description_html": "<p>plain text</p><p>[ce:AAA-5]</p>",
                "state": "cs2",
            },
            "cw7": {"id": "cw7", "description_html": "<p>[ce:AAA-7]</p>", "state": "cs1"},
        }
        self.comments, self.links, self.relations = {}, {}, {}

    def __call__(self, request):
        import re

        path = request.url.path.removeprefix("/api/v1/workspaces/ws/")
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        page = {"next_page_results": False}
        R = httpx2.Response
        if path == "projects/cloud-p/work-items/" and request.method == "GET":
            return R(200, json={"results": list(self.items.values()), **page})
        if path == "projects/cloud-p/states/":
            return R(
                200,
                json={
                    "results": [
                        {"id": "cs1", "group": "unstarted"},
                        {"id": "cs2", "group": "completed"},
                    ],
                    **page,
                },
            )
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/", path)
        if m and request.method == "GET":
            return R(200, json=self.items[m[1]])
        if m and request.method == "PATCH":
            self.items[m[1]].update(body)
            return R(200, json=self.items[m[1]])
        if re.fullmatch(r"projects/cloud-p/work-items/\w+/archive/", path):
            return R(204)
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/(comments|links)/", path)
        if m:
            store = getattr(self, m[2])
            if request.method == "GET":
                return R(200, json={"results": store.get(m[1], []), **page})
            row_ = {"id": f"n{len(self.requests)}", **body}
            store.setdefault(m[1], []).append(row_)
            return R(201, json=row_)
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/relations/", path)
        if m:
            if request.method == "GET":
                return R(200, json=self.relations.get(m[1], {}))
            self.relations.setdefault(m[1], {}).setdefault(body["relation_type"], []).extend(
                body["issues"]
            )
            return R(201, json=[])
        raise AssertionError(f"unexpected {request.method} {path}")

    def of(self, method, pattern):
        import re

        return [(p, b) for m, p, b in self.requests if m == method and re.search(pattern, p)]


def backfill(tmp_path, rows, *, cloud=None):
    snap, state = build(tmp_path)
    ar.import_archived(snap, make_zip({"a.json": rows}))
    cloud = cloud or Cloud()
    client = WriteClient(
        "https://cloud.example.test",
        "ws",
        [KEY],
        6000,
        transport=httpx2.MockTransport(cloud),
        sleep=lambda s: None,
    )
    ctx = RewriteContext(
        state=state,
        ce_url="https://ce.example.test",
        ce_workspace="cews",
        app_url="https://app.example.test",
        cloud_workspace="cloudws",
    )
    b = bf.Backfill(client, snap, state, ctx, log=lambda m: None)
    return b, cloud, state


FULL = [
    row(5),
    row(
        7,
        Parent="AAA-1",
        State="Todo",
        Relations={"blocking": "AAA-1", "relates_to": "AAA-5"},
        Comments=[
            {
                "comment": "first <b>\nsecond",
                "created_at": "2024-03-01 09:00:00",
                "created_by": "Ann Lee",
            },
        ],
        Link=["https://x.example.test/a"],
    ),
]


def test_backfill_maps_project_sequence_markers_and_runs_every_phase(tmp_path):
    b, cloud, state = backfill(tmp_path, FULL)
    res = b.run()
    assert state.get("workitem", "AAA-5") == "cw5"
    assert state.get("workitem", "AAA-7") == "cw7"
    assert state.get("workitem", W1) == "cw1"
    # description: plain text, marker gone
    assert "[ce:" not in cloud.items["cw5"]["description_html"]
    assert "plain text" in cloud.items["cw5"]["description_html"]
    # parent via PROJ-n resolved through the active snapshot
    assert cloud.items["cw7"]["parent"] == "cw1"
    # relations through both sources, canonical
    assert cloud.relations["cw1"]["blocked_by"] == ["cw7"]
    assert cloud.relations
    rel_types = {t for r in cloud.relations.values() for t in r}
    assert rel_types <= {"blocked_by", "relates_to"} and "blocked_by" in rel_types
    # comments carry attribution prefix with export name and date
    ((path, body),) = cloud.of("POST", r"cw7/comments/")
    assert "Originally by Ann Lee on 2024-03-01T09:00:00 (CE)" in body["comment_html"]
    assert "first &lt;b&gt;" in body["comment_html"] and "second" in body["comment_html"]
    assert body["external_id"] == "AAA-7#c0"
    # links
    ((path, body),) = cloud.of("POST", r"cw7/links/")
    assert body["url"] == "https://x.example.test/a"
    # archive: AAA-5 is completed -> archived; AAA-7 is unstarted -> reported
    assert [p for p, _ in cloud.of("POST", r"/archive/")] == [
        "projects/cloud-p/work-items/cw5/archive/"
    ]
    assert any("AAA-7" in r for r in res.reports["archive_not_done"])
    assert res.errors == []


def test_backfill_archived_rerun_makes_no_writes(tmp_path):
    b, cloud, state = backfill(tmp_path, FULL)
    b.run()
    before = len([r for r in cloud.requests if r[0] != "GET"])
    b.run()
    assert len([r for r in cloud.requests if r[0] != "GET"]) == before


def test_backfill_archived_row_joins_every_named_module_once(tmp_path):
    snap, state = build(tmp_path)
    snap.write(
        "AAA",
        "modules",
        [
            {"id": "m1", "name": "Core", "issue_ids": []},
            {"id": "m2", "name": "Extra", "issue_ids": []},
        ],
        count=2,
    )
    state.put("module", "m1", "cm1")
    state.put("module", "m2", "cm2")
    rows = [row(5, **{"Module Name": ["Core", "extra", "Ghost"]})]
    ar.import_archived(snap, make_zip({"a.json": rows}))
    cloud = Cloud()
    cloud_route = cloud.__call__

    def with_modules(request):
        if request.url.path.endswith("/module-issues/"):
            cloud.requests.append(
                (
                    request.method,
                    request.url.path.removeprefix("/api/v1/workspaces/ws/"),
                    json.loads(request.content),
                )
            )
            return httpx2.Response(201, json={})
        return cloud_route(request)

    client = WriteClient(
        "https://cloud.example.test",
        "ws",
        [KEY],
        6000,
        transport=httpx2.MockTransport(with_modules),
        sleep=lambda s: None,
    )
    ctx = RewriteContext(
        state=state,
        ce_url="https://ce.example.test",
        ce_workspace="cews",
        app_url="https://app.example.test",
        cloud_workspace="cloudws",
    )
    b = bf.Backfill(client, snap, state, ctx, log=lambda m: None)
    res = b.run(["match", "modules"])
    posts = cloud.of("POST", r"module-issues/")
    assert posts == [("projects/cloud-p/modules/cm2/module-issues/", {"issues": ["cw5"]})]
    assert res.reports["archived_module_unmatched"] == ["AAA AAA-5 Ghost"]
    b.run(["match", "modules"])
    assert len(cloud.of("POST", r"module-issues/")) == 1


def test_backfill_unresolved_parent_reported(tmp_path):
    b, cloud, state = backfill(tmp_path, [row(7, Parent="AAA-99")])
    res = b.run(["match", "parents"])
    assert any("AAA-7" in r and "AAA-99" in r for r in res.reports["parent_unmapped"])


def test_backfill_without_export_reports_not_imported(tmp_path):
    snap, state = build(tmp_path)
    cloud = Cloud()
    client = WriteClient(
        "https://cloud.example.test",
        "ws",
        [KEY],
        6000,
        transport=httpx2.MockTransport(cloud),
        sleep=lambda s: None,
    )
    ctx = RewriteContext(
        state=state,
        ce_url="https://ce.example.test",
        ce_workspace="cews",
        app_url="https://app.example.test",
        cloud_workspace="cloudws",
    )
    res = bf.Backfill(client, snap, state, ctx, log=lambda m: None).run(["match"])
    assert res.reports["archived_not_imported"] == ["AAA"]


def test_marker_regex_in_find_marker():
    assert bf.find_marker({"description_html": "<p>[ce:AAA-12]</p>"}) == "AAA-12"


# --- inventory and cli ----------------------------------------------------------


def test_inventory_counts_export_or_says_not_imported(tmp_path):
    snap, _ = build(tmp_path)
    inv = build_inventory(snap)
    assert inv["projects"]["AAA"]["archived_export"] == "not imported"
    assert "not imported" in render_table(inv)
    assert inv["totals"]["work_items_archived"] == 0
    ar.import_archived(snap, make_zip({"a.json": [row(5), row(6)]}))
    inv = build_inventory(snap)
    assert inv["projects"]["AAA"]["archived_export"] == 2
    assert inv["projects"]["AAA"]["work_items_archived"] == 2
    assert inv["totals"]["work_items_archived"] == 2


def test_cli_import_archived(tmp_path, monkeypatch, capsys):
    snap, _ = build(tmp_path / "data")
    zpath = tmp_path / "export.zip"
    zpath.write_bytes(make_zip({"a.json": [row(5, Assignees=["Nobody Here"])]}))
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path / "data"))
    assert cli.main(["import-archived", "--zip", str(zpath)]) == 0
    out = capsys.readouterr().out
    assert "AAA: 1 archived" in out and "Nobody Here" in out
    assert "@" not in out


def test_cli_import_archived_errors(tmp_path, monkeypatch, capsys):
    build(tmp_path / "data")
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path / "data"))
    assert cli.main(["import-archived", "--zip", str(tmp_path / "missing.zip")]) == 1
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"nope")
    assert cli.main(["import-archived", "--zip", str(bad)]) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_import_archived_needs_snapshot(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path / "empty"))
    z = tmp_path / "e.zip"
    z.write_bytes(make_zip({"a.json": []}))
    assert cli.main(["import-archived", "--zip", str(z)]) == 1
    assert "export first" in capsys.readouterr().err
