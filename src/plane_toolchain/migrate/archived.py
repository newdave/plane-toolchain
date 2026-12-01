"""Archived work items from CE's own workspace export (JSON format, a zip).

CE's API cannot return archived work items to an API key, so the owner downloads the export
from the CE UI during the freeze. This module reads that zip in memory (never extracts it),
keeps only archived rows that the API snapshot lacks, resolves people, states and labels to
snapshot ids, and stores the result as `archived_export.json` per project.

Offline only. Messages carry identifiers and display names, never emails or keys.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot

ARCHIVED_KIND = "archived_export"
MAX_TOTAL_BYTES = 200 * 1024 * 1024
_ID = re.compile(r"(.+)-(\d+)")
_DRIVE = re.compile(r"[A-Za-z]:")
ARCHIVED_UNKNOWN = "unknown"  # Archived At was present but unreadable; still archived
# CE v1.5.1 exporters: dates "%a, %d %b %Y", timestamps "%a, %d %b %Y %I:%M:%S %Z%z" (12-hour
# clock without AM/PM, so only the date part is trusted).
_CE_DATE = re.compile(r"[A-Za-z]{3}, (\d{1,2} [A-Za-z]{3} \d{4})(?!\d)")
_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%d %b %Y %H:%M:%S",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%a, %d %b %Y %H:%M:%S",
)


class ArchivedError(RuntimeError):
    """The export zip cannot be imported. Messages never carry row contents."""


@dataclass
class ImportResult:
    imported: dict[str, int] = field(default_factory=dict)  # project -> archived rows stored
    skipped_active: dict[str, int] = field(default_factory=dict)  # already in the API snapshot
    unmatched_people: list[str] = field(default_factory=list)  # display names only
    notes: list[str] = field(default_factory=list)


def _unsafe(name: str) -> bool:
    parts = name.replace("\\", "/").split("/")
    return name.startswith(("/", "\\")) or bool(_DRIVE.match(name)) or ".." in parts


def read_export_zip(data: bytes) -> tuple[list[dict], list[str]]:
    """Return (rows, notes) from every JSON member that holds a list of work item objects."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ArchivedError("not a zip file") from exc
    with zf:
        infos = zf.infolist()
        for info in infos:
            if _unsafe(info.filename):
                raise ArchivedError("unsafe member path in zip; refusing the whole file")
            if info.flag_bits & 0x1:
                raise ArchivedError("zip member is encrypted")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise ArchivedError("zip is over the size limit of 200 MB uncompressed")
        budget = MAX_TOTAL_BYTES
        rows: list[dict] = []
        notes: list[str] = []
        found = False
        for info in infos:
            base = info.filename.rsplit("/", 1)[-1]
            if info.is_dir() or not base.lower().endswith(".json"):
                continue
            if info.filename.startswith("__MACOSX/") or base.startswith("._"):
                continue
            with zf.open(info) as fh:
                raw = fh.read(budget + 1)
            budget -= len(raw)
            if budget < 0:
                raise ArchivedError("zip is over the size limit of 200 MB uncompressed")
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                raise ArchivedError(f"member {info.filename} is not valid JSON") from exc
            if isinstance(parsed, list) and all(isinstance(r, dict) for r in parsed):
                found = True
                rows += parsed
            elif isinstance(parsed, list):
                found = True
                rows += [r for r in parsed if isinstance(r, dict)]
                notes.append(f"unusable entries ignored in {info.filename}")
            else:
                notes.append(f"ignored {info.filename}: not a work item list")
        if not found:
            raise ArchivedError("no work item export found in the zip (expected .json lists)")
    return rows, notes


def parse_date(value) -> str | None:
    """ISO string for a lenient date, "" for empty, None when unparseable."""
    text = str(value).strip() if value is not None else ""
    if not text:
        return ""
    m = _CE_DATE.match(text)
    if m:
        try:
            return datetime.strptime(m.group(1), "%d %b %Y").date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text).isoformat()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).isoformat()
        except ValueError:
            continue
    return None


def _norm(text) -> str:
    return " ".join(str(text or "").split()).lower()


def _as_list(value) -> list:
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


class _Resolver:
    def __init__(self, snap: Snapshot, ident: str):
        members = snap.read(WORKSPACE, "members")
        self.people: dict[str, list[str]] = {}
        for m in members if isinstance(members, list) else []:
            full = _norm(f"{m.get('first_name') or ''} {m.get('last_name') or ''}")
            if full and m.get("id"):
                self.people.setdefault(full, []).append(m["id"])
        self.states = self._names(snap, ident, "states")
        self.labels = self._names(snap, ident, "labels")

    @staticmethod
    def _names(snap: Snapshot, ident: str, kind: str) -> dict[str, str]:
        rows = snap.read(ident, kind)
        return {
            _norm(r.get("name")): r["id"]
            for r in (rows if isinstance(rows, list) else [])
            if r.get("id") and r.get("name")
        }

    def person(self, name) -> str | None:
        ids = self.people.get(_norm(name), [])
        return ids[0] if len(ids) == 1 else None


def _relations(value) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for kind, refs in (value or {}).items() if isinstance(value, dict) else []:
        key = re.sub(r"[\s-]+", "_", str(kind).strip().lower())
        found = [str(r).strip() for r in _as_list(refs) if str(r).strip()]
        if found:
            out.setdefault(key, []).extend(found)
    return out


