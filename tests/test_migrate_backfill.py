"""Backfill tests: fake Cloud transport plus a hand-built snapshot (no network)."""

from __future__ import annotations

import json
import re

import httpx2
import pytest

from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import backfill as bf
from plane_toolchain.migrate.csv_export import marker
from plane_toolchain.migrate.http import ApiError, WriteClient
from plane_toolchain.migrate.rewrite import RewriteContext
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot
from plane_toolchain.migrate.state import State

BASE = "https://cloud.example.test"
KEY = "secret-key-CLOUD"
PID = "ce-p1"
W1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1"
W2 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa2"
W3 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa3"
W4 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa4"


class FakeCloud:
    """Records every request; serves lists, retrieves, relations and creates."""

    def __init__(self):
        self.items = {
            "cw1": {
                "id": "cw1",
                "description_html": f"<p>x</p><p>{marker(W1)}</p>",
                "state": "st-todo",
            },
            "cw2": {"id": "cw2", "description_html": f"<p>{marker(W2)}</p>", "state": "st-done"},
            "cw3": {"id": "cw3", "description_html": f"<p>{marker(W3)}</p>", "state": "st-done"},
            "cwx": {"id": "cwx", "description_html": "<p>stray</p>", "state": "st-todo"},
        }
        self.states = [
            {"id": "st-todo", "group": "unstarted"},
            {"id": "st-done", "group": "completed"},
        ]
        self.requests: list[tuple[str, str, dict | None]] = []
        self.comments: dict[str, list] = {}
        self.links: dict[str, list] = {}
        self.relations: dict[str, dict] = {}
        self.pages: list[dict] = []
        self.archived_cycles: set[str] = set()
        self.archived_modules: set[str] = set()
        self.archived_pages: set[str] = set()
        self.archived_items: set[str] = set()  # Cloud hides these: 404 on every item route
        self.fail: dict[tuple[str, str], int] = {}  # (method, path regex) -> status
        self.n = 0

    def writes(self):
        return [(m, p, b) for m, p, b in self.requests if m != "GET"]

    def of(self, method, pattern):
        return [(p, b) for m, p, b in self.requests if m == method and re.search(pattern, p)]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert request.headers["X-API-Key"] == KEY
        path = request.url.path.removeprefix("/api/v1/workspaces/ws/")
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        for (method, pattern), status in self.fail.items():
            if method == request.method and re.search(pattern, path):
                if status == "waf":  # edge firewall: an HTML 403 page
                    return httpx2.Response(
                        403, text="<!DOCTYPE html>", headers={"content-type": "text/html"}
                    )
                return httpx2.Response(status, json={"error": "secret-body"})
        return self.route(request.method, path, body)

    def route(self, method, path, body):
        page = {"next_page_results": False}
        if method == "GET" and path == "projects/cloud-p/work-items/":
            rows = [i for k, i in self.items.items() if k not in self.archived_items]
            return httpx2.Response(200, json={"results": rows, **page})
        if method == "GET" and path == "projects/cloud-p/archived-work-items/":
            rows = [{**self.items[k], "archived_at": "2024-01-01"} for k in self.archived_items]
            return httpx2.Response(200, json={"results": rows, **page})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)(/.*)?", path)
        if m and m[1] in self.archived_items:
            return httpx2.Response(404, json={"error": "secret-body"})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/", path)
        if m and method == "GET":
            return httpx2.Response(200, json=self.items[m[1]])
        if m and method == "PATCH":
            self.items[m[1]].update(body)
            return httpx2.Response(200, json=self.items[m[1]])
        for kind, ids in (("cycles", self.archived_cycles), ("modules", self.archived_modules)):
            if method == "GET" and path == f"projects/cloud-p/archived-{kind}/":
                rows = [{"id": i} for i in sorted(ids)]
                return httpx2.Response(200, json={"results": rows, **page})
        m = re.fullmatch(r"projects/cloud-p/pages/([\w-]+)/", path)
        if m and method == "GET":
            row = next(p for p in self.pages if p["id"] == m[1])
            at = "2024-01-01" if m[1] in self.archived_pages else None
            return httpx2.Response(200, json={**row, "archived_at": at})
        if m and method == "PUT":
            next(p for p in self.pages if p["id"] == m[1]).update(body)
            return httpx2.Response(200, json={})
        if method == "GET" and path == "projects/cloud-p/states/":
            return httpx2.Response(200, json={"results": self.states, **page})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/archive/", path)
        if method == "POST" and m:
            self.archived_items.add(m[1])
            return httpx2.Response(204)
        if re.fullmatch(r"projects/cloud-p/(cycles|modules)/[\w-]+/archive/", path):
            return httpx2.Response(204)
        if re.fullmatch(r"projects/cloud-p/modules/[\w-]+/module-issues/", path):
            return httpx2.Response(201, json={})
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/comments/", path)
        if m:
            if method == "GET":
                return httpx2.Response(200, json={"results": self.comments.get(m[1], []), **page})
            self.n += 1
            row = {"id": f"cc{self.n}", **body}
            self.comments.setdefault(m[1], []).append(row)
            return httpx2.Response(201, json=row)
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/comments/(\w+)/", path)
        if m and method == "PATCH":
            row = next(c for c in self.comments[m[1]] if c["id"] == m[2])
            row.update(body)
            return httpx2.Response(200, json=row)
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/links/", path)
        if m:
            if method == "GET":
                return httpx2.Response(200, json={"results": self.links.get(m[1], []), **page})
            self.n += 1
            row = {"id": f"cl{self.n}", **body}
            self.links.setdefault(m[1], []).append(row)
            return httpx2.Response(201, json=row)
        m = re.fullmatch(r"projects/cloud-p/work-items/(\w+)/relations/", path)
        if m:
            if method == "GET":
                return httpx2.Response(200, json=self.relations.get(m[1], {}))
            grp = self.relations.setdefault(m[1], {})
            grp.setdefault(body["relation_type"], []).extend(body["issues"])
            return httpx2.Response(201, json=[])
        if path == "projects/cloud-p/pages/":
            if method == "GET":
                return httpx2.Response(200, json={"results": self.pages, **page})
            self.n += 1
            row = {"id": f"cpg{self.n}", **body}
            self.pages.append(row)
            return httpx2.Response(201, json=row)
        if method == "POST" and re.fullmatch(r"projects/cloud-p/pages/\w+/archive/", path):
            return httpx2.Response(204)
        raise AssertionError(f"unexpected {method} {path}")


