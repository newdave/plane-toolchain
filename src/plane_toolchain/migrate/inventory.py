"""Inventory of a local CE snapshot: counts per project and kind. Reads files only."""

from __future__ import annotations

import re
from pathlib import Path

from plane_toolchain.migrate.archived import ARCHIVED_KIND
from plane_toolchain.migrate.snapshot import (
    WORKSPACE,
    Snapshot,
    write_private_json,
    write_private_text,
)

_IMG = re.compile(r"<img\b", re.IGNORECASE)
COLUMNS = (
    "work_items_active",
    "work_items_archived",
    "archived_export",
    "comments",
    "links",
    "relations",
    "cycles",
    "modules",
    "pages",
    "states",
    "labels",
    "attachments",
    "embedded_images",
    "entry_errors",
)
KINDS = (
    "work_items",
    "archived_work_items",
    "comments",
    "links",
    "relations",
    "cycles",
    "modules",
    "pages",
    "states",
    "labels",
)
ENTRY_KINDS = ("comments", "links", "relations", "cycles", "modules")


def _images(*texts) -> int:
    return sum(len(_IMG.findall(t)) for t in texts if isinstance(t, str))


def _project(snap: Snapshot, ident: str) -> dict:
    data, na, missing = {}, [], []
    for kind in KINDS:
        entry = snap.manifest["kinds"].get(f"{ident}/{kind}")
        if not entry or not entry.get("complete"):
            missing.append(kind)
            data[kind] = None
        elif "unavailable" in entry:
            na.append(kind)
            data[kind] = None
        else:
            data[kind] = snap.read(ident, kind)
    items = data["work_items"]
    archived = data["archived_work_items"]
    row: dict = {c: None for c in COLUMNS}
    if items is not None:
        flagged = [w for w in items if w.get("archived_at")]
        row["work_items_active"] = len(items) - len(flagged)
        row["work_items_archived"] = len(flagged)
    if archived is not None:
        row["work_items_archived"] = (row["work_items_archived"] or 0) + len(archived)
    if snap.is_complete(ident, ARCHIVED_KIND):
        exported = snap.read(ident, ARCHIVED_KIND) or []
        row["archived_export"] = len(exported)
        row["work_items_archived"] = (row["work_items_archived"] or 0) + len(exported)
    else:
        row["archived_export"] = "not imported"
    for kind in ("cycles", "modules", "pages", "states", "labels"):
        if data[kind] is not None:
            row[kind] = len(data[kind])
    for kind in ("comments", "links"):
        if data[kind] is not None:
            row[kind] = sum(len(e["items"]) for e in data[kind] if "error" not in e)
    if data["relations"] is not None:
        row["relations"] = sum(
            len(v) for e in data["relations"] if "error" not in e for v in e["items"].values()
        )
    pool = (items or []) + (archived or [])
    if items is not None:
        counted = [w for w in pool if w.get("attachment_count") is not None]
        row["attachments"] = sum(int(w["attachment_count"]) for w in counted) if counted else None
        images = _images(*(w.get("description_html") for w in pool))
        images += _images(
            *(c.get("comment_html") for e in data["comments"] or [] for c in e.get("items", []))
        )
        images += _images(*(p.get("description_html") for p in data["pages"] or []))
        row["embedded_images"] = images
    errors = [
        {"kind": kind, "id": e.get("issue_id") or e.get("id"), "error": e["error"]}
        for kind in ENTRY_KINDS
        for e in data[kind] or []
        if "error" in e
    ]
    row["entry_errors"] = len(errors)
    row["errors"] = errors
    row["unavailable"] = na
    row["not_exported"] = missing
    return row


def build_inventory(snap: Snapshot) -> dict:
    projects = {ident: _project(snap, ident) for ident in sorted(snap.manifest["projects"])}
    totals = {c: sum(p[c] for p in projects.values() if isinstance(p[c], int)) for c in COLUMNS}
    members = snap.read(WORKSPACE, "members")
    return {
        "started_at": snap.manifest.get("started_at"),
        "finished_at": snap.manifest.get("finished_at"),
        "workspace": {"members": len(members) if isinstance(members, list) else None},
        "projects": projects,
        "totals": totals,
        "unavailable": snap.unavailable(),
        "partial_unavailable": snap.partial_unavailable(),
    }


def _cell(value) -> str:
    return "n/a" if value is None else str(value)


def _notes(inv: dict) -> list[str]:
    lines = [f"unavailable: {k}: {v}" for k, v in inv["unavailable"].items()]
    for key, reasons in inv.get("partial_unavailable", {}).items():
        lines += [f"partially unavailable: {key}: {r}" for r in reasons]
    for ident, p in inv["projects"].items():
        lines += [f"entry error: {ident}/{e['kind']} {e['id']}: {e['error']}" for e in p["errors"]]
    return lines


def render_table(inv: dict) -> str:
    head = ["Project", *COLUMNS]
    rows = [[ident, *(_cell(p[c]) for c in COLUMNS)] for ident, p in inv["projects"].items()]
    rows.append(["TOTAL", *(str(inv["totals"][c]) for c in COLUMNS)])
    widths = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    fmt = lambda r: "  ".join(v.ljust(widths[i]) for i, v in enumerate(r)).rstrip()  # noqa: E731
    lines = [fmt(head), *(fmt(r) for r in rows)]
    lines.append(f"workspace members: {_cell(inv['workspace']['members'])}")
    lines += _notes(inv)
    return "\n".join(lines)


def render_markdown(inv: dict) -> str:
    cols = ["Project", *COLUMNS]
    lines = ["# CE inventory", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for ident, p in inv["projects"].items():
        lines.append("| " + " | ".join([ident, *(_cell(p[c]) for c in COLUMNS)]) + " |")
    lines.append("| TOTAL | " + " | ".join(str(inv["totals"][c]) for c in COLUMNS) + " |")
    lines += ["", f"Workspace members: {_cell(inv['workspace']['members'])}", ""]
    lines += [f"- {n}" for n in _notes(inv)]
    return "\n".join(lines) + "\n"


def write_inventory(data_dir: Path, inv: dict) -> None:
    write_private_json(Path(data_dir) / "inventory.json", inv)
    write_private_text(Path(data_dir) / "inventory.md", render_markdown(inv))
