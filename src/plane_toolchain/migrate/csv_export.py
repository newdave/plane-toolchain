"""Flatfile CSV generation: one CSV per project from the local snapshot and the State.

Offline only: reads the snapshot and state.json, never calls an API.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from plane_toolchain.migrate.archived import ARCHIVED_KIND
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot, write_private_text
from plane_toolchain.migrate.state import State

COLUMNS = (
    "Title",
    "Description",
    "State",
    "Priority",
    "Assignees",
    "Labels",
    "Start Date",
    "Target Date",
    "Cycle",
    "Module",
    "Created By",
    "Created At",
)
PRIORITIES = ("urgent", "high", "medium", "low", "none")
MARKER_FORMAT = "[ce:{}]"
# A CE work item UUID (API) or `PROJ-n` (rows from the UI export, which carries no UUIDs).
MARKER_RE = re.compile(r"\[ce:([0-9a-fA-F-]{36}|[A-Za-z][A-Za-z0-9_]*-\d+)\]")


class CsvError(RuntimeError):
    """The CSV cannot be built yet. Messages name commands, never emails or keys."""


@dataclass
class CsvResult:
    project: str
    rows: int
    path: Path
    dropped_people: list[str] = field(default_factory=list)  # display names only
    notes: list[str] = field(default_factory=list)
    # kind ("label", "cycle", "module") -> emitted names containing a comma
    comma_names: dict[str, list[str]] = field(default_factory=dict)


def marker(ce_id: str) -> str:
    return MARKER_FORMAT.format(ce_id)


def parse_marker(description: str) -> str | None:
    """Return the CE work item id from the final line of a Description, else None."""
    last = description.replace("\r\n", "\n").rstrip("\n").split("\n")[-1]
    m = MARKER_RE.fullmatch(last)
    return m.group(1) if m else None


def _date(value) -> str:
    return str(value)[:10] if value else ""


def _lookup(rows: list[dict]) -> dict[str, dict]:
    return {r["id"]: r for r in rows if r.get("id")}


class RowBuilder:
    """Builds CSV rows. Cloud emails of matched members equal the CE snapshot emails
    (setup matches by email), so the CE member email is used for mapped members."""

    def __init__(
        self,
        *,
        states: list[dict],
        labels: list[dict],
        members: dict[str, dict],
        member_map: dict[str, str],
        cycles: list[dict],
        modules: list[dict],
    ):
        self.states = _lookup(states)
        self.labels = _lookup(labels)
        self.members = members
        self.member_map = member_map
        self.cycle_of: dict[str, str] = {}
        for c in cycles:
            for i in c.get("issue_ids") or []:
                self.cycle_of.setdefault(i, c.get("name", ""))
        self.module_of: dict[str, str] = {}
        for m in modules:
            for i in m.get("issue_ids") or []:
                self.module_of.setdefault(i, m.get("name", ""))
        self.dropped: dict[str, str] = {}  # ce user id -> display name
        self.comma_names: dict[str, set[str]] = {}

    def _name(self, kind: str, name: str) -> str:
        if "," in name:
            self.comma_names.setdefault(kind, set()).add(name)
        return name

    def _email(self, user_id) -> str | None:
        if not user_id:
            return None
        member = self.members.get(user_id) or {}
        if user_id in self.member_map and member.get("email"):
            return member["email"]
        self.dropped[user_id] = member.get("display_name") or "(unnamed)"
        return None

    def row(self, item: dict) -> list[str]:
        desc = (item.get("description_stripped") or "").replace("\r\n", "\n").rstrip("\n")
        tag = marker(item["id"])
        description = f"{desc}\n{tag}" if desc else tag
        state = self.states.get(item.get("state") or "", {}).get("name", "")
        priority = item.get("priority") or "none"
        if priority not in PRIORITIES:
            priority = "none"
        assignees = [e for e in map(self._email, item.get("assignees") or []) if e]
        labels = [
            self._name("label", self.labels[i]["name"])
            for i in item.get("labels") or []
            if i in self.labels
        ]
        cycle = self._name("cycle", self.cycle_of.get(item["id"]) or item.get("cycle_name") or "")
        module = self._name(
            "module", self.module_of.get(item["id"]) or item.get("module_name") or ""
        )
        return [
            item.get("name") or "",
            description,
            state,
            priority,
            ",".join(assignees),
            ",".join(labels),
            _date(item.get("start_date")),
            _date(item.get("target_date")),
            cycle,
            module,
            self._email(item.get("created_by")) or "",
            _date(item.get("created_at")),
        ]


def render_csv(rows: list[list[str]]) -> str:
    out = io.StringIO(newline="")
    w = csv.writer(out, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    w.writerow(COLUMNS)
    w.writerows(rows)
    return out.getvalue()


def build_rows(items: list[dict], builder: RowBuilder) -> list[list[str]]:
    """Rows in CE sequence_id order. Any source of work item dicts can be passed in."""
    return [builder.row(i) for i in sorted(items, key=lambda i: i.get("sequence_id") or 0)]


def _list(snap: Snapshot, scope: str, kind: str) -> list[dict]:
    data = snap.read(scope, kind)
    return data if isinstance(data, list) else []


def check_mapped(snap: Snapshot, state: State, ident: str) -> None:
    info = snap.manifest["projects"].get(ident)
    if not info:
        raise CsvError(f"project {ident!r} is not in the snapshot; run export first")
    hint = f"run `python -m plane_toolchain.migrate setup --project {ident}` first"
    if not state.get("project", info["id"]):
        raise CsvError(f"project {ident} has no Cloud project mapping; {hint}")
    for kind in ("state", "label"):
        rows = _list(snap, ident, kind + "s")
        if any(not state.get(kind, r["id"]) for r in rows if r.get("id")):
            raise CsvError(f"project {ident} has unmapped {kind}s; {hint}")


def export_project(
    snap: Snapshot,
    state: State,
    ident: str,
    *,
    extra_items: Callable[[], list[dict]] | None = None,
) -> CsvResult:
    check_mapped(snap, state, ident)
    items = list(_list(snap, ident, "work_items"))
    notes = []
    archived = _list(snap, ident, "archived_work_items")
    if f"{ident}/archived_work_items" in snap.unavailable():
        notes.append("archived work items unavailable from CE; none included")
    seen = {i.get("id") for i in items}
    items += [i for i in archived if i.get("id") not in seen]
    exported = _list(snap, ident, ARCHIVED_KIND)
    if snap.is_complete(ident, ARCHIVED_KIND):
        seen = {i.get("id") for i in items}
        items += [i for i in exported if i.get("id") not in seen]
    else:
        notes.append(
            "archived work items not imported; run `import-archived --zip PATH` "
            "to include them (active items only)"
        )
    if extra_items:
        seen = {i.get("id") for i in items}
        items += [i for i in extra_items() if i.get("id") not in seen]
    builder = RowBuilder(
        states=_list(snap, ident, "states"),
        labels=_list(snap, ident, "labels"),
        members=_lookup(_list(snap, WORKSPACE, "members")),
        member_map=state.items("member"),
        cycles=_list(snap, ident, "cycles"),
        modules=_list(snap, ident, "modules"),
    )
    rows = build_rows(items, builder)
    path = snap.data_dir / "csv" / f"{ident}.csv"
    write_private_text(path, render_csv(rows))
    comma_names = {k: sorted(v) for k, v in sorted(builder.comma_names.items())}
    dropped = set(builder.dropped.values())
    dropped.update(n for i in exported for n in i.get("dropped_names") or [])
    return CsvResult(ident, len(rows), path, sorted(dropped), notes, comma_names)


def export_all(snap: Snapshot, state: State, only_project: str | None = None) -> list[CsvResult]:
    idents = sorted(snap.manifest["projects"])
    if only_project:
        if only_project not in idents:
            raise CsvError(f"project {only_project!r} is not in the snapshot; run export first")
        idents = [only_project]
    if not idents:
        raise CsvError("no snapshot found; run export first")
    for ident in idents:  # refuse all before writing any
        check_mapped(snap, state, ident)
    return [export_project(snap, state, i) for i in idents]
