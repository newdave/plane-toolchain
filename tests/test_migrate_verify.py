"""Verify tests: fake Cloud transport plus a hand-built snapshot (no network, GET only)."""

from __future__ import annotations

import json
import re
import stat

import httpx2
import pytest

from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import verify as vf
from plane_toolchain.migrate.archived import ARCHIVED_KIND
from plane_toolchain.migrate.http import WriteClient
from plane_toolchain.migrate.rewrite import RewriteContext
from plane_toolchain.migrate.setup import EXTERNAL_SOURCE
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot
from plane_toolchain.migrate.state import State

BASE = "https://cloud.example.test"
KEY = "secret-key-CLOUD"
PID = "ce-p1"
W1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1"
W2 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa2"
ARCH = "AAA-3"
EXT = EXTERNAL_SOURCE


class FakeCloud:
    def __init__(self):
        self.requests: list[tuple[str, str]] = []
        self.archived_404 = False
        self.hide_archived = False  # real Cloud: archived items 404 on every item route
        self.stray_archived: list[dict] = []
        self.items = {
            "cw1": {
                "id": "cw1",
                "sequence_id": 11,
                "name": "One",
                "priority": "high",
                "state": "cs1",
                "labels": ["cl1"],
                "assignees": ["cu1"],
                "start_date": "2024-01-01",
                "target_date": "2024-02-01",
                "parent": None,
                "archived_at": None,
                "description_html": "<p>One body</p>",
            },
            "cw2": {
                "id": "cw2",
                "sequence_id": 12,
                "name": "Two",
                "priority": None,
                "state": {"id": "cs1"},
                "labels": [],
                "assignees": [],
                "start_date": None,
                "target_date": None,
                "parent": "cw1",
                "archived_at": "2024-03-01T00:00:00Z",
                "description_html": "<p>Two body</p>",
            },
            "cw3": {
                "id": "cw3",
                "sequence_id": 13,
                "name": "Old three",
                "priority": "low",
                "state": "cs1",
                "labels": [],
                "assignees": [],
                "start_date": None,
                "target_date": None,
                "parent": None,
                "archived_at": "2023-01-01T00:00:00Z",
                "description_html": "<p>Three body</p>",
            },
        }
        self.comments = {
            "cw1": [{"id": "x1", "external_source": EXT, "comment_html": "<p>hi</p>"}],
            "cw3": [{"id": "x2", "external_source": EXT, "comment_html": "<p>old</p>"}],
        }
        self.links = {"cw1": [{"id": "l1", "url": "https://example.test/a"}]}
        self.relations = {"cw1": {"relates_to": [{"id": "cw3"}]}}
        self.cycle_issues = {"ccy1": [{"issue": "cw1"}]}
        self.module_issues = {"cmo1": [{"id": "cw1"}, {"id": "cw3"}]}
        self.pages = {
            "cpg1": {
                "id": "cpg1",
                "name": "Spec",
                "description_html": "<p>page</p>",
                "archived_at": None,
            }
        }
        self.missing: set[str] = set()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET", f"verify must not write: {request.method} {request.url}"
        assert request.headers["X-API-Key"] == KEY
        path = request.url.path.removeprefix("/api/v1/workspaces/ws/")
        self.requests.append((request.method, path))
        page = {"next_page_results": False}
        if path == "projects/cloud-p/archived-work-items":
            if self.archived_404:
                return httpx2.Response(404, json={})
            rows = [
                i for k, i in self.items.items() if i.get("archived_at") and k not in self.missing
            ] + self.stray_archived
            return httpx2.Response(200, json={"results": rows, **page})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)(/.*)?", path)
        if self.hide_archived and m and (self.items.get(m[1]) or {}).get("archived_at"):
            return httpx2.Response(404, json={"error": "secret-body"})
        if path == "projects/cloud-p/work-items/":
            return httpx2.Response(200, json={"results": list(self.items.values()), **page})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/", path)
        if m:
            if m[1] in self.missing or m[1] not in self.items:
                return httpx2.Response(404, json={"error": "secret-body"})
            return httpx2.Response(200, json=self.items[m[1]])
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/comments/", path)
        if m:
            return httpx2.Response(200, json={"results": self.comments.get(m[1], []), **page})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/links/", path)
        if m:
            return httpx2.Response(200, json={"results": self.links.get(m[1], []), **page})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/relations/", path)
        if m:
            return httpx2.Response(200, json=self.relations.get(m[1], {}))
        m = re.fullmatch(r"projects/cloud-p/cycles/(\w+)/cycle-issues/", path)
        if m:
            return httpx2.Response(200, json={"results": self.cycle_issues.get(m[1], []), **page})
        m = re.fullmatch(r"projects/cloud-p/modules/(\w+)/module-issues/", path)
        if m:
            return httpx2.Response(200, json={"results": self.module_issues.get(m[1], []), **page})
        m = re.fullmatch(r"projects/cloud-p/pages/(\w+)/", path)
        if m:
            if m[1] in self.pages:
                return httpx2.Response(200, json=self.pages[m[1]])
            return httpx2.Response(404, json={})
        raise AssertionError(f"unexpected GET {path}")