def item(ce_id, **kw):
    return {"id": ce_id, "name": ce_id, "description_html": f"<p>{ce_id} body</p>", **kw}


def build(tmp_path):
    snap = Snapshot(tmp_path)
    snap.manifest["projects"] = {"AAA": {"id": PID, "name": "Alpha"}}
    snap.write(
        WORKSPACE,
        "members",
        [
            {"id": "u1", "email": "one@example.test", "display_name": "One <&>"},
            {"id": "u2", "email": "two@example.test", "display_name": "Two"},
        ],
        count=2,
    )
    snap.write(
        "AAA",
        "work_items",
        [
            item(W1, description_html='<p>hi <image-component src="a"></image-component></p>'),
            item(W2, parent=W1),
            item(W3, parent="not-in-snapshot", archived_at="2024-01-01T00:00:00Z"),
            item(W4),
        ],
        count=4,
    )
    snap.write("AAA", "archived_work_items", {"unavailable": "x"}, count=0, unavailable="x")
    snap.write(
        "AAA",
        "modules",
        [
            {"id": "m1", "name": "A", "issue_ids": [W1, W2]},
            {"id": "m2", "name": "B", "issue_ids": [W1, W2, W3]},
            {"id": "m3", "name": "Old", "issue_ids": [W3], "archived_at": "2024-02-02T00:00:00Z"},
        ],
        count=3,
    )
    snap.write(
        "AAA",
        "cycles",
        [
            {"id": "c1", "name": "S1", "issue_ids": [W1]},
            {"id": "c2", "name": "S0", "issue_ids": [], "archived_at": "2024-02-02T00:00:00Z"},
        ],
        count=2,
    )
    snap.write(
        "AAA",
        "comments",
        [
            {
                "issue_id": W1,
                "items": [
                    {
                        "id": "k2",
                        "comment_html": "<p>second</p>",
                        "actor": "u2",
                        "access": "EXTERNAL",
                        "created_at": "2024-03-02T00:00:00Z",
                    },
                    {
                        "id": "k1",
                        "comment_html": "<p>first</p>",
                        "actor": "u1",
                        "access": "INTERNAL",
                        "created_at": "2024-03-01T00:00:00Z",
                    },
                ],
            },
            {
                "issue_id": W2,
                "items": [
                    {
                        "id": "k3",
                        "comment_html": "<p>nobody</p>",
                        "actor": "gone",
                        "created_at": "2024-03-03T00:00:00Z",
                    }
                ],
            },
            {"issue_id": W4, "error": "404"},
        ],
        count=3,
    )
    snap.write(
        "AAA",
        "links",
        [
            {
                "issue_id": W1,
                "items": [
                    {"id": "l1", "url": "https://e.example.test", "title": "E"},
                    {"id": "l2", "url": "https://f.example.test", "title": None},
                ],
            }
        ],
        count=1,
    )
    ref = lambda i: {"issue_id": i, "project_id": PID}  # noqa: E731
    snap.write(
        "AAA",
        "relations",
        [
            {
                "issue_id": W1,
                "items": {
                    "blocking": [ref(W2)],
                    "relates_to": [ref(W3)],
                    "start_after": [ref(W4)],
                    "implements": [ref(W2)],
                },
            },
            {"issue_id": W2, "items": {"blocked_by": [ref(W1)], "relates_to": []}},
            {"issue_id": W3, "items": {"relates_to": [ref(W1)], "duplicate": [ref("ghost")]}},
            {"issue_id": W4, "items": {"start_before": [ref(W1)]}},
        ],
        count=4,
    )
    snap.write(
        "AAA",
        "pages",
        [
            {
                "id": "pg-child",
                "name": "Child",
                "description_html": "<p>c</p>",
                "access": 0,
                "parent": "pg-root",
                "is_locked": True,
            },
            {
                "id": "pg-root",
                "name": "Root",
                "description_html": "<p>r</p>",
                "access": 1,
                "archived_at": "2024-01-01T00:00:00Z",
            },
            {
                "id": "pg-orphan",
                "name": "Orphan",
                "description_html": "<p>o</p>",
                "access": 0,
                "parent": "pg-missing",
            },
            {"id": "pg-bad", "error": "403"},
        ],
        count=4,
    )
    state = State(tmp_path / "state.json")
    state.put("project", PID, "cloud-p")
    for i in ("u1", "u2"):
        state.put("member", i, "c" + i)
    for mid in ("m1", "m2", "m3"):
        state.put("module", mid, "cm-" + mid)
    for cid in ("c1", "c2"):
        state.put("cycle", cid, "cc-" + cid)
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
    return bf.Backfill(client, snap, state, ctx, log=lambda m: None), cloud, state, snap


