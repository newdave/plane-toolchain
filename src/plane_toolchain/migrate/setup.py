"""Cloud setup from the local snapshot: member map, projects, states, labels, cycles, modules.

Reads the snapshot only (never CE). Every created or matched mapping is saved in State before
the next object, so an interrupted run resumes without duplicates. Nothing is ever deleted,
no invitation is sent and no work item is created.

State kinds (key = CE id, value = Cloud id): member, project, state, label, cycle, module.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot
from plane_toolchain.migrate.state import State

EXTERNAL_SOURCE = "plane-ce-migration"
MODULE_STATUSES = ("backlog", "planned", "in-progress", "paused", "completed", "cancelled")
STATE_GROUPS = ("backlog", "unstarted", "started", "completed", "cancelled")
DEFAULT_COLOR = "#60646C"
PER_PROJECT = ("project", "states", "labels", "cycles", "modules")


class SetupError(RuntimeError):
    """Setup cannot proceed (missing snapshot, identifier clash, unusable response)."""


@dataclass
class SetupResult:
    created: dict[str, int] = field(default_factory=dict)
    matched: dict[str, int] = field(default_factory=dict)
    unmatched_members: list[str] = field(default_factory=list)  # display names only
    cloud_only_states: list[str] = field(default_factory=list)  # "IDENT: name (group)"
    warnings: list[str] = field(default_factory=list)


def _norm(value) -> str:
    return str(value or "").strip().casefold()


class Setup:
    def __init__(self, client, snap: Snapshot, state: State, log: Callable[[str], None] = print):
        self.client = client
        self.snap = snap
        self.state = state
        self.log = log
        self.result = SetupResult()

    def _load(self, scope: str, kind: str):
        if not self.snap.is_complete(scope, kind):
            raise SetupError(f"snapshot {scope}/{kind} is missing or incomplete; run export first")
        data = self.snap.read(scope, kind)
        if isinstance(data, dict) and "unavailable" in data:
            note = f"{scope}/{kind} unavailable in snapshot; skipped"
            if note not in self.result.warnings:
                self.result.warnings.append(note)
            return []
        return data or []

    def _created(self, kind: str, ce_id: str, body, what: str) -> str:
        cloud_id = body.get("id") if isinstance(body, dict) else None
        if not cloud_id:
            raise SetupError(f"Cloud returned no id creating {what}")
        self.state.put(kind, ce_id, cloud_id)
        self.result.created[kind] = self.result.created.get(kind, 0) + 1
        return cloud_id

    def _matched(self, kind: str, ce_id: str, cloud_id: str) -> str:
        self.state.put(kind, ce_id, cloud_id)
        self.result.matched[kind] = self.result.matched.get(kind, 0) + 1
        return cloud_id

    def _member(self, ce_id) -> str | None:
        return self.state.get("member", ce_id) if ce_id else None

    def map_members(self) -> None:
        """GET members/ (SDK api/workspaces.py:34); match CE members by email."""
        ce_members = self._load(WORKSPACE, "members")
        cloud = self.client.get_all("members/")
        by_email = {_norm(m.get("email")): m["id"] for m in cloud if m.get("email") and m.get("id")}
        for m in ce_members:
            ce_id = m.get("id")
            if not ce_id or self.state.get("member", ce_id):
                continue
            cloud_id = by_email.get(_norm(m.get("email")))
            if cloud_id:
                self._matched("member", ce_id, cloud_id)
            else:
                self.result.unmatched_members.append(m.get("display_name") or "(unnamed)")

    def _ensure_project(self, ident: str, existing: dict[str, dict]) -> str:
        """POST projects/ (SDK api/projects.py:37)."""
        rows = self._load(ident, "project")
        if not rows:
            raise SetupError(f"snapshot {ident}/project is empty")
        p = rows[0]
        mapped = self.state.get("project", p["id"])
        if mapped:
            return mapped
        found = existing.get(_norm(ident))
        if found:
            ours = found.get("external_source") == EXTERNAL_SOURCE
            if ours and found.get("external_id") == p["id"]:
                return self._matched("project", p["id"], found["id"])  # resume after a crash
            raise SetupError(f"project identifier {ident} already exists on Cloud; refusing")
        body = {
            "name": p["name"],
            "identifier": p["identifier"],
            "cycle_view": True,
            "module_view": True,
            "page_view": True,
            "external_source": EXTERNAL_SOURCE,
            "external_id": p["id"],
        }
        for key in ("description", "timezone"):
            if p.get(key):
                body[key] = p[key]
        lead = self._member(p.get("project_lead"))
        if lead:
            body["project_lead"] = lead
        return self._created("project", p["id"], self.client.post("projects/", body), ident)

    def _ensure_states(self, ident: str, cloud_pid: str) -> None:
        """GET/POST projects/<id>/states/ (SDK api/states.py:20)."""
        ce_states = self._load(ident, "states")
        cloud = self.client.get_all(f"projects/{cloud_pid}/states/")
        by_key = {(_norm(s.get("name")), _norm(s.get("group"))): s["id"] for s in cloud}
        for s in ce_states:
            if self.state.get("state", s["id"]):
                continue
            key = (_norm(s.get("name")), _norm(s.get("group")))
            if key in by_key:
                self._matched("state", s["id"], by_key[key])
            elif s.get("group") not in STATE_GROUPS:
                self.result.warnings.append(
                    f"{ident}: state {s.get('name')} (group {s.get('group')}) not created"
                )
            else:
                body = {
                    "name": s["name"],
                    "color": s.get("color") or DEFAULT_COLOR,
                    "group": s["group"],
                    "external_source": EXTERNAL_SOURCE,
                    "external_id": s["id"],
                }
                if s.get("sequence") is not None:
                    body["sequence"] = s["sequence"]
                if s.get("description"):
                    body["description"] = s["description"]
                resp = self.client.post(f"projects/{cloud_pid}/states/", body)
                self._created("state", s["id"], resp, f"state {s['name']}")
        used = set(self.state.items("state").values())
        for c in cloud:
            if c["id"] not in used:
                self.result.cloud_only_states.append(f"{ident}: {c.get('name')} ({c.get('group')})")

    def _ensure_labels(self, ident: str, cloud_pid: str) -> None:
        """GET/POST projects/<id>/labels/ (SDK api/labels.py:20). Parents first."""
        ce_labels = self._load(ident, "labels")
        pending = [x for x in ce_labels if not self.state.get("label", x["id"])]
        if not pending:
            return
        cloud = self.client.get_all(f"projects/{cloud_pid}/labels/")
        by_name = {_norm(x.get("name")): x["id"] for x in cloud}
        known = {x["id"] for x in ce_labels}
        while pending:
            later = []
            for lb in pending:
                parent = lb.get("parent")
                if parent in known and not self.state.get("label", parent):
                    later.append(lb)
                else:
                    self._ensure_label(ident, cloud_pid, lb, by_name)
            if later and len(later) == len(pending):  # parent cycle in the snapshot
                lb = later.pop(0)
                self.result.warnings.append(f"{ident}: label {lb.get('name')} has a parent cycle")
                self._ensure_label(ident, cloud_pid, {**lb, "parent": None}, by_name)
            pending = later

    def _ensure_label(self, ident: str, cloud_pid: str, lb: dict, by_name: dict) -> None:
        existing = by_name.get(_norm(lb.get("name")))
        if existing:
            self._matched("label", lb["id"], existing)
            return
        body = {"name": lb["name"], "external_source": EXTERNAL_SOURCE, "external_id": lb["id"]}
        for key in ("color", "description", "sort_order"):
            if lb.get(key) not in (None, ""):
                body[key] = lb[key]
        parent = lb.get("parent")
        if parent:
            cloud_parent = self.state.get("label", parent)
            if cloud_parent:
                body["parent"] = cloud_parent
            else:
                self.result.warnings.append(f"{ident}: label {lb['name']} parent not in snapshot")
        resp = self.client.post(f"projects/{cloud_pid}/labels/", body)
        by_name[_norm(lb["name"])] = self._created("label", lb["id"], resp, f"label {lb['name']}")

    def _ensure_group(self, ident: str, cloud_pid: str, kind: str, route: str) -> None:
        """Cycles (SDK api/cycles.py:35) and modules (SDK api/modules.py:30)."""
        rows = self._load(ident, route)
        pending = [r for r in rows if r.get("id") and not self.state.get(kind, r["id"])]
        if not pending:
            return
        cloud = self.client.get_all(f"projects/{cloud_pid}/{route}/")
        adopt = {
            c["external_id"]: c["id"]
            for c in cloud
            if c.get("external_source") == EXTERNAL_SOURCE and c.get("external_id")
        }
        for r in pending:
            if r["id"] in adopt:
                self._matched(kind, r["id"], adopt[r["id"]])
                continue
            body = {"name": r["name"], "external_source": EXTERNAL_SOURCE, "external_id": r["id"]}
            for key in ("description", "start_date"):
                if r.get(key):
                    body[key] = r[key]
            if kind == "cycle":
                if r.get("end_date"):
                    body["end_date"] = r["end_date"]
                owner = self._member(r.get("owned_by"))
                if owner:
                    body["owned_by"] = owner
            else:
                if r.get("target_date"):
                    body["target_date"] = r["target_date"]
                if r.get("status") in MODULE_STATUSES:
                    body["status"] = r["status"]
                lead = self._member(r.get("lead"))
                if lead:
                    body["lead"] = lead
            resp = self.client.post(f"projects/{cloud_pid}/{route}/", body)
            self._created(kind, r["id"], resp, f"{kind} {r['name']}")

    def run(self, only_project: str | None = None) -> SetupResult:
        projects = self.snap.manifest.get("projects") or {}
        if not projects:
            raise SetupError("no snapshot found; run export first")
        if only_project is not None and only_project not in projects:
            raise SetupError(f"project {only_project} is not in the snapshot")
        idents = [only_project] if only_project else sorted(projects)
        self._load(WORKSPACE, "members")
        for ident in idents:
            for kind in PER_PROJECT:
                self._load(ident, kind)  # fail before any write
        self.map_members()
        existing = {_norm(p.get("identifier")): p for p in self.client.get_all("projects/")}
        for ident in idents:
            cloud_pid = self._ensure_project(ident, existing)
            self.log(f"project {ident}")
            self._ensure_states(ident, cloud_pid)
            self._ensure_labels(ident, cloud_pid)
            self._ensure_group(ident, cloud_pid, "cycle", "cycles")
            self._ensure_group(ident, cloud_pid, "module", "modules")
        return self.result