def build(tmp_path):
    snap = Snapshot(tmp_path)
    snap.manifest["projects"] = {"AAA": {"id": PID, "name": "Alpha"}}
    snap.write(
        WORKSPACE,
        "members",
        [
            {"id": "u1", "email": "one@example.test", "display_name": "One"},
            {"id": "u2", "email": "two@example.test", "display_name": "Two"},
        ],
        count=2,
    )
    snap.write(
        "AAA",
        "work_items",
        [
            {
                "id": W1,
                "sequence_id": 1,
                "name": "One",
                "priority": "high",
                "state": "s1",
                "labels": ["l1", "l-unmapped"],
                "assignees": ["u1", "u2"],  # u2 has no Cloud member: tolerated
                "start_date": "2024-01-01",
                "target_date": "2024-02-01",
                "description_html": "<p>One body</p>",
            },
            {
                "id": W2,
                "sequence_id": 2,
                "name": "Two",
                "priority": "none",
                "state": "s1",
                "parent": W1,
                "archived_at": "2024-03-01T00:00:00Z",
                "description_html": "",
                "description_stripped": "Two body",
            },
        ],
        count=2,
    )
    snap.write(
        "AAA",
        ARCHIVED_KIND,
        [
            {
                "id": ARCH,
                "project": "AAA",
                "sequence_id": 3,
                "name": "Old three",
                "description_stripped": "Three body",
                "priority": "low",
                "state": "s1",
                "labels": [],
                "assignees": [],
                "archived_at": "2023-01-01T00:00:00Z",
                "relations": {"relates_to": ["AAA-1"]},
                "comments": [{"comment": "old", "created_at": "2023-01-01", "created_by": "One"}],
                "links": [],
                "module_name": "Mod",
                "module_names": ["Mod"],
            }
        ],
        count=1,
    )
    snap.write("AAA", "cycles", [{"id": "cy1", "name": "S1", "issue_ids": [W1]}], count=1)
    snap.write("AAA", "modules", [{"id": "m1", "name": "Mod", "issue_ids": [W1]}], count=1)
    snap.write(
        "AAA",
        "comments",
        [{"issue_id": W1, "items": [{"id": "cm1", "comment_html": "<p>hi</p>"}]}],
        count=1,
    )
    snap.write(
        "AAA",
        "links",
        [{"issue_id": W1, "items": [{"id": "lk1", "url": "https://example.test/a"}]}],
        count=1,
    )
    snap.write("AAA", "relations", [], count=0)
    snap.write(
        "AAA",
        "pages",
        [{"id": "p1", "name": "Spec", "description_html": "<p>page</p>"}],
        count=1,
    )
    state = State(tmp_path / "state.json")
    for kind, ce, cloud in [
        ("project", PID, "cloud-p"),
        ("state", "s1", "cs1"),
        ("label", "l1", "cl1"),
        ("member", "u1", "cu1"),
        ("workitem", W1, "cw1"),
        ("workitem", W2, "cw2"),
        ("workitem", ARCH, "cw3"),
        ("cycle", "cy1", "ccy1"),
        ("module", "m1", "cmo1"),
        ("page", "p1", "cpg1"),
    ]:
        state.put(kind, ce, cloud)
    return snap, state


def make(tmp_path, cloud=None):
    cloud = cloud or FakeCloud()
    snap, state = build(tmp_path)
    client = WriteClient(
        BASE, "ws", [KEY], 6000, transport=httpx2.MockTransport(cloud), sleep=lambda s: None
    )
    ctx = RewriteContext(
        state=state,
        ce_url="https://ce.example.test",
        ce_workspace="cews",
        app_url="https://app.example.test",
        cloud_workspace="cloudws",
    )
    return vf.Verify(client, snap, state, ctx), cloud, snap, state