def run(tmp_path, *phases, cloud=None):
    b, cloud, state, snap = make(tmp_path, cloud)
    res = b.run(list(phases) or None)
    return b, res, cloud, state


# --- match ---------------------------------------------------------------------


def test_match_saves_mapping_and_reports(tmp_path):
    b, res, cloud, state = run(tmp_path, "match")
    assert state.items("workitem") == {W1: "cw1", W2: "cw2", W3: "cw3"}
    assert res.reports["no_cloud_match"] == [f"AAA {W4}"]
    assert res.reports["no_marker"] == ["AAA cwx"]
    assert cloud.writes() == []


def test_marker_in_plain_and_wrapped_html(tmp_path):
    assert bf.find_marker({"description_html": f"<p>a</p><p>{marker(W1)}</p>"}) == W1
    assert bf.find_marker({"description_stripped": f"a\n{marker(W2)}"}) == W2
    assert bf.find_marker({"description_html": "<p>none</p>"}) is None
    assert bf.find_marker({}) is None


def test_duplicate_marker_stops_before_saving(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.items["cwdup"] = {"id": "cwdup", "description_html": f"<p>{marker(W1)}</p>"}
    with pytest.raises(bf.BackfillError, match="duplicate"):
        b.run(["match"])
    assert state.items("workitem") == {}


def test_match_is_stable_after_marker_removed(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "descriptions")
    res2 = b.run(["match"])
    assert state.items("workitem") == {W1: "cw1", W2: "cw2", W3: "cw3"}
    assert res2.reports["no_marker"] == ["AAA cwx"]  # cw1..3 known by mapping, not reported


def test_conflicting_existing_mapping_refused(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    state.put("workitem", W1, "other")
    with pytest.raises(bf.BackfillError, match="conflict"):
        b.run(["match"])


def test_unknown_marker_reported(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.items["cwu"] = {
        "id": "cwu",
        "description_html": marker(
            "f" * 8 + "-" + "0" * 4 + "-" + "0" * 4 + "-" + "0" * 4 + "-" + "0" * 12
        ),
    }
    res = b.run(["match"])
    assert res.reports["unknown_marker"] == ["AAA cwu"]


# --- descriptions --------------------------------------------------------------


def test_mapping_saved_before_patch(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    seen = []
    orig = cloud.route

    def spy(method, path, body):
        if method == "PATCH":
            seen.append(dict(state.items("workitem")))
        return orig(method, path, body)

    cloud.route = spy
    b.run(["match", "descriptions"])
    assert seen and all(s.get(W1) == "cw1" for s in seen)
    # also persisted to disk
    assert State(tmp_path / "state.json").get("workitem", W1) == "cw1"


def test_descriptions_patch_rewritten_and_image_counted(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "descriptions")
    patches = dict(cloud.of("PATCH", r"work-items/"))
    assert "[image not migrated]" in patches["projects/cloud-p/work-items/cw1/"]["description_html"]
    assert marker(W1) not in cloud.items["cw1"]["description_html"]
    assert res.counts["descriptions.images"] == 1
    assert res.counts["descriptions.patched"] == 3


def test_descriptions_resume_skips_done(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "descriptions")
    before = len(cloud.of("PATCH", "work-items/"))
    b.run(["descriptions"])
    assert len(cloud.of("PATCH", "work-items/")) == before


def test_descriptions_requires_match(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    res = b.run(["descriptions"])
    assert cloud.writes() == []
    assert res.counts.get("descriptions.patched", 0) == 0


def test_item_error_continues_and_is_recorded_without_body(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.fail[("PATCH", "work-items/cw2/")] = 400
    res = b.run(["match", "descriptions"])
    assert res.counts["descriptions.patched"] == 2
    assert any("400" in e and W2 in e for e in res.errors)
    assert "secret-body" not in " ".join(res.errors)
    assert state.get("description", W2) is None
    # rerun retries only the failed one
    cloud.fail.clear()
    b.run(["descriptions"])
    assert state.get("description", W2) == "cw2"


def test_auth_failure_is_fatal(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.fail[("PATCH", "work-items/")] = 401
    with pytest.raises(ApiError):
        b.run(["match", "descriptions"])


def test_firewall_block_is_recorded_and_run_continues(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.fail[("PATCH", "work-items/cw2/")] = "waf"
    res = b.run(["match", "descriptions"])
    assert any("firewall" in e and W2 in e for e in res.errors)
    assert state.get("description", W2) is None
    assert state.get("description", W1)


# --- parents / archive ---------------------------------------------------------


def test_parents(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "parents")
    assert cloud.of("PATCH", "work-items/") == [
        ("projects/cloud-p/work-items/cw2/", {"parent": "cw1"})
    ]
    assert res.reports["parent_unmapped"] == [f"AAA {W3} -> not-in-snapshot"]
    b.run(["parents"])
    assert len(cloud.of("PATCH", "work-items/")) == 1


def test_archive_items_cycles_and_modules(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "archive")
    assert cloud.of("POST", "work-items/cw3/archive/")
    assert cloud.of("POST", "cycles/cc-c2/archive/")
    assert not cloud.of("POST", "cycles/cc-c1/archive/")
    # module m3 has a membership (W3) not yet added: archive deferred to the modules phase
    assert not cloud.of("POST", "modules/cm-m3/archive/")
    assert res.reports["module_archive_deferred"] == ["AAA Old"]


def test_archive_state_group_gate(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.items["cw3"]["state"] = "st-todo"
    res = b.run(["match", "archive"])
    assert not cloud.of("POST", "work-items/cw3/archive/")
    assert res.reports["archive_not_done"] == [f"AAA {W3} state group unstarted"]
    assert state.get("archive", W3) is None


def test_archive_resume_and_unmatched_item_skipped(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "archive")
    n = len(cloud.writes())
    b.run(["archive"])
    assert len(cloud.writes()) == n


def test_already_archived_item_cycle_module_adopted_without_post(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.items["cw3"]["archived_at"] = "2024-01-01"
    cloud.archived_cycles.add("cc-c2")
    cloud.archived_modules.add("cm-m3")
    state.put("module_member", f"m1/{W3}", "x")  # nothing pending for m3
    snap.write(
        "AAA",
        "modules",
        [{"id": "m3", "name": "Old", "issue_ids": [], "archived_at": "2024-02-02T00:00:00Z"}],
        count=1,
    )
    res = b.run(["match", "archive"])
    assert not [w for w in cloud.writes() if w[1].endswith("/archive/")]
    assert res.errors == []
    assert state.get("archive", W3) == "cw3"
    assert state.get("cycle_archive", "c2") == "cc-c2"
    assert state.get("module_archive", "m3") == "cm-m3"


def test_archive_400_on_archived_object_is_adopted(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.fail[("POST", "cycles/cc-c2/archive/")] = 400
    cloud.archived_cycles.clear()
    orig = cloud.route
    calls = {"n": 0}

    def route(method, path, body):
        if method == "GET" and path.endswith("archived-cycles/"):
            calls["n"] += 1
            ids = [{"id": "cc-c2"}] if calls["n"] > 1 else []
            return httpx2.Response(200, json={"results": ids, "next_page_results": False})
        return orig(method, path, body)

    cloud.route = route
    res = b.run(["match", "archive"])
    assert state.get("cycle_archive", "c2") == "cc-c2"
    assert not [e for e in res.errors if "cycle" in e]


def test_archive_400_when_not_archived_is_error(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.fail[("POST", "cycles/cc-c2/archive/")] = 400
    res = b.run(["match", "archive"])
    assert any("400" in e and "cycle" in e for e in res.errors)
    assert state.get("cycle_archive", "c2") is None


def test_already_archived_page_adopted_without_post(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.pages.append(
        {"id": "pre", "external_id": "pg-root", "external_source": "plane-ce-migration"}
    )
    cloud.archived_pages.add("pre")
    res = b.run(["match", "pages"])
    assert not cloud.of("POST", "pages/pre/archive/")
    assert state.get("page_archive", "pg-root") == "pre"
    assert res.errors == []


def test_page_list_failure_creates_no_pages(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.fail[("GET", r"pages/$")] = 400
    res = b.run(["match", "pages"])
    assert cloud.of("POST", r"pages/$") == []
    assert state.items("page") == {}
    assert any("pages" in e for e in res.errors)
    assert len(res.reports["page_create_skipped"]) == 3
    cloud.fail.clear()
    b.run(["pages"])
    assert len(cloud.of("POST", r"pages/$")) == 3


def test_page_links_refreshed_both_ways_and_once(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    ce = "https://ce.example.test/cews/projects/" + PID + "/pages/"
    snap.write(
        "AAA",
        "pages",
        [
            {"id": "pa", "name": "A", "description_html": f'<p><a href="{ce}pb">to b</a></p>'},
            {
                "id": "pb",
                "name": "B",
                "description_html": f'<p><a href="{ce}pa">to a</a></p>',
                "parent": "pa",
            },
        ],
        count=2,
    )
    res = b.run(["match", "pages"])
    ids = state.items("page")
    by_id = {p["id"]: p for p in cloud.pages}
    assert f"/pages/{ids['pb']}" in by_id[ids["pa"]]["description_html"]
    assert f"/pages/{ids['pa']}" in by_id[ids["pb"]]["description_html"]
    assert all("ce.example.test" not in p["description_html"] for p in cloud.pages)
    assert len(cloud.of("PUT", "pages/")) == 1  # only A changed; B was complete at create
    assert "page_link_unresolved" not in res.reports
    n = len(cloud.writes())
    b.run(["pages"])
    assert len(cloud.writes()) == n


def test_page_link_unresolved_reported(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    ce = "https://ce.example.test/cews/projects/" + PID + "/pages/"
    snap.write(
        "AAA",
        "pages",
        [{"id": "pa", "name": "A", "description_html": f'<p><a href="{ce}nope">x</a></p>'}],
        count=1,
    )
    res = b.run(["match", "pages"])
    assert res.reports["page_link_unresolved"] == ["AAA pa page:nope"]
    assert not cloud.of("PUT", "pages/")


# --- modules -------------------------------------------------------------------


def test_modules_add_beyond_first_then_archive(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "archive", "modules")
    posts = dict(cloud.of("POST", "module-issues/"))
    # CSV placed W1,W2 in m1 and W3 in m2 (first row containing it); the rest is added here
    assert posts["projects/cloud-p/modules/cm-m2/module-issues/"] == {"issues": ["cw1", "cw2"]}
    assert posts["projects/cloud-p/modules/cm-m3/module-issues/"] == {"issues": ["cw3"]}
    assert "projects/cloud-p/modules/cm-m1/module-issues/" not in posts
    assert cloud.of("POST", "modules/cm-m3/archive/")
    n = len(cloud.writes())
    b.run(["modules"])
    assert len(cloud.writes()) == n


def test_modules_phase_without_pending_skips_post(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "modules")
    assert "projects/cloud-p/modules/cm-m1/module-issues/" not in dict(
        cloud.of("POST", "module-issues/")
    )


# --- comments / links ----------------------------------------------------------


def test_comments_in_order_with_attribution_and_access(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "comments")
    c1 = cloud.comments["cw1"]
    assert [c["external_id"] for c in c1] == ["k1", "k2"]
    assert c1[0]["comment_html"] == (
        "<p><em>Originally by One &lt;&amp;&gt; on 2024-03-01T00:00:00Z (CE)</em></p><p>first</p>"
    )
    assert c1[0]["access"] == "INTERNAL" and c1[1]["access"] == "EXTERNAL"
    assert c1[0]["external_source"] == "plane-ce-migration"
    assert "Originally by unknown user on" in cloud.comments["cw2"][0]["comment_html"]
    assert cloud.comments["cw2"][0]["access"] == "INTERNAL"
    assert state.items("comment") == {"k1": "cc1", "k2": "cc2", "k3": "cc3"}
    assert res.reports["comment_entry_error"] == [f"AAA {W4} 404"]


def test_comments_resume_and_adopt_existing_external_id(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.comments["cw1"] = [
        {"id": "pre", "external_id": "k1", "external_source": "plane-ce-migration"}
    ]
    b.run(["match", "comments"])
    assert [c.get("external_id") for c in cloud.comments["cw1"]] == ["k1", "k2"]
    assert state.get("comment", "k1") == "pre"
    n = len(cloud.writes())
    b.run(["comments"])
    assert len(cloud.writes()) == n


def test_links_created_and_deduped(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.links["cw1"] = [{"id": "have", "url": "https://e.example.test", "title": "E"}]
    b.run(["match", "links"])
    posts = cloud.of("POST", "links/")
    assert posts == [("projects/cloud-p/work-items/cw1/links/", {"url": "https://f.example.test"})]
    assert state.get("link", "l1") == "have"
    n = len(cloud.writes())
    b.run(["links"])
    assert len(cloud.writes()) == n


# --- relations -----------------------------------------------------------------


def test_relations_canonical_deduped_and_mapped(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "relations")
    posts = {p: b for p, b in cloud.of("POST", "relations/")}
    # blocking(W1,W2) == blocked_by(W2,W1) seen from both sides: one POST
    assert posts["projects/cloud-p/work-items/cw2/relations/"] == {
        "relation_type": "blocked_by",
        "issues": ["cw1"],
    }
    rels = [(p, b["relation_type"], tuple(b["issues"])) for p, b in cloud.of("POST", "relations/")]
    assert ("projects/cloud-p/work-items/cw2/relations/", "blocked_by", ("cw1",)) in rels
    assert len([r for r in rels if r[1] == "relates_to"]) == 1
    assert len(rels) == len(set(rels))
    assert res.reports["relation_unmappable_kind"] == [f"AAA {W1} implements {W2}"]
    assert any("ghost" in x for x in res.reports["relation_unmapped_item"])
    # W4 is unmatched on Cloud: relations touching it are reported, not created
    assert any(W4 in x for x in res.reports["relation_unmapped_item"])


def test_relations_skip_existing_and_resume(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.relations["cw2"] = {"blocked_by": [{"issue_id": "cw1", "project_id": "cloud-p"}]}
    cloud.relations["cw1"] = {"relates_to": ["cw3"]}
    b.run(["match", "relations"])
    rels = [(p, b["relation_type"]) for p, b in cloud.of("POST", "relations/")]
    assert rels == []
    assert state.get("relation", f"blocked_by:{W2}:{W1}")


def test_relations_create_then_resume_no_repeat(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "relations")
    n = len(cloud.of("POST", "relations/"))
    assert n >= 2
    b.run(["relations"])
    assert len(cloud.of("POST", "relations/")) == n


@pytest.mark.parametrize(
    ("ce_kind", "canonical", "swap"),
    [
        ("blocking", "blocked_by", True),
        ("blocked_by", "blocked_by", False),
        ("start_after", "start_before", True),
        ("start_before", "start_before", False),
        ("finish_after", "finish_before", True),
        ("finish_before", "finish_before", False),
        ("duplicate", "duplicate", False),
        ("relates_to", "relates_to", False),
    ],
)
def test_canonical_relation_table(ce_kind, canonical, swap):
    assert bf.canonical_relation(ce_kind, "A", "B") == (
        (canonical, "B", "A") if swap else (canonical, "A", "B")
    )
    assert bf.canonical_relation(ce_kind, "A", "B")[0] == canonical


def test_symmetric_relations_sorted(tmp_path):
    assert bf.canonical_relation("relates_to", "B", "A") == bf.canonical_relation(
        "relates_to", "A", "B"
    )


# --- pages ---------------------------------------------------------------------


def test_pages_parents_first_lock_archive(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "pages")
    creates = [body for _, body in cloud.of("POST", r"pages/$")]
    assert [c["name"] for c in creates] == ["Root", "Child", "Orphan"]
    root, child, orphan = creates
    assert "parent_id" not in root and child["parent_id"] == state.get("page", "pg-root")
    assert child["is_locked"] is True and child["access"] == 0 and root["access"] == 1
    assert child["external_id"] == "pg-child" and child["external_source"] == "plane-ce-migration"
    assert "parent_id" not in orphan
    assert cloud.of("POST", "pages/%s/archive/" % state.get("page", "pg-root"))
    assert not cloud.of("POST", "pages/%s/archive/" % state.get("page", "pg-child"))
    assert res.reports["page_parent_missing"] == ["AAA Orphan -> pg-missing"]
    assert res.reports["page_unreadable"] == ["AAA pg-bad 403"]
    assert set(state.items("page")) == {"pg-root", "pg-child", "pg-orphan"}


def test_pages_resume_and_adopt(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    cloud.pages.append(
        {"id": "pre", "external_id": "pg-root", "external_source": "plane-ce-migration"}
    )
    b.run(["match", "pages"])
    assert state.get("page", "pg-root") == "pre"
    assert len(cloud.of("POST", r"pages/$")) == 2
    n = len(cloud.writes())
    b.run(["pages"])
    assert len(cloud.writes()) == n


def test_pages_cycle_does_not_loop(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    snap.write(
        "AAA",
        "pages",
        [
            {"id": "a", "name": "A", "description_html": "", "parent": "b"},
            {"id": "b", "name": "B", "description_html": "", "parent": "a"},
        ],
        count=2,
    )
    res = b.run(["match", "pages"])
    assert set(state.items("page")) == {"a", "b"}
    assert res.reports["page_parent_cycle"]


def test_page_links_in_work_items_refreshed_after_pages(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    link = f'<a href="https://ce.example.test/cews/projects/{PID}/pages/pg-root">r</a>'
    snap.write(
        "AAA", "work_items", [item(W1, description_html=f"<p>{link}</p>"), item(W2)], count=2
    )
    b.run()
    body = cloud.items["cw1"]["description_html"]
    assert "cloudws/projects/cloud-p/pages/" in body and "ce.example.test" not in body


# --- rewrites retried once their targets are mapped (I3/M4) -----------------------


OTHER = "https://ce.example.test/cews/projects/other-p/issues/other-w"


def _map_other(state):
    state.put("project", "other-p", "cloud-q")
    state.put("workitem", "other-w", "cwo")


def _count_writes(cloud):
    return len(cloud.writes())


def test_description_with_unmapped_link_is_retried_after_mapping(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    snap.write(
        "AAA",
        "work_items",
        [item(W1, description_html=f'<p><a href="{OTHER}">o</a></p>'), item(W2), item(W3)],
        count=3,
    )
    res = b.run(["match", "descriptions"])
    assert res.reports["unmapped_link"] == [f"AAA {W1} issue:other-w"]
    assert OTHER in cloud.items["cw1"]["description_html"]
    n = _count_writes(cloud)
    b.run(["descriptions"])  # still unmapped: same body, no write
    assert _count_writes(cloud) == n
    _map_other(state)
    b.run(["descriptions"])
    assert "projects/cloud-q/issues/cwo" in cloud.items["cw1"]["description_html"]
    assert OTHER not in cloud.items["cw1"]["description_html"]
    n = _count_writes(cloud)
    b.run(["descriptions"])
    assert _count_writes(cloud) == n


def test_comment_with_unmapped_link_is_retried_after_mapping(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    snap.write(
        "AAA",
        "comments",
        [
            {
                "issue_id": W1,
                "items": [
                    {
                        "id": "k1",
                        "comment_html": f'<p><a href="{OTHER}">o</a></p>',
                        "actor": "u1",
                        "created_at": "2024-03-01T00:00:00Z",
                    }
                ],
            }
        ],
        count=1,
    )
    b.run(["match", "comments"])
    assert len(cloud.of("POST", "comments/")) == 1
    assert OTHER in cloud.comments["cw1"][0]["comment_html"]
    n = _count_writes(cloud)
    b.run(["comments"])
    assert _count_writes(cloud) == n
    _map_other(state)
    b.run(["comments"])
    assert len(cloud.of("POST", "comments/")) == 1  # patched, not re-created
    row = cloud.comments["cw1"][0]
    assert "projects/cloud-q/issues/cwo" in row["comment_html"]
    assert row["comment_html"].startswith("<p><em>Originally by One")
    n = _count_writes(cloud)
    b.run(["comments"])
    assert _count_writes(cloud) == n


def test_page_with_unmapped_link_is_retried_after_mapping(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    snap.write(
        "AAA",
        "pages",
        [{"id": "pa", "name": "A", "description_html": f'<p><a href="{OTHER}">o</a></p>'}],
        count=1,
    )
    b.run(["match", "pages"])
    assert OTHER in cloud.pages[0]["description_html"]
    n = _count_writes(cloud)
    b.run(["pages"])
    assert _count_writes(cloud) == n
    _map_other(state)
    b.run(["pages"])
    assert "projects/cloud-q/issues/cwo" in cloud.pages[0]["description_html"]
    assert len(cloud.of("POST", r"pages/$")) == 1
    n = _count_writes(cloud)
    b.run(["pages"])
    assert _count_writes(cloud) == n


# --- run / cli -----------------------------------------------------------------


def test_default_runs_all_phases_in_order(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    b.run()
    assert [p for p in bf.PHASES] == [
        "match",
        "descriptions",
        "parents",
        "modules",
        "comments",
        "links",
        "relations",
        "pages",
        "archive",
    ]
    assert state.counts()["workitem"] == 3


def test_unknown_phase_and_unmapped_project(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    with pytest.raises(bf.BackfillError, match="phase"):
        b.run(["nope"])
    with pytest.raises(bf.BackfillError, match="not in the snapshot"):
        b.run(["match"], only_project="ZZZ")
    snap.manifest["projects"]["BBB"] = {"id": "ce-p2", "name": "B"}
    with pytest.raises(bf.BackfillError, match="setup"):
        b.run(["match"])


def test_non_match_phase_needs_no_cloud_listing(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    b.run(["match"])
    cloud.requests.clear()
    b.run(["links"])
    assert not [r for r in cloud.requests if r[1] == "projects/cloud-p/work-items/"]


def test_cli_backfill(tmp_path, monkeypatch, capsys):
    snap, state = build(tmp_path)
    cloud = FakeCloud()
    real = WriteClient

    def factory(base, ws, keys, rpm, **kw):
        return real(
            base, ws, keys, rpm, transport=httpx2.MockTransport(cloud), sleep=lambda s: None
        )

    monkeypatch.setattr(cli, "WriteClient", factory)
    monkeypatch.setenv("PLANE_CE_URL", "https://ce.example.test")
    monkeypatch.setenv("PLANE_CE_WORKSPACE", "cews")
    monkeypatch.setenv("PLANE_CLOUD_URL", BASE)
    monkeypatch.setenv("PLANE_CLOUD_WORKSPACE", "ws")
    monkeypatch.setenv("PLANE_CLOUD_API_KEY", KEY)
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path))
    monkeypatch.delenv("PLANE_API_KEY", raising=False)
    assert cli.main(["backfill", "--project", "AAA", "--phase", "match"]) == 0
    out = capsys.readouterr().out
    assert "no_cloud_match" in out and W4 in out
    assert KEY not in out and "example.test" not in out.replace("ce.example", "")
    assert cli.main(["backfill", "--phase", "nope"]) == 1
    assert cloud.writes() == []


def test_cli_exit_1_on_item_errors(tmp_path, monkeypatch, capsys):
    snap, state = build(tmp_path)
    cloud = FakeCloud()
    cloud.fail[("PATCH", "work-items/cw2/")] = 400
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
    assert cli.main(["backfill", "--phase", "match"]) == 0
    assert cli.main(["backfill", "--phase", "descriptions"]) == 1
    assert "secret-body" not in capsys.readouterr().out


def test_mise_task_has_no_virtualenv_leak():
    import pathlib

    text = pathlib.Path(__file__).resolve().parents[1].joinpath("mise.toml").read_text()
    block = text.split('[tasks."migrate:backfill"]')[1].split("[tasks.")[0]
    assert "VIRTUAL_ENV = false" in block and "migrate backfill" in block


# --- archive runs last and adopts items that 404 (I1) ------------------------------


def test_archive_is_the_last_phase_and_runs_after_all_other_writes(tmp_path):
    assert bf.PHASES[-1] == "archive"
    b, cloud, state, snap = make(tmp_path)
    b.run()
    idx = [
        i
        for i, (m, p, _b) in enumerate(cloud.requests)
        if m == "POST" and p.endswith("/archive/") and "work-items" in p
    ]
    assert idx
    first_archive = idx[0]
    for i, (m, p, _b) in enumerate(cloud.requests):
        if m != "GET" and "work-items" in p and "/archive/" not in p:
            assert i < first_archive, (m, p)
    # nothing but the archive POST (and its list/reads) touches an item after it archived
    cw3 = [r for r in cloud.requests[first_archive:] if r[0] != "GET" and "/cw3/" in r[1]]
    assert [r[1] for r in cw3] == ["projects/cloud-p/work-items/cw3/archive/"]


def test_archive_crash_after_post_adopts_via_archived_list(tmp_path):
    b, cloud, state, snap = make(tmp_path)
    b.run(["match"])
    cloud.archived_items.add("cw3")  # the POST landed, then the tool died before saving State
    res = b.run(["archive"])
    assert not [w for w in cloud.writes() if w[1].endswith("work-items/cw3/archive/")]
    assert state.get("archive", W3) == "cw3"
    assert res.errors == []
    assert cloud.of("GET", "archived-work-items/")
    # the archived list is read once per project, not once per item
    assert len(cloud.of("GET", "archived-work-items/")) == 1


def test_archive_post_then_404_reread_counts_as_archived(tmp_path):
    b, res, cloud, state = run(tmp_path, "match", "archive")
    assert "cw3" in cloud.archived_items
    assert state.get("archive", W3) == "cw3"
    assert res.errors == []