def _identify(raw: dict) -> tuple[str, int] | None:
    ident = str(raw.get("Project Identifier") or "").strip()
    seq = raw.get("Sequence ID")
    m = _ID.fullmatch(str(raw.get("ID") or "").strip())
    if m and (not ident or not str(seq or "").strip().isdigit()):
        ident, seq = m.group(1), m.group(2)
    if not ident or not str(seq).strip().isdigit():
        return None
    return ident, int(seq)


def _normalise(raw: dict, ident: str, seq: int, res: _Resolver, out: ImportResult) -> dict:
    rid = f"{ident}-{seq}"
    dropped: set[str] = set()

    def when(key: str) -> str:
        parsed = parse_date(raw.get(key))
        if parsed is None:
            out.notes.append(f"{rid}: unparseable {key} {str(raw.get(key))!r}; left empty")
            return ""
        return parsed

    def person(name) -> str | None:
        if not _norm(name):
            return None
        found = res.person(name)
        if not found:
            dropped.add(" ".join(str(name).split()))
        return found

    assignees = [i for i in (person(n) for n in _as_list(raw.get("Assignees"))) if i]
    creator = person(raw.get("Created By"))
    labels = []
    for name in _as_list(raw.get("Labels")):
        if _norm(name) in res.labels:
            labels.append(res.labels[_norm(name)])
        else:
            out.notes.append(f"{rid}: unknown label {str(name)!r}; dropped")
    state_name = str(raw.get("State") or "").strip()
    state = res.states.get(_norm(state_name))
    if state_name and not state:
        out.notes.append(f"{rid}: unknown state {state_name!r}; left empty")
    modules = [str(m) for m in _as_list(raw.get("Module Name"))]
    cycle = _as_list(raw.get("Cycle Name"))
    comments = []
    for c in _as_list(raw.get("Comments")):
        if not isinstance(c, dict) or not str(c.get("comment") or "").strip():
            continue
        stamp = parse_date(c.get("created_at"))
        if stamp is None:
            out.notes.append(f"{rid}: unparseable comment date {str(c.get('created_at'))!r}")
        comments.append(
            {
                "comment": str(c["comment"]),
                "created_at": stamp if stamp is not None else str(c.get("created_at")),
                "created_by": " ".join(str(c.get("created_by") or "").split()),
            }
        )
    archived_at = parse_date(raw.get("Archived At"))
    if archived_at is None:
        out.notes.append(
            f"{rid}: unparseable Archived At {str(raw.get('Archived At'))!r}; still archived"
        )
        archived_at = ARCHIVED_UNKNOWN
    priority = str(raw.get("Priority") or "").strip().lower()
    return {
        "id": rid,
        "project": ident,
        "sequence_id": seq,
        "name": str(raw.get("Name") or ""),
        "description_stripped": str(raw.get("Description") or ""),
        "priority": priority or "none",
        "state": state,
        "labels": labels,
        "assignees": assignees,
        "created_by": creator,
        "start_date": when("Start Date"),
        "target_date": when("Target Date"),
        "created_at": when("Created At"),
        "archived_at": archived_at,
        "parent": str(raw.get("Parent") or "").strip() or None,
        "cycle_name": str(cycle[0]) if cycle else "",
        "module_name": modules[0] if modules else "",
        "module_names": modules,
        "relations": _relations(raw.get("Relations")),
        "comments": comments,
        "links": [str(u) for u in _as_list(raw.get("Link")) if str(u).strip()],
        "dropped_names": sorted(dropped),
    }


def import_archived(snap: Snapshot, data: bytes) -> ImportResult:
    """Parse the zip and store archived rows per snapshot project. Replaces earlier imports."""
    projects = sorted(snap.manifest["projects"])
    if not projects:
        raise ArchivedError("no snapshot found; run export first")
    raw_rows, notes = read_export_zip(data)
    out = ImportResult(notes=notes)
    active: dict[str, set[int]] = {}
    for ident in projects:
        seqs: set[int] = set()
        for kind in ("work_items", "archived_work_items"):
            rows = snap.read(ident, kind)
            seqs |= {
                r["sequence_id"]
                for r in (rows if isinstance(rows, list) else [])
                if isinstance(r, dict) and isinstance(r.get("sequence_id"), int)
            }
        active[ident] = seqs
    resolvers = {ident: _Resolver(snap, ident) for ident in projects}
    stored: dict[str, dict[str, dict]] = {ident: {} for ident in projects}
    people: set[str] = set()
    unknown: set[str] = set()
    for raw in raw_rows:
        if not str(raw.get("Archived At") or "").strip():
            continue
        ident_seq = _identify(raw)
        if ident_seq is None:
            out.notes.append("a row without a usable ID was skipped")
            continue
        ident, seq = ident_seq
        if ident not in stored:
            unknown.add(ident)
            continue
        if seq in active[ident]:
            out.skipped_active[ident] = out.skipped_active.get(ident, 0) + 1
            continue
        row = _normalise(raw, ident, seq, resolvers[ident], out)
        people.update(row["dropped_names"])
        stored[ident].setdefault(row["id"], row)
    for ident in sorted(unknown):
        out.notes.append(f"archived rows for project {ident} skipped: not in the snapshot")
    for ident in projects:
        rows = sorted(stored[ident].values(), key=lambda r: r["sequence_id"])
        snap.write(ident, ARCHIVED_KIND, rows, count=len(rows))
        out.imported[ident] = len(rows)
    out.unmatched_people = sorted(people)
    return out
