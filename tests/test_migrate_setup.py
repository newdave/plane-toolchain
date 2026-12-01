"""Tests for Cloud setup (fake Cloud transport and a hand-built snapshot; no network)."""

from __future__ import annotations

import json
import re

import httpx2
import pytest

from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import setup as su
from plane_toolchain.migrate.http import WriteClient
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot
from plane_toolchain.migrate.state import State

BASE = "https://cloud.example.test"
KEY = "secret-key-CLOUD"
P1, P2 = "ce-p1", "ce-p2"


class FakeCloud:
    def __init__(self):
        self.projects = []
        self.sub: dict[tuple[str, str], list] = {}
        self.members = [
            {"id": "cu1", "email": "ANN@Example.test"},
            {"id": "cu2", "email": "bob@example.test"},
        ]
        self.writes: list[tuple[str, dict]] = []
        self.n = 0
        self.default_states = [
            {"id": "ds1", "name": "Todo", "group": "unstarted"},
            {"id": "ds2", "name": "Done", "group": "completed"},
            {"id": "ds3", "name": "Icebox", "group": "backlog"},
        ]
        self.fail_on: str | None = None

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert request.headers["X-API-Key"] == KEY
        path = request.url.path.removeprefix("/api/v1/workspaces/ws/")
        if request.method == "GET":
            return self.get(path)
        assert request.method == "POST", request.method
        body = json.loads(request.content)
        self.writes.append((path, body))
        if self.fail_on and path.endswith(self.fail_on):
            return httpx2.Response(400, json={"error": "bad"})
        self.n += 1
        new = {"id": f"c{self.n}", **body}
        if path == "projects/":
            self.projects.append(new)
            for s in self.default_states:
                row = {**s, "id": f"{new['id']}-{s['id']}"}
                self.sub.setdefault((new["id"], "states"), []).append(row)
            return httpx2.Response(201, json=new)
        m = re.fullmatch(r"projects/([^/]+)/(\w+)/", path)
        assert m, path
        self.sub.setdefault((m[1], m[2]), []).append(new)
        return httpx2.Response(201, json=new if self.fail_on != "noid" else {})

    def get(self, path):
        page = {"next_page_results": False}
        if path == "members/":
            return httpx2.Response(200, json=self.members)
        if path == "projects/":
            return httpx2.Response(200, json={"results": self.projects, **page})
        m = re.fullmatch(r"projects/([^/]+)/(\w+)/", path)
        assert m, path
        return httpx2.Response(200, json={"results": self.sub.get((m[1], m[2]), []), **page})


def build_snapshot(tmp_path, only_one=False):
    snap = Snapshot(tmp_path)
    projects = {"AAA": {"id": P1, "name": "Alpha"}}
    if not only_one:
        projects["BBB"] = {"id": P2, "name": "Beta"}
    snap.manifest["projects"] = projects
    snap.write(
        WORKSPACE,
        "members",
        [
            {"id": "u1", "display_name": "Ann", "email": "ann@example.test"},
            {"id": "u2", "display_name": "Bob", "email": "BOB@example.test"},
            {"id": "u3", "display_name": "Zed", "email": "zed@example.test"},
        ],
        count=3,
    )
    data = {
        "AAA": {
            "project": [
                {
                    "id": P1,
                    "identifier": "AAA",
                    "name": "Alpha",
                    "description": "d",
                    "timezone": "UTC",
                    "project_lead": "u1",
                }
            ],
            "states": [
                {"id": "s1", "name": "todo", "group": "unstarted", "color": "#111"},
                {"id": "s2", "name": "Review", "group": "started", "color": "#222", "sequence": 5},
                {"id": "s3", "name": "Done", "group": "completed", "color": "#333"},
            ],
            "labels": [
                {"id": "l2", "name": "child", "parent": "l1", "color": "#2"},
                {"id": "l1", "name": "root", "parent": None, "color": "#1"},
                {"id": "l3", "name": "ROOT2", "parent": None},
            ],
            "cycles": [
                {
                    "id": "cy1",
                    "name": "Sprint 1",
                    "description": "x",
                    "start_date": "2026-01-01",
                    "end_date": "2026-01-14",
                    "owned_by": "u2",
                    "issue_ids": ["w1"],
                }
            ],
            "modules": [
                {
                    "id": "m1",
                    "name": "Mod",
                    "target_date": "2026-03-01",
                    "status": "in-progress",
                    "lead": "u3",
                    "issue_ids": [],
                }
            ],
        },
        "BBB": {
            "project": [{"id": P2, "identifier": "BBB", "name": "Beta"}],
            "states": [],
            "labels": [],
            "cycles": [],
            "modules": [],
        },
    }
    for ident, kinds in data.items():
        if ident in projects:
            for kind, rows in kinds.items():
                snap.write(ident, kind, rows, count=len(rows))
    return snap