def kinds(res):
    return sorted({m.kind for m in res.mismatches})


# --- clean ----------------------------------------------------------------------


def test_clean_match_has_no_mismatches(tmp_path):
    v, cloud, _snap, _state = make(tmp_path)
    res = v.run()
    assert res.mismatches == []
    assert res.ok
    assert res.counts["items.checked"] == 3
    assert res.counts["items.archived"] == 2
    assert res.counts["comments.expected"] == 2 and res.counts["comments.found"] == 2
    assert res.counts["pages.checked"] == 1
    assert res.idmap["AAA"] == {"AAA-1": "AAA-11", "AAA-2": "AAA-12", "AAA-3": "AAA-13"}
    assert {r[0] for r in cloud.requests} == {"GET"}


def test_unmapped_people_and_labels_are_skips_not_mismatches(tmp_path):
    v, *_ = make(tmp_path)
    res = v.run()
    reasons = " ".join(s.reason for s in res.skips)
    assert "assignee" in reasons and "label" in reasons


def test_archived_item_fetched_by_retrieve_when_not_listed(tmp_path):
    v, cloud, *_ = make(tmp_path)
    v.run()
    assert ("GET", "projects/cloud-p/work-items/cw3/") in cloud.requests


# --- each mismatch type -----------------------------------------------------------


def change(item, **kw):
    def f(cloud):
        cloud.items[item].update(kw)

    return f


@pytest.mark.parametrize(
    ("mutate", "kind"),
    [
        (change("cw1", name="Other"), "name"),
        (change("cw1", priority="low"), "priority"),
        (change("cw1", state="other"), "state"),
        (change("cw1", labels=[]), "labels"),
        (change("cw1", assignees=["zzz"]), "assignees"),
        (change("cw1", start_date="2024-01-02"), "start_date"),
        (change("cw1", target_date=None), "target_date"),
        (change("cw2", parent=None), "parent"),
        (change("cw2", archived_at=None), "archive"),
        (change("cw1", archived_at="2024-01-01"), "archive"),
        (change("cw1", description_html="<p>different</p>"), "description"),
    ],
)
def test_field_mismatch(tmp_path, mutate, kind):
    cloud = FakeCloud()
    mutate(cloud)
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert kind in kinds(res)
    assert not res.ok
    assert all("Other" not in m.detail for m in res.mismatches)


def test_description_tolerates_whitespace_and_markup(tmp_path):
    cloud = FakeCloud()
    cloud.items["cw1"]["description_html"] = "<p>One\n  body</p>\n"
    v, *_ = make(tmp_path, cloud)
    assert v.run().ok


def test_dates_tolerate_timestamp_suffix(tmp_path):
    cloud = FakeCloud()
    cloud.items["cw1"]["start_date"] = "2024-01-01T00:00:00Z"
    v, *_ = make(tmp_path, cloud)
    assert v.run().ok


def test_missing_in_cloud_and_unmapped(tmp_path):
    cloud = FakeCloud()
    cloud.missing.add("cw3")
    v, _c, _s, state = make(tmp_path, cloud)
    state._ids["workitem"].pop(W2)
    res = v.run()
    refs = {(m.kind, m.ref) for m in res.mismatches}
    assert ("missing", ARCH) in refs
    assert ("missing", "AAA-2") in refs
    assert "AAA-2" not in res.idmap["AAA"]


def test_comment_count_mismatch(tmp_path):
    cloud = FakeCloud()
    cloud.comments["cw1"] = []
    v, *_ = make(tmp_path, cloud)
    assert "comments" in kinds(v.run())


def test_comments_from_other_sources_not_counted(tmp_path):
    cloud = FakeCloud()
    cloud.comments["cw1"].append({"id": "n", "external_source": None})
    v, *_ = make(tmp_path, cloud)
    assert v.run().ok


def test_link_count_mismatch(tmp_path):
    cloud = FakeCloud()
    cloud.links["cw1"] = []
    v, *_ = make(tmp_path, cloud)
    assert "links" in kinds(v.run())


def test_relation_mismatch_either_side(tmp_path):
    cloud = FakeCloud()
    cloud.relations = {}
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert "relations" in kinds(res)
    assert res.counts["relations.expected"] == 1 and res.counts["relations.found"] == 0


def test_relation_found_on_either_item(tmp_path):
    cloud = FakeCloud()
    cloud.relations = {"cw3": {"relates_to": [{"id": "cw1"}]}}
    v, *_ = make(tmp_path, cloud)
    assert v.run().ok


