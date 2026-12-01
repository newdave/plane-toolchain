"""Backfill: restore what the CSV import could not carry, through the Cloud API.

Work items are matched to CE only by the `[ce:<UUID>]` marker the CSV put in each description.
The tool never creates or deletes work items. Every phase is resumable: a State kind records
each finished object, so a rerun skips it. A failed object is recorded and the phase carries
on; only 401 and 403 stop the run. Messages carry identifiers and HTTP statuses, never emails,
keys or response bodies.

Cloud routes (SDK 0.3.3, relative to /api/v1/workspaces/<slug>/, trailing slash as the SDK):
  GET   projects/<p>/work-items/                      list (match)
  GET   projects/<p>/work-items/<w>/                  retrieve (archive state check)
  PATCH projects/<p>/work-items/<w>/                  description_html, parent
  POST  projects/<p>/work-items/<w>/archive/
  POST  projects/<p>/{cycles,modules}/<id>/archive/
  POST  projects/<p>/modules/<m>/module-issues/       {"issues": [...]}
  GET/POST projects/<p>/work-items/<w>/comments/      comment_html, access, external_*, parent
  GET/POST projects/<p>/work-items/<w>/links/         url, title
  GET/POST projects/<p>/work-items/<w>/relations/     relation_type, issues
  GET/POST projects/<p>/pages/ and POST pages/<id>/archive/
"""

from __future__ import annotations

import hashlib
import html as htmllib
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from plane_toolchain.migrate.archived import ARCHIVED_KIND
from plane_toolchain.migrate.csv_export import MARKER_RE
from plane_toolchain.migrate.http import ApiError, WriteClient
from plane_toolchain.migrate.rewrite import RewriteContext, rewrite_html
from plane_toolchain.migrate.setup import EXTERNAL_SOURCE
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot
from plane_toolchain.migrate.state import State

PHASES = (
    "match",
    "descriptions",
    "parents",
    "modules",
    "comments",
    "links",
    "relations",
    "pages",
    "archive",  # last: Cloud hides an archived item from every item route, so nothing may write to it after
)
FATAL_STATUS = (401, 403)
MODULE_BATCH = 50
_TAG = re.compile(r"<[^>]+>")

# CE relation kind -> (Cloud relation_type, swap). CE exposes eight kinds, each seen from both
# of its items. `a <kind> b` with swap=True is stored as `b <canonical> a`, so both sides of one
# relation collapse to one create. duplicate and relates_to are symmetric and are sorted.
RELATION_CANON: dict[str, tuple[str, bool]] = {
    "blocked_by": ("blocked_by", False),
    "blocking": ("blocked_by", True),
    "start_before": ("start_before", False),
    "start_after": ("start_before", True),
    "finish_before": ("finish_before", False),
    "finish_after": ("finish_before", True),
    "duplicate": ("duplicate", False),
    "relates_to": ("relates_to", False),
}
SYMMETRIC = ("duplicate", "relates_to")


class BackfillError(RuntimeError):
    """Backfill cannot proceed. Messages name commands and identifiers, never values."""