def make(tmp_path, cloud=None, only_one=False):
    cloud = cloud or FakeCloud()
    client = WriteClient(
        BASE, "ws", [KEY], 6000, transport=httpx2.MockTransport(cloud), sleep=lambda s: None
    )
    snap = build_snapshot(tmp_path, only_one)
    state = State(tmp_path / "state.json")
    return su.Setup(client, snap, state, log=lambda m: None), cloud, state


def test_member_match_case_insensitive_and_unmatched(tmp_path):
    s, cloud, state = make(tmp_path)
    s.map_members()
    assert state.items("member") == {"u1": "cu1", "u2": "cu2"}
    assert s.result.unmatched_members == ["Zed"]
    assert cloud.writes == []  # never invites


def test_full_setup_creates_everything(tmp_path):
    s, cloud, state = make(tmp_path)
    res = s.run()
    assert set(state.items("project")) == {P1, P2}
    pid = state.get("project", P1)
    proj = next(p for p in cloud.projects if p["id"] == pid)
    assert proj["identifier"] == "AAA" and proj["project_lead"] == "cu1"
    assert proj["cycle_view"] and proj["module_view"] and proj["page_view"]
    assert proj["timezone"] == "UTC" and proj["description"] == "d"
    # states: todo matched default case-insensitively, Done matched, Review created
    assert state.get("state", "s1") == f"{pid}-ds1"
    assert state.get("state", "s3") == f"{pid}-ds2"
    review = next(x for x in cloud.sub[(pid, "states")] if x["name"] == "Review")
    assert review["group"] == "started" and review["color"] == "#222" and review["sequence"] == 5
    assert res.cloud_only_states == [
        "AAA: Icebox (backlog)",
        "BBB: Todo (unstarted)",
        "BBB: Done (completed)",
        "BBB: Icebox (backlog)",
    ]
    # cycle and module
    cyc = cloud.sub[(pid, "cycles")][0]
    assert cyc["owned_by"] == "cu2" and cyc["end_date"] == "2026-01-14"
    mod = cloud.sub[(pid, "modules")][0]
    assert "lead" not in mod  # u3 unmatched
    assert mod["status"] == "in-progress" and mod["target_date"] == "2026-03-01"
    assert "members" not in mod and "project_id" not in cyc
    assert res.unmatched_members == ["Zed"]
    assert res.created["project"] == 2


def test_module_lead_mapped(tmp_path):
    s, cloud, state = make(tmp_path)
    state.put("member", "u3", "cu9")
    s.run()
    pid = state.get("project", P1)
    assert cloud.sub[(pid, "modules")][0]["lead"] == "cu9"


def test_label_parents_created_first(tmp_path):
    s, cloud, state = make(tmp_path)
    s.run()
    pid = state.get("project", P1)
    labels = cloud.sub[(pid, "labels")]
    assert [x["name"] for x in labels] == ["root", "ROOT2", "child"]
    assert labels[2]["parent"] == state.get("label", "l1")