def test_cycle_and_module_membership(tmp_path):
    cloud = FakeCloud()
    cloud.cycle_issues["ccy1"] = []
    cloud.module_issues["cmo1"] = [{"id": "cw1"}]  # archived item missing from module
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert {"cycle", "module"} <= set(kinds(res))


def test_page_mismatches(tmp_path):
    cloud = FakeCloud()
    cloud.pages["cpg1"]["name"] = "Renamed"
    cloud.pages["cpg1"]["description_html"] = "<p>other</p>"
    cloud.pages["cpg1"]["archived_at"] = "2024-01-01"
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert {"page_name", "page_description", "page_archive"} <= set(kinds(res))


def test_page_missing(tmp_path):
    cloud = FakeCloud()
    cloud.pages = {}
    v, *_ = make(tmp_path, cloud)
    assert ("missing", "page p1") in {(m.kind, m.ref) for m in v.run().mismatches}


def test_unmapped_page_is_missing(tmp_path):
    v, _c, _s, state = make(tmp_path)
    state._ids["page"].clear()
    assert "missing" in kinds(v.run())


# --- host and marker flags ----------------------------------------------------------


def test_ce_host_and_marker_flagged(tmp_path):
    cloud = FakeCloud()
    cloud.items["cw1"]["description_html"] = (
        '<p>One body <a href="https://ce.example.test/x">l</a></p><p>[ce:' + W1 + "]</p>"
    )
    cloud.comments["cw1"][0]["comment_html"] = "<a href='https://ce.example.test/y'>y</a>"
    cloud.pages["cpg1"]["description_html"] = "<p>page</p><p>[ce:zzz]</p>"
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    flagged = {(m.kind, m.ref) for m in res.mismatches}
    assert ("ce_host", "AAA-1") in flagged
    assert ("ce_marker", "AAA-1") in flagged
    assert ("ce_host", "AAA-1 comment") in flagged
    assert ("ce_marker", "page p1") in flagged


# --- scope and errors -----------------------------------------------------------------


def test_only_project_and_unknown(tmp_path):
    v, *_ = make(tmp_path)
    assert v.run("AAA").ok
    with pytest.raises(vf.VerifyError, match="not in the snapshot"):
        v.run("ZZZ")


def test_unmapped_project_refused(tmp_path):
    v, _c, _s, state = make(tmp_path)
    state._ids["project"].clear()
    with pytest.raises(vf.VerifyError, match="setup --project AAA"):
        v.run()


def test_no_snapshot(tmp_path):
    v, _c, snap, _s = make(tmp_path)
    snap.manifest["projects"] = {}
    with pytest.raises(vf.VerifyError, match="run export first"):
        v.run()


def test_api_error_on_one_item_recorded_not_fatal(tmp_path):
    cloud = FakeCloud()
    cloud.missing.add("cw3")
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    miss = [m for m in res.mismatches if m.kind == "missing"]
    assert miss and all("secret-body" not in m.detail for m in miss)


# --- report ---------------------------------------------------------------------------


def test_report_files(tmp_path):
    cloud = FakeCloud()
    cloud.items["cw1"]["name"] = "Changed"
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    md, js = vf.write_report(tmp_path, res)
    assert md == tmp_path / "report.md" and js == tmp_path / "report.json"
    for p in (md, js):
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    data = json.loads(js.read_text())
    assert data["ok"] is False
    assert data["idmap"]["AAA"]["AAA-1"] == "AAA-11"
    assert data["mismatches"][0]["kind"] == "name"
    assert data["losses"] and data["counts"]["items.checked"] == 3
    text = md.read_text()
    assert "AAA-1" in text and "AAA-11" in text and "Attachments" in text
    assert "Changed" not in text and KEY not in text and "example.test" not in text


def test_report_clean(tmp_path):
    v, *_ = make(tmp_path)
    res = v.run()
    md, js = vf.write_report(tmp_path, res)
    assert json.loads(js.read_text())["ok"] is True
    assert "PASS" in md.read_text()


# --- CLI ------------------------------------------------------------------------------


def _env(monkeypatch, tmp_path, cloud):
    real = WriteClient
    monkeypatch.setattr(
        cli,
        "WriteClient",
        lambda base, ws, keys, rpm, **kw: real(
            base, ws, keys, rpm, transport=httpx2.MockTransport(cloud), sleep=lambda s: None
        ),
    )
    for k, v in {
        "PLANE_CE_URL": "https://ce.example.test",
        "PLANE_CE_WORKSPACE": "cews",
        "PLANE_CLOUD_URL": BASE,
        "PLANE_CLOUD_WORKSPACE": "ws",
        "PLANE_CLOUD_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PLANE_API_KEY", raising=False)


