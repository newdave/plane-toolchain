"""Export CE (read-only) into a local snapshot. Resumable per project and kind.

Routes are CE v1.5.1 `plane/api/urls/*.py` (GET only); Pages use this repo's CE extension
(`projects/<id>/ce-pages/`, see `pages_backend.py`).
"""

from __future__ import annotations

from collections.abc import Callable

from plane_toolchain.migrate.http import ApiError, ReadClient
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot, now_iso

PARTIAL_EVERY = 25
# "structure" is what setup needs (quick); "details" is the per-item bulk (slow at 60 rpm).
STAGES = ("structure", "details")
STRUCTURE_KINDS = ("project", "states", "labels", "members", "cycles", "modules")
DETAIL_KINDS = ("work_items", "archived_work_items", "comments", "links", "relations", "pages")


class ExportError(RuntimeError):
    pass


def _is_404(exc: ApiError) -> bool:
    return exc.status == 404


class Exporter:
    def __init__(self, client: ReadClient, snap: Snapshot, log: Callable[[str], None] = print):
        self.c = client
        self.snap = snap
        self.log = log
        self.skipped = 0

    def _kind(self, scope: str, kind: str, fetch: Callable[[], object], *, optional: bool = False):
        """Run fetch() for an unfinished kind and store it.

        fetch returns a list, or (list, extra) where extra is merged into the manifest entry.
        A 404 on the kind's top-level request is recorded as unavailable when optional."""
        if self.snap.is_complete(scope, kind):
            self.skipped += 1
            self.log(f"skip {scope}/{kind} (complete)")
            return
        try:
            result = fetch()
        except ApiError as exc:
            if not (optional and _is_404(exc)):
                raise
            reason = "CE route not available (404)"
            self.log(f"unavailable {scope}/{kind}: {reason}")
            self.snap.write(scope, kind, {"unavailable": reason}, count=0, unavailable=reason)
            return
        data, extra = result if isinstance(result, tuple) else (result, None)
        self.snap.write(scope, kind, data, count=len(data), extra=extra)
        self.snap.drop_partial(scope, kind)
        self.log(f"exported {scope}/{kind}: {len(data)}")

    def run(self, only_project: str | None = None, stage: str | None = None) -> dict:
        """Export every project's structure first, then item details.

        stage "structure" stops after the kinds setup needs; "details" fetches the rest."""
        if stage not in (None, *STAGES):
            raise ValueError(f"unknown export stage {stage!r}; use one of {', '.join(STAGES)}")
        m = self.snap.manifest
        if not m.get("started_at"):
            m["started_at"] = now_iso()
        m["finished_at"] = None
        self.snap.save_manifest()
        self._kind(WORKSPACE, "members", lambda: self.c.get_all("members/"))
        projects = self.c.get_all("projects/", {"include_archived": "true"})
        wanted = [p for p in projects if only_project in (None, p.get("identifier"))]
        if only_project and not wanted:
            raise ExportError(f"project {only_project!r} not found")
        for p in wanted:
            m["projects"][p["identifier"]] = {"id": p["id"], "name": p.get("name", "")}
        self.snap.save_manifest()
        for want in STAGES:
            if stage in (None, want):
                for p in wanted:
                    self.project(p["identifier"], p["id"], want)
        m["finished_at"] = now_iso()
        self.snap.save_manifest()
        return {
            "projects": [p["identifier"] for p in wanted],
            "unavailable": self.snap.unavailable(),
            "partial_unavailable": self.snap.partial_unavailable(),
            "skipped_kinds": self.skipped,
        }

    def project(self, ident: str, pid: str, stage: str | None = None) -> None:
        c, base = self.c, f"projects/{pid}/"
        k = lambda kind, fetch, optional=False: self._kind(ident, kind, fetch, optional=optional)  # noqa: E731
        self.log(f"project {ident}" + (f" ({stage})" if stage else ""))
        if stage in (None, "structure"):
            k("project", lambda: [c.get(base)])
            k("states", lambda: c.get_all(base + "states/"))
            k("labels", lambda: c.get_all(base + "labels/"))
            k("members", lambda: c.get_all(base + "members/"))
            k(
                "cycles",
                lambda: self._groups(base, "cycles", "cycle-issues", "archived-cycles"),
                True,
            )
            k(
                "modules",
                lambda: self._groups(base, "modules", "module-issues", "archived-modules"),
                True,
            )
        if stage in (None, "details"):
            k("work_items", lambda: c.get_all(base + "work-items/"))
            # CE v1.5.1 does not route archived work items for API keys (docs/mcp-support.md), so
            # this is expected to be recorded as unavailable on a real CE.
            k("archived_work_items", lambda: c.get_all(base + "archived-work-items/"), True)
            k("comments", lambda: self._per_item(ident, base, "comments"))
            k("links", lambda: self._per_item(ident, base, "links"))
            k("relations", lambda: self._per_item(ident, base, "relations", paged=False))
            k("pages", lambda: self._pages(base), True)

    def _item_ids(self, ident: str) -> list[str]:
        ids = []
        for kind in ("work_items", "archived_work_items"):
            data = self.snap.read(ident, kind)
            if isinstance(data, list):
                ids += [w["id"] for w in data]
        return ids

    def _per_item(self, ident: str, base: str, what: str, *, paged: bool = True) -> list:
        """One entry per work item: {"issue_id", "items"} (relations: the grouped dict).

        A 404 for one item is recorded as {"issue_id", "error": "404"}. Progress is saved to
        <kind>.partial.json every PARTIAL_EVERY items and on interruption; a rerun skips
        the issue ids already fetched."""
        done = self.snap.read_partial(ident, what)
        fetched = 0
        try:
            for iid in self._item_ids(ident):
                if iid in done:
                    continue
                path = f"{base}work-items/{iid}/{what}/"
                try:
                    items = self.c.get_all(path) if paged else self.c.get(path)
                    done[iid] = {"issue_id": iid, "items": items}
                except ApiError as exc:
                    if not _is_404(exc):
                        raise
                    done[iid] = {"issue_id": iid, "error": "404"}
                fetched += 1
                if fetched % PARTIAL_EVERY == 0:
                    self.snap.write_partial(ident, what, done)
        finally:
            if fetched:
                self.snap.write_partial(ident, what, done)
        return [done[iid] for iid in self._item_ids(ident)]

    def _groups(self, base: str, kind: str, items: str, archived: str) -> tuple[list, dict]:
        """Cycles or modules, active then archived, each with its work item ids.

        A 404 on the archived list is returned as partial_unavailable; a 404 on one row's item
        list is recorded on that row as "error"."""
        out: list = []
        seen: set[str] = set()
        partial: list[str] = []
        for path, is_archived in ((f"{base}{kind}/", False), (f"{base}{archived}/", True)):
            try:
                rows = self.c.get_all(path)
            except ApiError as exc:
                if not (is_archived and _is_404(exc)):
                    raise
                reason = f"{archived}/ not available (404): archived {kind} not exported"
                self.log(f"unavailable {path}")
                partial.append(reason)
                continue
            for row in rows:
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                try:
                    members = self.c.get_all(f"{base}{kind}/{row['id']}/{items}/")
                except ApiError as exc:
                    if not _is_404(exc):
                        raise
                    out.append({**row, "issue_ids": [], "error": "404"})
                    continue
                out.append({**row, "issue_ids": [w["id"] for w in members]})
        return out, ({"partial_unavailable": partial} if partial else {})

    def _pages(self, base: str) -> list:
        return [
            self.c.get(f"{base}ce-pages/{row['id']}/") for row in self.c.get_all(f"{base}ce-pages/")
        ]