def test_label_matched_by_name(tmp_path):
    s2, cloud2, state2 = make(tmp_path)
    orig = cloud2.__call__

    def hook(req):
        r = orig(req)
        if req.method == "POST" and req.url.path.endswith("/projects/"):
            cloud2.sub[(json.loads(r.content)["id"], "labels")] = [{"id": "pre", "name": "ROOT"}]
        return r

    s2.client = WriteClient(
        BASE, "ws", [KEY], 6000, transport=httpx2.MockTransport(hook), sleep=lambda x: None
    )
    s2.run(only_project="AAA")
    assert state2.get("label", "l1") == "pre"
    pid = state2.get("project", P1)
    assert [x["name"] for x in cloud2.sub[(pid, "labels")]] == ["ROOT", "ROOT2", "child"]
    assert cloud2.sub[(pid, "labels")][2]["parent"] == "pre"


def test_label_parent_cycle_broken(tmp_path):
    s, cloud, state = make(tmp_path, only_one=True)
    s.snap.write(
        "AAA",
        "labels",
        [{"id": "a", "name": "A", "parent": "b"}, {"id": "b", "name": "B", "parent": "a"}],
        count=2,
    )
    s.run()
    assert any("parent cycle" in w for w in s.result.warnings)
    assert state.get("label", "a") and state.get("label", "b")


def test_label_missing_parent_warns(tmp_path):
    s, cloud, state = make(tmp_path, only_one=True)
    s.snap.write("AAA", "labels", [{"id": "a", "name": "A", "parent": "gone"}], count=1)
    s.run()
    assert any("not in snapshot" in w for w in s.result.warnings)


def test_rerun_makes_no_writes(tmp_path):
    s, cloud, state = make(tmp_path)
    s.run()
    n = len(cloud.writes)
    assert n > 0
    s2 = su.Setup(s.client, s.snap, State(tmp_path / "state.json"), log=lambda m: None)
    s2.run()
    assert len(cloud.writes) == n
    assert s2.result.created == {}


def test_identifier_clash_refused(tmp_path):
    cloud = FakeCloud()
    cloud.projects.append({"id": "x", "identifier": "aaa", "name": "Other"})
    s, cloud, state = make(tmp_path, cloud)
    with pytest.raises(su.SetupError, match="already exists on Cloud"):
        s.run()
    assert cloud.writes == []


def test_crash_resume_adopts_own_project(tmp_path):
    cloud = FakeCloud()
    cloud.projects.append(
        {
            "id": "x",
            "identifier": "AAA",
            "external_source": su.EXTERNAL_SOURCE,
            "external_id": P1,
        }
    )
    s, cloud, state = make(tmp_path, cloud, only_one=True)
    s.run()
    assert state.get("project", P1) == "x"
    assert not any(p == "projects/" for p, _ in cloud.writes)


def test_interrupted_run_resumes_without_duplicates(tmp_path):
    cloud = FakeCloud()
    cloud.fail_on = "labels/"
    s, cloud, state = make(tmp_path, cloud, only_one=True)
    with pytest.raises(Exception):  # noqa: B017,PT011 - ApiError from the failing label POST
        s.run()
    assert state.get("project", P1) and state.get("state", "s2")
    cloud.fail_on = None
    s2 = su.Setup(s.client, s.snap, State(tmp_path / "state.json"), log=lambda m: None)
    s2.run()
    pid = state.get("project", P1)
    names = [x["name"] for x in cloud.sub[(pid, "states")]]
    assert names.count("Review") == 1
    assert len(cloud.projects) == 1


def test_cycle_and_module_adopted_by_external_id(tmp_path):
    cloud = FakeCloud()
    s, cloud, state = make(tmp_path, cloud, only_one=True)

    s.run()
    pid = state.get("project", P1)
    # forget cycle mapping: rerun adopts the Cloud cycle through external_id, no new write
    st = State(tmp_path / "state.json")
    st._ids["cycle"] = {}
    st.save()
    writes = len(cloud.writes)
    su.Setup(s.client, s.snap, State(tmp_path / "state.json"), log=lambda m: None).run()
    assert len(cloud.writes) == writes
    assert State(tmp_path / "state.json").get("cycle", "cy1") == cloud.sub[(pid, "cycles")][0]["id"]


def test_missing_snapshot_kind(tmp_path):
    s, cloud, state = make(tmp_path)
    s.snap.manifest["kinds"].pop("AAA/states")
    with pytest.raises(su.SetupError, match="incomplete"):
        s.run()
    assert cloud.writes == []


