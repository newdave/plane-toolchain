"""Export CE (read-only) into a local snapshot. Resumable per project and kind.

Routes are CE v1.5.1 `plane/api/urls/*.py` (GET only); Pages use this repo's CE extension
(`projects/<id>/ce-pages/`, see `pages_backend.py`).
"""

from __future__ import annotations

from collections.abc import Callable

from plane_toolchain.migrate.http import ApiError, ReadClient
from plane_toolchain.migrate.snapshot import WORKSPACE, Snapshot, now_iso


class ExportError(RuntimeError):
    pass


def _is_404(exc: ApiError) -> bool:
    return "failed (404)" in str(exc)


class Exporter:
    def __init__(self, client: ReadClient, snap: Snapshot, log: Callable[[str], None] = print):
        self.c = client
        self.snap = snap
        self.log = log
        self.skipped = 0

    def _kind(self, scope: str, kind: str, fetch: Callable[[], list], *, optional: bool = False):
        """Run fetch() for an unfinished kind and store it. An optional 404 is recorded."""
        if self.snap.is_complete(scope, kind):
            self.skipped += 1
            self.log(f"skip {scope}/{kind} (complete)")
            return
        try:
            data = fetch()
        except ApiError as exc:
            if not (optional and _is_404(exc)):
                raise
            reason = f"CE route not available (404): {exc}"
            self.log(f"unavailable {scope}/{kind}: {reason}")
            self.snap.write(scope, kind, {"unavailable": reason}, count=0, unavailable=reason)
            return
        self.snap.write(scope, kind, data, count=len(data))
        self.log(f"exported {scope}/{kind}: {len(data)}")

    def run(self, only_project: str | None = None) -> dict:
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
        for p in wanted:
            self.project(p["identifier"], p["id"])
        m["finished_at"] = now_iso()
        self.snap.save_manifest()
        return {
            "projects": [p["identifier"] for p in wanted],
            "unavailable": self.snap.unavailable(),
            "skipped_kinds": self.skipped,
        }

    def project(self, ident: str, pid: str) -> None:
        c, base = self.c, f"projects/{pid}/"

        def k(kind: str, fetch: Callable[[], list], optional: bool = False):
            self._kind(ident, kind, fetch, optional=optional)

        self.log(f"project {ident}")
        k("project", lambda: [c.get(base)])
        k("states", lambda: c.get_all(base + "states/"))
        k("labels", lambda: c.get_all(base + "labels/"))
        k("members", lambda: c.get_all(base + "members/"))
        k("work_items", lambda: c.get_all(base + "work-items/"))
        # CE v1.5.1 does not route archived work items for API keys (docs/mcp-support.md), so
        # this is expected to be recorded as unavailable on a real CE.
        k("archived_work_items", lambda: c.get_all(base + "archived-work-items/"), True)
        k("comments", lambda: self._per_item(ident, base, "comments"))
        k("links", lambda: self._per_item(ident, base, "links"))
        k("relations", lambda: self._per_item(ident, base, "relations", paged=False), True)
        k("cycles", lambda: self._groups(base, "cycles", "cycle-issues", "archived-cycles"), True)
        k(
            "modules",
            lambda: self._groups(base, "modules", "module-issues", "archived-modules"),
            True,
        )
        k("pages", lambda: self._pages(base), True)

    def _item_ids(self, ident: str) -> list[str]:
        ids: list[str] = []
        for kind in ("work_items", "archived_work_items"):
            data = self.snap.read(ident, kind)
            if isinstance(data, list):
                ids += [w["id"] for w in data]
        return ids

    def _per_item(self, ident: str, base: str, what: str, *, paged: bool = True) -> list:
        """One entry per work item: {"issue_id", "items"} (relations: the grouped dict)."""
        out = []
        for iid in self._item_ids(ident):
            path = f"{base}work-items/{iid}/{what}/"
            out.append(
                {"issue_id": iid, "items": self.c.get_all(path) if paged else self.c.get(path)}
            )
        return out

    def _groups(self, base: str, kind: str, items: str, archived: str) -> list:
        """Cycles or modules, active then archived, each with its work item ids."""
        out: list = []
        seen: set[str] = set()
        for path, optional in ((f"{base}{kind}/", False), (f"{base}{archived}/", True)):
            try:
                rows = self.c.get_all(path)
            except ApiError as exc:
                if not (optional and _is_404(exc)):
                    raise
                self.log(f"unavailable {path}")
                continue
            for row in rows:
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                members = self.c.get_all(f"{base}{kind}/{row['id']}/{items}/")
                out.append({**row, "issue_ids": [w["id"] for w in members]})
        return out

    def _pages(self, base: str) -> list:
        return [
            self.c.get(f"{base}ce-pages/{row['id']}/") for row in self.c.get_all(f"{base}ce-pages/")
        ]