def test_cli_verify_pass(tmp_path, monkeypatch, capsys):
    build(tmp_path)
    _env(monkeypatch, tmp_path, FakeCloud())
    assert cli.main(["verify", "--project", "AAA"]) == 0
    out = capsys.readouterr().out
    assert "PASS" in out and "items.checked: 3" in out
    assert KEY not in out and "example.test" not in out and "AAA-11" not in out
    assert (tmp_path / "report.json").exists()


def test_cli_verify_fail_exit_1(tmp_path, monkeypatch, capsys):
    build(tmp_path)
    cloud = FakeCloud()
    cloud.items["cw1"]["name"] = "Changed"
    _env(monkeypatch, tmp_path, cloud)
    assert cli.main(["verify"]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "1 mismatch" in out and "Changed" not in out


def test_cli_verify_errors(tmp_path, monkeypatch, capsys):
    build(tmp_path)
    _env(monkeypatch, tmp_path, FakeCloud())
    assert cli.main(["verify", "--project", "ZZZ"]) == 1
    assert "not in the snapshot" in capsys.readouterr().err


def test_mise_task_has_no_virtualenv_leak():
    import pathlib

    text = pathlib.Path(__file__).resolve().parents[1].joinpath("mise.toml").read_text()
    block = text.split('[tasks."migrate:verify"]')[1].split("[tasks.")[0]
    assert "VIRTUAL_ENV = false" in block and "migrate verify" in block


# --- tolerances and unreadable reads ---------------------------------------------------


def test_cycle_by_name_nested_issue_and_unmatched_names(tmp_path):
    cloud = FakeCloud()
    cloud.cycle_issues["ccy1"] = [{"issue": {"id": "cw1"}}, {"issue": {"id": "cw3"}}]
    v, _c, snap, _s = make(tmp_path, cloud)
    rows = snap.read("AAA", ARCHIVED_KIND)
    rows[0].update(cycle_name="S1", module_names=["Mod", "Gone"])
    snap.write("AAA", ARCHIVED_KIND, rows, count=1)
    res = v.run()
    assert res.ok
    assert "module name matches no snapshot module" in " ".join(s.reason for s in res.skips)
    rows[0].update(cycle_name="Gone")
    snap.write("AAA", ARCHIVED_KIND, rows, count=1)
    assert "cycle name matches no snapshot cycle" in " ".join(s.reason for s in v.run().skips)


def test_unmapped_state_parent_cycle_and_module_are_skips(tmp_path):
    v, _c, _s, state = make(tmp_path)
    for kind in ("state", "cycle", "module"):
        state._ids[kind].clear()
    state._ids["workitem"].pop(W1)
    res = v.run()
    reasons = " ".join(s.reason for s in res.skips)
    for text in (
        "state has no Cloud mapping",
        "module has no Cloud mapping",
        "relation endpoint",
    ):
        assert text in reasons
    # a CE parent with no Cloud mapping is a mismatch, never a skip
    assert any(m.kind == "parent" and "no Cloud match" in m.detail for m in res.mismatches)


def test_unmapped_cycle_is_skip(tmp_path):
    v, _c, _s, state = make(tmp_path)
    state._ids["cycle"].clear()
    res = v.run()
    assert res.ok and any("cycle has no Cloud mapping" in s.reason for s in res.skips)


def test_unreadable_children_reported(tmp_path):
    class Broken(FakeCloud):
        def __call__(self, request):
            path = request.url.path
            if re.search(r"/(comments|links|relations|cycle-issues|module-issues)/$", path):
                return httpx2.Response(400, json={"error": "secret-body"})
            return super().__call__(request)

    v, *_ = make(tmp_path, Broken())
    res = v.run()
    assert {"comments", "links"} <= set(kinds(res))
    assert all("secret-body" not in m.detail for m in res.mismatches)
    reasons = " ".join(s.reason for s in res.skips)
    assert "relations unreadable" in reasons and "membership unreadable" in reasons


def test_error_entries_and_empty_pages_ignored(tmp_path):
    v, _c, snap, _s = make(tmp_path)
    snap.write("AAA", "comments", [{"issue_id": W1, "error": "404"}], count=1)
    snap.write("AAA", "relations", [{"issue_id": W1, "error": "x"}], count=1)
    snap.write("AAA", "pages", [{"id": "p9", "error": "x"}, {"id": "p8"}], count=2)
    res = v.run()
    assert res.counts["comments.expected"] == 1
    assert "pages.checked" not in res.counts


def test_page_unreadable_and_fatal_auth(tmp_path):
    cloud = FakeCloud()
    cloud.pages = {}
    v, *_ = make(tmp_path, cloud)
    assert any("unreadable" in m.detail for m in v.run().mismatches if m.kind == "missing")

    class Denied(FakeCloud):
        def __call__(self, request):
            return httpx2.Response(401, json={})

    v2, *_ = make(tmp_path / "x", Denied())
    with pytest.raises(vf.ApiError):
        v2.run()


# --- Cloud totals, strays, exact comments --------------------------------------------


def test_extra_cloud_item_fails_count_and_is_reported_unmapped(tmp_path):
    cloud = FakeCloud()
    cloud.items["stray"] = {"id": "stray", "sequence_id": 99, "archived_at": None}
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert not res.ok
    assert {"count", "unmapped_cloud_item"} <= set(kinds(res))
    stray = [m for m in res.mismatches if m.kind == "unmapped_cloud_item"]
    assert [m.ref for m in stray] == ["stray"] and "Cloud item is not in the mapping" in stray[
        0
    ].detail


def test_matching_totals_recorded_and_pass(tmp_path):
    v, *_ = make(tmp_path)
    res = v.run()
    assert res.ok
    c = res.by_project["AAA"]
    assert c["cloud_items.active.expected"] == c["cloud_items.active.found"]
    assert c["cloud_items.archived.expected"] == c["cloud_items.archived.found"] == 2


def test_missing_cloud_archived_item_fails_count(tmp_path):
    v, cloud, *_ = make(tmp_path)
    cloud.items["cw3"]["archived_at"] = None
    res = v.run()
    assert "count" in kinds(res)


def test_duplicate_comments_fail(tmp_path):
    v, cloud, *_ = make(tmp_path)
    cloud.comments["cw1"] = cloud.comments["cw1"] * 2
    assert "comments" in kinds(v.run())


def test_extra_links_pass(tmp_path):
    v, cloud, *_ = make(tmp_path)
    cloud.links["cw1"] = cloud.links["cw1"] + [{"url": "https://extra.example.test"}]
    assert v.run().ok


def test_stray_archived_cloud_item_fails(tmp_path):
    cloud = FakeCloud()
    cloud.stray_archived.append({"id": "sa", "sequence_id": 98, "archived_at": "2026-01-01"})
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert {"count", "unmapped_cloud_item"} <= set(kinds(res))
    assert any(m.ref == "sa" for m in res.mismatches)


def test_archived_route_404_is_skip_not_failure(tmp_path):
    cloud = FakeCloud()
    cloud.archived_404 = True
    v, *_ = make(tmp_path, cloud)
    res = v.run()
    assert res.ok
    assert any("archived totals came only from mapped items" in s.reason for s in res.skips)


def test_archived_items_that_404_on_the_item_route_are_read_from_the_archived_list(tmp_path):
    v, cloud, *_ = make(tmp_path)
    cloud.hide_archived = True
    res = v.run()
    assert "missing" not in kinds(res)
    assert res.mismatches == []
    assert res.counts["items.checked"] == 3
    assert res.idmap["AAA"]["AAA-3"] == "AAA-13"  # sequence id came from the archived list
    assert {r[0] for r in cloud.requests} == {"GET"}
    # archived-only children are not readable: reported as skips, not as mismatches
    assert any("archived item" in s.reason for s in res.skips)


def test_archived_item_missing_from_both_routes_is_still_missing(tmp_path):
    v, cloud, *_ = make(tmp_path)
    cloud.hide_archived = True
    cloud.missing.add("cw3")  # 404 on the item route and absent from the archived list
    res = v.run()
    assert "missing" in kinds(res)


def test_ce_parent_without_cloud_mapping_is_a_mismatch(tmp_path):
    v, cloud, snap, state = make(tmp_path)
    rows = snap.read("AAA", "work_items")
    child = next(r for r in rows if r.get("parent"))
    parent_ce = child["parent"]
    state.drop("workitem", parent_ce)
    res = v.run()
    assert any(m.kind == "parent" and "no Cloud match" in m.detail for m in res.mismatches)