def test_no_snapshot_and_unknown_project(tmp_path):
    s, cloud, state = make(tmp_path)
    with pytest.raises(su.SetupError, match="not in the snapshot"):
        s.run(only_project="ZZZ")
    s.snap.manifest["projects"] = {}
    with pytest.raises(su.SetupError, match="no snapshot"):
        s.run()


def test_unavailable_kind_skipped_with_warning(tmp_path):
    s, cloud, state = make(tmp_path, only_one=True)
    s.snap.write("AAA", "cycles", {"unavailable": "x"}, count=0, unavailable="x")
    s.run()
    assert any("cycles unavailable" in w for w in s.result.warnings)
    assert state.items("cycle") == {}


def test_empty_project_snapshot_and_no_id_response(tmp_path):
    s, cloud, state = make(tmp_path, only_one=True)
    s.snap.write("AAA", "project", [], count=0)
    with pytest.raises(su.SetupError, match="empty"):
        s.run()


def test_create_without_id_refused(tmp_path):
    cloud = FakeCloud()
    cloud.fail_on = "noid"
    s, cloud, state = make(tmp_path, cloud, only_one=True)
    with pytest.raises(su.SetupError, match="no id"):
        s.run()


def test_unusable_state_group_warned(tmp_path):
    s, cloud, state = make(tmp_path, only_one=True)
    s.snap.write(
        "AAA", "states", [{"id": "t", "name": "Triage", "group": "triage", "color": "#1"}], count=1
    )
    s.run()
    assert any("not created" in w for w in s.result.warnings)


def test_state_default_color_and_description(tmp_path):
    s, cloud, state = make(tmp_path, only_one=True)
    s.snap.write(
        "AAA",
        "states",
        [{"id": "n", "name": "New", "group": "started", "color": "", "description": "dd"}],
        count=1,
    )
    s.run()
    pid = state.get("project", P1)
    new = next(x for x in cloud.sub[(pid, "states")] if x["name"] == "New")
    assert new["color"] == su.DEFAULT_COLOR and new["description"] == "dd"


def env(monkeypatch, tmp_path):
    for k, v in {
        "PLANE_CLOUD_URL": BASE,
        "PLANE_CLOUD_WORKSPACE": "ws",
        "PLANE_CLOUD_API_KEY": KEY,
        "PLANE_MIGRATION_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(k, v)


def test_cli_setup_prints_counts_and_names_only(tmp_path, monkeypatch, capsys):
    build_snapshot(tmp_path)
    cloud = FakeCloud()
    real = WriteClient

    def factory(base, ws, keys, rpm=60, **kw):
        return real(
            base, ws, keys, 6000, transport=httpx2.MockTransport(cloud), sleep=lambda s: None
        )

    monkeypatch.setattr(cli, "WriteClient", factory)
    env(monkeypatch, tmp_path)
    assert cli.main(["setup", "--project", "AAA"]) == 0
    out = capsys.readouterr().out
    assert "Zed" in out and "example.test" not in out and KEY not in out
    assert "project: 1 created" in out
    assert [p["identifier"] for p in cloud.projects] == ["AAA"]


def test_cli_setup_failure_exit_code(tmp_path, monkeypatch, capsys):
    build_snapshot(tmp_path)
    cloud = FakeCloud()
    cloud.projects.append({"id": "x", "identifier": "AAA"})
    real = WriteClient
    monkeypatch.setattr(
        cli,
        "WriteClient",
        lambda b, w, k, rpm=60, **kw: real(
            b, w, k, 6000, transport=httpx2.MockTransport(cloud), sleep=lambda s: None
        ),
    )
    env(monkeypatch, tmp_path)
    assert cli.main(["setup"]) == 1
    assert "already exists" in capsys.readouterr().err


def test_cli_setup_missing_key(monkeypatch, capsys):
    for k in ("PLANE_CLOUD_API_KEY", "PLANE_CLOUD_WORKSPACE", "PLANE_CLOUD_API_KEY_2"):
        monkeypatch.delenv(k, raising=False)
    assert cli.main(["setup"]) == 2