@dataclass
class BackfillResult:
    counts: dict[str, int] = field(default_factory=dict)
    reports: dict[str, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def count(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def report(self, key: str, text: str) -> None:
        rows = self.reports.setdefault(key, [])
        if text not in rows:
            rows.append(text)


def find_marker(row: dict) -> str | None:
    """The CE work item id in a Cloud work item description (HTML or plain), else None."""
    for key in ("description_html", "description_stripped"):
        text = row.get(key) or ""
        found = MARKER_RE.findall(htmllib.unescape(_TAG.sub(" ", text)))
        if found:
            return found[-1]
    return None


def _norm_name(name) -> str:
    return " ".join(str(name or "").split()).lower()


def _plain_html(text: str) -> str:
    """Plain text as HTML: blank-line separated paragraphs, single newlines as <br>."""
    paras = [p for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()) if p.strip()]
    if not paras:
        return "<p></p>"
    return "".join(f"<p>{htmllib.escape(p.strip()).replace(chr(10), '<br>')}</p>" for p in paras)


def canonical_relation(kind: str, a: str, b: str) -> tuple[str, str, str]:
    """`a <kind> b` as (canonical Cloud kind, x, y) meaning `x <canonical> y`."""
    canon, swap = RELATION_CANON[kind]
    if kind in SYMMETRIC:
        a, b = sorted((a, b))
    elif swap:
        a, b = b, a
    return canon, a, b


def _ref_id(entry) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return entry.get("issue_id") or entry.get("id")
    return None


class Backfill:
    def __init__(
        self,
        client: WriteClient,
        snap: Snapshot,
        state: State,
        ctx: RewriteContext,
        log: Callable[[str], None] = print,
    ):
        self.c = client
        self.snap = snap
        self.state = state
        self.ctx = ctx
        self.log = log
        self.res = BackfillResult()
        self._members: dict[str, str] | None = None
        self._page_bodies: dict[str, str] = {}
        self._refs: dict[str, str] | None = None
        self._archived_items: dict[str, set[str]] = {}

    # ---- plumbing ---------------------------------------------------------------
    def _read(self, scope: str, kind: str) -> list:
        data = self.snap.read(scope, kind)
        return data if isinstance(data, list) else []

    def _projects(self, only: str | None) -> list[tuple[str, str, str]]:
        known = self.snap.manifest.get("projects") or {}
        if not known:
            raise BackfillError("no snapshot found; run export first")
        if only is not None and only not in known:
            raise BackfillError(f"project {only} is not in the snapshot")
        out = []
        for ident in [only] if only else sorted(known):
            cloud = self.state.get("project", known[ident]["id"])
            if not cloud:
                raise BackfillError(
                    f"project {ident} has no Cloud mapping; run "
                    f"`python -m plane_toolchain.migrate setup --project {ident}` first"
                )
            out.append((ident, known[ident]["id"], cloud))
        return out

    def _items(self, ident: str) -> list[dict]:
        """Snapshot work items, then archived-export rows (their id is the `PROJ-n` marker)."""
        rows = {r["id"]: r for r in self._read(ident, "work_items") if r.get("id")}
        for kind in ("archived_work_items", ARCHIVED_KIND):
            for r in self._read(ident, kind):
                if r.get("id"):
                    rows.setdefault(r["id"], r)
        return list(rows.values())

    def _exported(self, ident: str) -> list[dict]:
        return [r for r in self._read(ident, ARCHIVED_KIND) if r.get("id")]

    def _resolve(self, ref: str | None) -> str | None:
        """A `PROJ-n` reference as the key State uses: the CE UUID of an active item, else the
        reference itself (archived export rows are keyed by `PROJ-n`)."""
        if self._refs is None:
            self._refs = {}
            for ident in self.snap.manifest.get("projects") or {}:
                for kind in ("work_items", "archived_work_items"):
                    for r in self._read(ident, kind):
                        if r.get("id") and isinstance(r.get("sequence_id"), int):
                            self._refs[f"{ident}-{r['sequence_id']}"] = r["id"]
        return self._refs.get(ref, ref) if ref else None

    def _guard(self, phase: str, ident: str, ref: str, fn: Callable[[], None]) -> bool:
        """Run one object's writes; record a failure and carry on, except 401/403."""
        try:
            fn()
        except ApiError as exc:
            if exc.status in FATAL_STATUS and not exc.blocked:
                raise
            if exc.blocked:
                what = "blocked by Cloud firewall (content); fix by hand"
            else:
                what = f"HTTP {exc.status}" if exc.status else "request failed"
            self.res.errors.append(f"{phase} {ident} {ref}: {what}")
            return False
        return True

    def _rewrite(self, phase: str, ident: str, ref: str, text: str) -> str:
        return self._rewrite_r(phase, ident, ref, text).html

    @staticmethod
    def _unresolved(r, pages: bool) -> bool:
        """Unmapped mentions or work-item links. Page links count only where `pages` is set:
        Pages do not exist yet when descriptions and new Pages are written, and the Page link
        refresh fixes them later in the same run."""
        links = [u for u in r.unmapped_links if pages or not u.startswith("page:")]
        return bool(links or r.unmapped_mentions)

    @staticmethod
    def _digest(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def _track(self, kind: str, ce_id: str, r, pages: bool = False) -> None:
        """Record that a written body still holds unmapped references (by body digest), so a
        rerun retries it once the targets are mapped; clear the record when it is clean."""
        if self._unresolved(r, pages):
            self.state.put(kind, ce_id, self._digest(r.html))
        else:
            self.state.drop(kind, ce_id)

    def _rewrite_r(self, phase: str, ident: str, ref: str, text: str):
        r = rewrite_html(text, self.ctx)
        self.res.count(f"{phase}.images", r.images)
        self.res.count(f"{phase}.mentions", r.mentions)
        self.res.count(f"{phase}.links_rewritten", r.links)
        for m in r.unmapped_mentions:
            self.res.report("unmapped_mention", f"{ident} {ref} {m}")
        for ln in r.unmapped_links:
            self.res.report("unmapped_link", f"{ident} {ref} {ln}")
        return r

    def _author(self, user_id) -> str:
        if self._members is None:
            self._members = {
                m["id"]: m.get("display_name") or ""
                for m in self._read(WORKSPACE, "members")
                if m.get("id")
            }
        return self._members.get(user_id or "") or "unknown user"

    # ---- run --------------------------------------------------------------------
    def run(self, phases: list[str] | None = None, only_project: str | None = None):
        chosen = list(phases) if phases else list(PHASES)
        for p in chosen:
            if p not in PHASES:
                raise BackfillError(f"unknown phase '{p}'; phases: {', '.join(PHASES)}")
        projects = self._projects(only_project)
        self.res = BackfillResult()
        for ident, _ce_pid, _cloud_pid in projects:
            if not self.snap.is_complete(ident, ARCHIVED_KIND):
                self.res.report("archived_not_imported", ident)
        for phase in (p for p in PHASES if p in chosen):
            self.log(f"phase {phase}")
            getattr(self, f"_phase_{phase}")(projects)
        return self.res

    # ---- match ------------------------------------------------------------------
    def _phase_match(self, projects) -> None:
        known_cloud = set(self.state.items("workitem").values())
        for ident, _ce_pid, cloud_pid in projects:
            ce_ids = {r["id"] for r in self._items(ident)}
            found: dict[str, str] = {}
            for row in self.c.get_all(f"projects/{cloud_pid}/work-items/"):
                ce_id = find_marker(row)
                cid = row.get("id")
                if not cid:
                    continue
                if ce_id is None:
                    if cid not in known_cloud:
                        self.res.report("no_marker", f"{ident} {cid}")
                    continue
                if ce_id not in ce_ids:
                    self.res.report("unknown_marker", f"{ident} {cid}")
                    continue
                if ce_id in found:
                    raise BackfillError(
                        f"duplicate marker for CE work item {ce_id} in project {ident} "
                        f"(Cloud {found[ce_id]} and {cid}); was the CSV imported twice?"
                    )
                found[ce_id] = cid
            for ce_id, cid in found.items():
                have = self.state.get("workitem", ce_id)
                if have and have != cid:
                    raise BackfillError(
                        f"conflict: CE work item {ce_id} is already mapped to another Cloud item"
                    )
            for ce_id, cid in found.items():
                if not self.state.get("workitem", ce_id):
                    self.state.put("workitem", ce_id, cid)
                    self.res.count("match.matched")
            for ce_id in sorted(ce_ids):
                if not self.state.get("workitem", ce_id):
                    self.res.report("no_cloud_match", f"{ident} {ce_id}")

    # ---- descriptions -----------------------------------------------------------
    def _description_html(self, row: dict) -> str:
        text = row.get("description_html")
        if text and text.strip():
            return text
        return _plain_html(row.get("description_stripped") or "")

    def _phase_descriptions(self, projects) -> None:
        for ident, _ce_pid, cloud_pid in projects:
            for row in self._items(ident):
                ce_id, cid = row["id"], self.state.get("workitem", row["id"])
                done = self.state.get("description", ce_id)
                pending = self.state.get("description_unresolved", ce_id)
                if not cid or (done and pending is None):
                    continue
                r = self._rewrite_r("descriptions", ident, ce_id, self._description_html(row))
                if done and pending == self._digest(r.html):
                    continue  # still unresolved, same body: nothing new to write

                def patch(cid=cid, r=r, ce_id=ce_id, cloud_pid=cloud_pid):
                    self.c.patch(
                        f"projects/{cloud_pid}/work-items/{cid}/", {"description_html": r.html}
                    )
                    self.state.put("description", ce_id, cid)
                    self._track("description_unresolved", ce_id, r)
                    self.res.count("descriptions.patched")

                self._guard("descriptions", ident, ce_id, patch)

    # ---- parents ----------------------------------------------------------------
    def _phase_parents(self, projects) -> None:
        for ident, _ce_pid, cloud_pid in projects:
            for row in self._items(ident):
                ce_id, parent = row["id"], self._resolve(row.get("parent"))
                cid = self.state.get("workitem", ce_id)
                if not parent or not cid or self.state.get("parent", ce_id):
                    continue
                pid = self.state.get("workitem", parent)
                if not pid:
                    self.res.report("parent_unmapped", f"{ident} {ce_id} -> {parent}")
                    continue

                def patch(cid=cid, pid=pid, ce_id=ce_id, cloud_pid=cloud_pid):
                    self.c.patch(f"projects/{cloud_pid}/work-items/{cid}/", {"parent": pid})
                    self.state.put("parent", ce_id, pid)
                    self.res.count("parents.set")

                self._guard("parents", ident, ce_id, patch)

    # ---- archive ----------------------------------------------------------------
    def _archived_ids(self, cloud_pid: str, route: str) -> set[str]:
        """Ids of archived objects, from an `archived-*` list route."""
        return {r["id"] for r in self.c.get_all(f"projects/{cloud_pid}/{route}/") if r.get("id")}

    def _archived_item_ids(self, cloud_pid: str, fresh: bool = False) -> set[str]:
        """Archived work items of a project, read once and cached (the item routes 404)."""
        if fresh or cloud_pid not in self._archived_items:
            self._archived_items[cloud_pid] = self._archived_ids(cloud_pid, "archived-work-items")
        return self._archived_items[cloud_pid]

    def _item_archived(self, cloud_pid: str, cid: str) -> bool:
        try:
            return bool(self.c.get(f"projects/{cloud_pid}/work-items/{cid}/").get("archived_at"))
        except ApiError as exc:
            if exc.status != 404:
                raise
            return cid in self._archived_item_ids(cloud_pid, fresh=True)

    def _archive_once(self, post_path: str, is_archived: Callable[[], bool]) -> bool:
        """POST an archive. Return True if the object is archived afterwards.

        A 400 or 409 on an object that re-reads as archived counts as done (a crash after the
        POST but before State was saved); any other failure is raised.
        """
        try:
            self.c.post(post_path, {})
        except ApiError as exc:
            if exc.status in (400, 409) and is_archived():
                return False
            raise
        return True

    def _state_groups(self, cloud_pid: str) -> dict[str, str]:
        return {
            s["id"]: s.get("group") or ""
            for s in self.c.get_all(f"projects/{cloud_pid}/states/")
            if s.get("id")
        }

    def _phase_archive(self, projects) -> None:
        for ident, _ce_pid, cloud_pid in projects:
            groups: dict[str, str] | None = None
            for row in self._items(ident):
                ce_id = row["id"]
                cid = self.state.get("workitem", ce_id)
                if not row.get("archived_at") or not cid or self.state.get("archive", ce_id):
                    continue

                def archive(cid=cid, ce_id=ce_id, cloud_pid=cloud_pid):
                    nonlocal groups
                    if groups is None:
                        groups = self._state_groups(cloud_pid)
                    path = f"projects/{cloud_pid}/work-items/{cid}/"
                    try:
                        item = self.c.get(path)
                    except ApiError as exc:
                        # Cloud answers 404 for an archived item: adopt it from the archived list.
                        if exc.status == 404 and cid in self._archived_item_ids(cloud_pid):
                            self.state.put("archive", ce_id, cid)
                            self.res.count("archive.already")
                            return
                        raise
                    if item.get("archived_at"):
                        self.state.put("archive", ce_id, cid)
                        self.res.count("archive.already")
                        return
                    sid = item.get("state")
                    sid = sid.get("id") if isinstance(sid, dict) else sid
                    group = groups.get(sid or "", "")
                    if group not in ("completed", "cancelled"):
                        self.res.report(
                            "archive_not_done", f"{ident} {ce_id} state group {group or 'unknown'}"
                        )
                        return
                    done = self._archive_once(
                        f"{path}archive/",
                        lambda: self._item_archived(cloud_pid, cid),
                    )
                    self._archived_items.setdefault(cloud_pid, set()).add(cid)
                    self.state.put("archive", ce_id, cid)
                    self.res.count("archive.items" if done else "archive.already")

                self._guard("archive", ident, ce_id, archive)
            self._archive_group(ident, cloud_pid, "cycle", "cycles")
            self._archive_modules(ident, cloud_pid)

    def _archive_group(self, ident: str, cloud_pid: str, kind: str, snap_kind: str) -> None:
        archived: set[str] | None = None
        for row in self._read(ident, snap_kind):
            ce_id = row.get("id")
            cid = self.state.get(kind, ce_id) if ce_id else None
            if not row.get("archived_at") or not cid or self.state.get(f"{kind}_archive", ce_id):
                continue

            def archive(cid=cid, ce_id=ce_id):
                nonlocal archived
                route = f"archived-{snap_kind}"
                if archived is None:
                    archived = self._archived_ids(cloud_pid, route)
                done = cid not in archived and self._archive_once(
                    f"projects/{cloud_pid}/{snap_kind}/{cid}/archive/",
                    lambda: cid in self._archived_ids(cloud_pid, route),
                )
                self.state.put(f"{kind}_archive", ce_id, cid)
                self.res.count(f"archive.{snap_kind}" if done else "archive.already")

            self._guard("archive", ident, f"{kind} {ce_id}", archive)

    def _pending_modules(self, ident: str) -> dict[str, list[str]]:
        """Module id -> CE work item ids still to add (memberships beyond the first)."""
        rows = [r for r in self._read(ident, "modules") if r.get("id") and not r.get("error")]
        first: dict[str, str] = {}
        for r in rows:
            for w in r.get("issue_ids") or []:
                first.setdefault(w, r["id"])
        out: dict[str, list[str]] = {}
        for r in rows:
            out[r["id"]] = [
                w
                for w in r.get("issue_ids") or []
                if first[w] != r["id"]
                and self.state.get("workitem", w)
                and not self.state.get("module_member", f"{r['id']}/{w}")
            ]
        self._pending_archived_modules(ident, rows, out)
        return out

    def _pending_archived_modules(self, ident: str, rows: list[dict], out: dict) -> None:
        """Archived export rows join every module they name; the CSV carried only the first."""
        by_name: dict[str, str] = {}
        for r in rows:
            by_name.setdefault(_norm_name(r.get("name")), r["id"])
        for a in self._exported(ident):
            names = a.get("module_names") or ([a["module_name"]] if a.get("module_name") else [])
            for n, name in enumerate(names):
                mid = by_name.get(_norm_name(name))
                if mid is None:
                    self.res.report("archived_module_unmatched", f"{ident} {a['id']} {name}")
                elif (
                    n > 0
                    and self.state.get("workitem", a["id"])
                    and not self.state.get("module_member", f"{mid}/{a['id']}")
                    and a["id"] not in out[mid]
                ):
                    out[mid].append(a["id"])

    def _archive_modules(self, ident: str, cloud_pid: str) -> None:
        pending = self._pending_modules(ident)
        archived: set[str] | None = None
        for row in self._read(ident, "modules"):
            ce_id = row.get("id")
            cid = self.state.get("module", ce_id) if ce_id else None
            if not row.get("archived_at") or not cid or self.state.get("module_archive", ce_id):
                continue
            if pending.get(ce_id):
                self.res.report("module_archive_deferred", f"{ident} {row.get('name') or ce_id}")
                continue

            def archive(cid=cid, ce_id=ce_id):
                nonlocal archived
                if archived is None:
                    archived = self._archived_ids(cloud_pid, "archived-modules")
                done = cid not in archived and self._archive_once(
                    f"projects/{cloud_pid}/modules/{cid}/archive/",
                    lambda: cid in self._archived_ids(cloud_pid, "archived-modules"),
                )
                self.state.put("module_archive", ce_id, cid)
                self.res.count("archive.modules" if done else "archive.already")

            self._guard("archive", ident, f"module {ce_id}", archive)

    # ---- modules ----------------------------------------------------------------
    def _phase_modules(self, projects) -> None:
        for ident, _ce_pid, cloud_pid in projects:
            for mid, pending in self._pending_modules(ident).items():
                cm = self.state.get("module", mid)
                if not cm or not pending:
                    continue
                for i in range(0, len(pending), MODULE_BATCH):
                    batch = pending[i : i + MODULE_BATCH]
                    ids = [self.state.get("workitem", w) for w in batch]

                    def add(batch=batch, ids=ids, cm=cm, mid=mid, cloud_pid=cloud_pid):
                        self.c.post(
                            f"projects/{cloud_pid}/modules/{cm}/module-issues/", {"issues": ids}
                        )
                        for w, cid in zip(batch, ids, strict=True):
                            self.state.put("module_member", f"{mid}/{w}", cid)
                        self.res.count("modules.memberships", len(batch))

                    self._guard("modules", ident, f"module {mid}", add)
            self._archive_modules(ident, cloud_pid)

    # ---- comments ---------------------------------------------------------------
    def _entries(self, ident: str, kind: str) -> list[dict]:
        """Per-work-item entries from the API snapshot plus ones built from archived rows."""
        out = list(self._read(ident, kind))
        for r in self._exported(ident):
            a = r["id"]
            if kind == "comments" and r.get("comments"):
                items = [
                    {
                        "id": f"{a}#c{n}",
                        "comment_html": _plain_html(c["comment"]),
                        "created_at": c.get("created_at") or "",
                        "author_name": c.get("created_by") or "",
                    }
                    for n, c in enumerate(r["comments"])
                ]
                out.append({"issue_id": a, "items": items})
            elif kind == "links" and r.get("links"):
                items = [{"id": f"{a}#l{n}", "url": u} for n, u in enumerate(r["links"])]
                out.append({"issue_id": a, "items": items})
            elif kind == "relations" and r.get("relations"):
                rel = {k: [self._resolve(v) for v in vs] for k, vs in r["relations"].items()}
                out.append({"issue_id": a, "items": rel})
        return out

    def _per_issue(self, ident: str, kind: str):
        for entry in self._entries(ident, kind):
            ce_issue = entry.get("issue_id")
            if entry.get("error") or not isinstance(entry.get("items"), list):
                self.res.report(
                    f"{kind[:-1]}_entry_error",
                    f"{ident} {ce_issue} {entry.get('error', 'bad entry')}",
                )
                continue
            cid = self.state.get("workitem", ce_issue)
            if not cid:
                self.res.report(f"{kind}_item_unmatched", f"{ident} {ce_issue}")
                continue
            yield ce_issue, cid, entry["items"]

    def _phase_comments(self, projects) -> None:
        for ident, _ce_pid, cloud_pid in projects:
            for ce_issue, cid, items in self._per_issue(ident, "comments"):
                todo = sorted(
                    (c for c in items if c.get("id") and not self.state.get("comment", c["id"])),
                    key=lambda c: c.get("created_at") or "",
                )
                path = f"projects/{cloud_pid}/work-items/{cid}/comments/"
                if todo:
                    existing = self._existing(ident, ce_issue, path, "external_id")
                    if existing is None:
                        continue
                    for c in todo:
                        self._one_comment(ident, path, c, existing)
                for c in items:
                    if c.get("id") and self.state.get("comment_unresolved", c["id"]) is not None:
                        self._retry_comment(ident, path, c)

    def _existing(self, ident: str, ref: str, path: str, key: str) -> dict | None:
        out: dict = {}

        def load():
            for row in self.c.get_all(path):
                if row.get(key):
                    out[row[key]] = row.get("id")

        return out if self._guard("list", ident, ref, load) else None

    def _one_comment(self, ident: str, path: str, c: dict, existing: dict) -> None:
        ce_id = c["id"]
        if existing.get(ce_id):
            self.state.put("comment", ce_id, existing[ce_id])
            self.res.count("comments.adopted")
            return
        r = self._comment_rewrite(ident, c)
        body = {
            "comment_html": r.html,
            "access": "EXTERNAL" if c.get("access") == "EXTERNAL" else "INTERNAL",
            "external_source": EXTERNAL_SOURCE,
            "external_id": ce_id,
        }
        parent = self.state.get("comment", c["parent"]) if c.get("parent") else None
        if parent:
            body["parent"] = parent

        def post():
            row = self.c.post(path, body) or {}
            if not row.get("id"):
                raise ApiError("no id in create response")
            self.state.put("comment", ce_id, row["id"])
            self._track("comment_unresolved", ce_id, r)
            self.res.count("comments.created")

        self._guard("comments", ident, ce_id, post)

    def _comment_rewrite(self, ident: str, c: dict):
        author = c.get("author_name") or self._author(c.get("actor") or c.get("created_by"))
        name = htmllib.escape(author)
        prefix = f"<p><em>Originally by {name} on {htmllib.escape(c.get('created_at') or 'unknown time')} (CE)</em></p>"
        r = self._rewrite_r("comments", ident, c["id"], c.get("comment_html") or "")
        r.html = prefix + r.html
        return r

    def _retry_comment(self, ident: str, path: str, c: dict) -> None:
        """A created comment kept unmapped references: rewrite it again, PATCH only a new body."""
        ce_id, ccid = c["id"], self.state.get("comment", c["id"])
        if not ccid:
            return
        r = self._comment_rewrite(ident, c)
        if self.state.get("comment_unresolved", ce_id) == self._digest(r.html):
            return

        def patch():
            self.c.patch(f"{path}{ccid}/", {"comment_html": r.html})
            self._track("comment_unresolved", ce_id, r)
            self.res.count("comments.refreshed")

        self._guard("comments", ident, ce_id, patch)

    # ---- links ------------------------------------------------------------------
    def _phase_links(self, projects) -> None:
        for ident, _ce_pid, cloud_pid in projects:
            for ce_issue, cid, items in self._per_issue(ident, "links"):
                todo = [
                    x
                    for x in items
                    if x.get("id") and x.get("url") and not self.state.get("link", x["id"])
                ]
                if not todo:
                    continue
                path = f"projects/{cloud_pid}/work-items/{cid}/links/"
                existing = self._existing(ident, ce_issue, path, "url")
                if existing is None:
                    continue
                for ln in todo:
                    self._one_link(ident, path, ln, existing)

    def _one_link(self, ident: str, path: str, ln: dict, existing: dict) -> None:
        if existing.get(ln["url"]):
            self.state.put("link", ln["id"], existing[ln["url"]])
            self.res.count("links.adopted")
            return
        body = {"url": ln["url"]}
        if ln.get("title"):
            body["title"] = ln["title"]

        def post():
            row = self.c.post(path, body) or {}
            if not row.get("id"):
                raise ApiError("no id in create response")
            self.state.put("link", ln["id"], row["id"])
            self.res.count("links.created")

        self._guard("links", ident, ln["id"], post)

    # ---- relations --------------------------------------------------------------
    def _phase_relations(self, projects) -> None:
        # Every mapped project is indexed, so a relation may cross into one not selected.
        known = self.snap.manifest.get("projects") or {}
        owner: dict[str, tuple[str, str]] = {}
        for ident, meta in known.items():
            cloud_pid = self.state.get("project", meta["id"])
            if cloud_pid:
                for r in self._items(ident):
                    owner[r["id"]] = (ident, cloud_pid)
        wanted: dict[tuple[str, str, str], str] = {}
        for ident, _ce_pid, _cloud_pid in projects:
            for entry in self._entries(ident, "relations"):
                a = entry.get("issue_id")
                items = entry.get("items")
                if entry.get("error") or not isinstance(items, dict):
                    self.res.report(
                        "relation_entry_error", f"{ident} {a} {entry.get('error', 'bad entry')}"
                    )
                    continue
                for kind, refs in items.items():
                    for ref in refs or []:
                        b = _ref_id(ref)
                        if kind not in RELATION_CANON:
                            self.res.report("relation_unmappable_kind", f"{ident} {a} {kind} {b}")
                        elif b:
                            wanted[canonical_relation(kind, a, b)] = ident
        by_source: dict[tuple[str, str], list[str]] = {}
        for (kind, x, y), ident in sorted(wanted.items()):
            if self.state.get("relation", f"{kind}:{x}:{y}"):
                continue
            missing = [i for i in (x, y) if not self.state.get("workitem", i) or i not in owner]
            if missing:
                for i in missing:
                    self.res.report("relation_unmapped_item", f"{ident} {i} in {kind} {x} {y}")
                continue
            by_source.setdefault((x, kind), []).append(y)
        cache: dict[str, dict] = {}
        for (x, kind), targets in by_source.items():
            ident, cloud_pid = owner[x]
            cx = self.state.get("workitem", x)
            path = f"projects/{cloud_pid}/work-items/{cx}/relations/"
            self._relate(ident, path, cache, x, cx, kind, targets)

    def _relate(self, ident, path, cache, x, cx, kind, targets) -> None:
        def run():
            if cx not in cache:
                data = self.c.get(path)
                cache[cx] = data if isinstance(data, dict) else {}
            have = {_ref_id(e) for e in cache[cx].get(kind) or []}
            fresh = []
            for y in targets:
                cy = self.state.get("workitem", y)
                if cy in have:
                    self.state.put("relation", f"{kind}:{x}:{y}", cx)
                    self.res.count("relations.existing")
                else:
                    fresh.append((y, cy))
            if not fresh:
                return
            self.c.post(path, {"relation_type": kind, "issues": [cy for _y, cy in fresh]})
            for y, _cy in fresh:
                self.state.put("relation", f"{kind}:{x}:{y}", cx)
            self.res.count("relations.created", len(fresh))

        self._guard("relations", ident, f"{kind} {x}", run)

    # ---- pages ------------------------------------------------------------------
    def _ordered_pages(self, ident: str) -> list[dict]:
        rows = []
        for p in self._read(ident, "pages"):
            if p.get("error") or not p.get("name") and not p.get("description_html"):
                self.res.report(
                    "page_unreadable", f"{ident} {p.get('id')} {p.get('error', 'empty')}"
                )
            else:
                rows.append(p)
        by_id = {p["id"]: p for p in rows}
        out: list[dict] = []
        done: set[str] = set()
        active: set[str] = set()

        def visit(p: dict) -> None:
            if p["id"] in done:
                return
            active.add(p["id"])
            parent = p.get("parent")
            if parent in by_id:
                if parent in active:
                    self.res.report("page_parent_cycle", f"{ident} {p['id']} <-> {parent}")
                else:
                    visit(by_id[parent])
            done.add(p["id"])
            active.discard(p["id"])
            out.append(p)

        for p in rows:
            visit(p)
        return out

    def _phase_pages(self, projects) -> None:
        # Create all Pages first, then refresh links between them (a locked or archived Page
        # refuses edits), then archive.
        for ident, _ce_pid, cloud_pid in projects:
            path = f"projects/{cloud_pid}/pages/"
            existing: dict | None = None
            for p in self._ordered_pages(ident):
                if self.state.get("page", p["id"]):
                    continue
                if existing is None:
                    existing = self._existing(ident, "pages", path, "external_id")
                if existing is None:
                    self.res.report("page_create_skipped", f"{ident} {p['id']} page list failed")
                    continue
                self._one_page(ident, path, p, existing)
        for ident, _ce_pid, cloud_pid in projects:
            self._refresh_pages(ident, f"projects/{cloud_pid}/pages/")
        for ident, _ce_pid, cloud_pid in projects:
            path = f"projects/{cloud_pid}/pages/"
            for p in self._ordered_pages(ident):
                ce_id, cid = p["id"], self.state.get("page", p["id"])
                if cid and p.get("archived_at") and not self.state.get("page_archive", ce_id):
                    self._guard(
                        "pages", ident, ce_id, lambda c=cid, e=ce_id: self._archive_page(path, c, e)
                    )
        self._refresh_page_links(projects)

    def _archive_page(self, path: str, cid: str, ce_id: str) -> None:
        obj = f"{path}{cid}/"
        if self.c.get(obj).get("archived_at"):
            done = False
        else:
            done = self._archive_once(
                f"{obj}archive/", lambda: bool(self.c.get(obj).get("archived_at"))
            )
        self.state.put("page_archive", ce_id, cid)
        self.res.count("pages.archived" if done else "archive.already")

    def _refresh_pages(self, ident: str, path: str) -> None:
        """Re-rewrite Page bodies with the complete page map; PUT only a body that changed."""
        for p in self._ordered_pages(ident):
            ce_id, cid = p["id"], self.state.get("page", p["id"])
            raw = p.get("description_html") or ""
            pending = self.state.get("page_unresolved", ce_id)
            if not cid or (
                pending is None and ("/pages/" not in raw or self.state.get("page_refresh", ce_id))
            ):
                continue
            r = rewrite_html(raw, self.ctx)
            for u in r.unmapped_links:
                if u.startswith("page:"):
                    self.res.report("page_link_unresolved", f"{ident} {ce_id} {u}")
            if pending is not None and pending == self._digest(r.html):
                continue  # still unresolved, same body: nothing new to write
            if r.html == self._page_bodies.get(ce_id):
                self.state.put("page_refresh", ce_id, cid)
                self._track("page_unresolved", ce_id, r, pages=True)
                continue
            if p.get("is_locked"):
                self.res.report("page_locked_not_refreshed", f"{ident} {ce_id}")
                continue

            def put(cid=cid, body=r.html, ce_id=ce_id, r=r):
                self.c.put(f"{path}{cid}/", {"description_html": body})
                self.state.put("page_refresh", ce_id, cid)
                self._track("page_unresolved", ce_id, r, pages=True)
                self.res.count("pages.refreshed")

            self._guard("pages", ident, ce_id, put)

    def _one_page(self, ident: str, path: str, p: dict, existing: dict) -> None:
        ce_id = p["id"]
        if existing.get(ce_id):
            self.state.put("page", ce_id, existing[ce_id])
            self.res.count("pages.adopted")
            return
        pr = self._rewrite_r("pages", ident, ce_id, p.get("description_html") or "<p></p>")
        html_body = pr.html
        body: dict = {
            "name": p.get("name") or "Untitled",
            "description_html": html_body,
            "external_source": EXTERNAL_SOURCE,
            "external_id": ce_id,
        }
        if isinstance(p.get("access"), int) and not isinstance(p.get("access"), bool):
            body["access"] = p["access"]
        if p.get("is_locked"):
            body["is_locked"] = True
        if p.get("parent"):
            parent = self.state.get("page", p["parent"])
            if parent:
                body["parent_id"] = parent
            else:
                self.res.report("page_parent_missing", f"{ident} {p.get('name')} -> {p['parent']}")

        def post():
            row = self.c.post(path, body) or {}
            if not row.get("id"):
                raise ApiError("no id in create response")
            self.state.put("page", ce_id, row["id"])
            self._page_bodies[ce_id] = html_body
            self._track("page_unresolved", ce_id, pr)
            self.res.count("pages.created")

        self._guard("pages", ident, ce_id, post)

    def _refresh_page_links(self, projects) -> None:
        """Descriptions were rewritten before any Page existed; redo those that link to Pages."""
        for ident, _ce_pid, cloud_pid in projects:
            for row in self._items(ident):
                ce_id, cid = row["id"], self.state.get("workitem", row["id"])
                raw = row.get("description_html") or ""
                if (
                    not cid
                    or "/pages/" not in raw
                    or not self.state.get("description", ce_id)
                    or self.state.get("desc_pagelinks", ce_id)
                ):
                    continue
                r = rewrite_html(raw, self.ctx)
                if any(u.startswith("page:") for u in r.unmapped_links):
                    continue

                def patch(cid=cid, body=r.html, ce_id=ce_id, cloud_pid=cloud_pid):
                    self.c.patch(
                        f"projects/{cloud_pid}/work-items/{cid}/", {"description_html": body}
                    )
                    self.state.put("desc_pagelinks", ce_id, cid)
                    self._track("description_unresolved", ce_id, r, pages=True)
                    self.res.count("pages.description_refreshed")

                self._guard("pages", ident, ce_id, patch)
