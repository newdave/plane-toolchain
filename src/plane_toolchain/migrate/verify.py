"""Verify: compare Cloud with the CE snapshot after backfill and write the migration report.

Read-only: every call is a GET. Work items are compared one by one (name, state, labels,
assignees, priority, dates, parent, archive state, description digest, comment, link and
relation counts, cycle and module membership), then Pages. Mismatches carry a field kind and a
generic detail; they never carry content, only ids and counts.

Tolerances: dates compare the first ten characters; descriptions and Page bodies compare a
digest of the text with tags removed and whitespace collapsed (Cloud may re-serialise HTML);
people and labels without a Cloud mapping are skips, not mismatches; extra Cloud comments from
other sources, extra links and extra relations are ignored. Anything else that differs fails.
"""

from __future__ import annotations

import hashlib
import html as htmllib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from plane_toolchain.migrate.backfill import (
    FATAL_STATUS,
    RELATION_CANON,
    Backfill,
    BackfillError,
    _norm_name,
    _ref_id,
    canonical_relation,
)
from plane_toolchain.migrate.http import ApiError, WriteClient
from plane_toolchain.migrate.rewrite import RewriteContext, rewrite_html
from plane_toolchain.migrate.setup import EXTERNAL_SOURCE
from plane_toolchain.migrate.snapshot import Snapshot, write_private_json, write_private_text
from plane_toolchain.migrate.state import State

_TAG = re.compile(r"<[^>]*>")

LOSSES = (
    "Work item identifiers (PROJ-n): Cloud numbers afresh; see the identifier map.",
    "Attachments.",
    "Embedded images (replaced by a placeholder in the description).",
    "Estimates.",
    "Views.",
    "Intake.",
    "Activity history.",
    "Reactions.",
    "Subscribers.",
    "People without a Cloud account: dropped from assignees and created-by.",
    "Comment authors and times: kept as a line of text in each comment, not as metadata.",
)


class VerifyError(RuntimeError):
    """Verify cannot proceed. Messages name commands and identifiers, never values."""


@dataclass
class Mismatch:
    project: str
    ref: str
    kind: str
    detail: str


@dataclass
class Skip:
    project: str
    ref: str
    reason: str


@dataclass
class VerifyResult:
    counts: dict[str, int] = field(default_factory=dict)
    by_project: dict[str, dict[str, int]] = field(default_factory=dict)
    mismatches: list[Mismatch] = field(default_factory=list)
    skips: list[Skip] = field(default_factory=list)
    idmap: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.mismatches

    def count(self, project: str, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n
        proj = self.by_project.setdefault(project, {})
        proj[key] = proj.get(key, 0) + n


def _digest(markup) -> str:
    text = htmllib.unescape(_TAG.sub("", markup or ""))
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:12]


def _day(value) -> str | None:
    return str(value)[:10] if value else None


def _priority(value) -> str:
    return str(value or "none").lower()


def _ids(entries) -> set[str]:
    return {i for i in (_ref_id(e) for e in entries or []) if i}


def _member_id(row) -> str | None:
    """The work item id in a cycle-issues or module-issues row."""
    inner = row.get("issue")
    if isinstance(inner, dict):
        return inner.get("id")
    return inner or row.get("id")


class Verify:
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
        self.bf = Backfill(client, snap, state, ctx, log=lambda _m: None)
        self.res = VerifyResult()
        self._host = urlsplit(ctx.ce_url).netloc.lower()
        self._members: dict[tuple[str, str], set[str] | None] = {}

    # ---- plumbing -----------------------------------------------------------------
    def _try(self, fn: Callable):
        """(True, value), or (False, status) on a non-fatal API failure; 401/403 raise."""
        try:
            return True, fn()
        except ApiError as exc:
            if exc.status in FATAL_STATUS:
                raise
            return False, exc.status

    def _bad(self, ident: str, ref: str, kind: str, detail: str) -> None:
        self.res.mismatches.append(Mismatch(ident, ref, kind, detail))
        self.res.count(ident, f"mismatch.{kind}")

    def _skip(self, ident: str, ref: str, reason: str) -> None:
        self.res.skips.append(Skip(ident, ref, reason))
        self.res.count(ident, "skips")

    def _flags(self, ident: str, ref: str, markup) -> None:
        low = (markup or "").lower()
        if self._host and self._host in low:
            self._bad(ident, ref, "ce_host", "Cloud HTML still points at the CE host")
        if "[ce:" in low:
            self._bad(ident, ref, "ce_marker", "Cloud HTML still holds a [ce:] marker")

    # ---- run ----------------------------------------------------------------------
    def run(self, only_project: str | None = None) -> VerifyResult:
        try:
            projects = self.bf._projects(only_project)
        except BackfillError as exc:
            raise VerifyError(str(exc)) from exc
        self.res = VerifyResult()
        self._members = {}
        self._seen = {}
        for ident, _ce_pid, cloud_pid in projects:
            self.log(f"verify {ident}")
            self.res.idmap[ident] = {}
            self._project(ident, cloud_pid)
        return self.res

    # ---- one project --------------------------------------------------------------
    def _project(self, ident: str, cloud_pid: str) -> None:
        rows = self.bf._items(ident)
        refs = {r["id"]: self._ref(ident, r) for r in rows}
        cycles = [r for r in self.bf._read(ident, "cycles") if r.get("id") and not r.get("error")]
        modules = [r for r in self.bf._read(ident, "modules") if r.get("id") and not r.get("error")]
        comments = self._expected(ident, "comments")
        links = self._expected(ident, "links")
        self._seen = {}
        # Cloud answers 404 for an archived item on every item route: read those from the list.
        self._arch = self._try(lambda: self.c.get_all(f"projects/{cloud_pid}/archived-work-items"))
        self._arch_rows = (
            {r["id"]: r for r in self._arch[1] if r.get("id")} if self._arch[0] else {}
        )
        for row in rows:
            self._item(ident, cloud_pid, row, refs[row["id"]], cycles, modules, comments, links)
        self._totals(ident, cloud_pid, rows)
        self._relations(ident, cloud_pid, rows, refs)
        self._pages(ident, cloud_pid)

    def _totals(self, ident: str, cloud_pid: str, rows: list[dict]) -> None:
        """Cloud active and archived totals against CE; Cloud items outside the mapping.

        Cloud items are the project list, the `archived-work-items` list and every mapped item
        read by retrieve. If the archived route answers 404, archived totals come only from the
        mapped items and a skip says so.
        """
        ok, listed = self._try(lambda: self.c.get_all(f"projects/{cloud_pid}/work-items/"))
        if not ok:
            self._bad(ident, "-", "count", f"Cloud work item list unreadable (HTTP {listed})")
            return
        cloud = dict(self._seen)
        for r in listed:
            if r.get("id"):
                cloud.setdefault(r["id"], r)
        ok, arch = self._arch
        if ok:
            for r in arch:
                if r.get("id"):
                    cloud[r["id"]] = {
                        **cloud.get(r["id"], r),
                        "archived_at": r.get("archived_at") or "archived",
                    }
        elif arch == 404:
            self._skip(
                ident,
                "-",
                "archived-work-items route not found; archived totals came only from mapped items",
            )
        else:
            self._bad(ident, "-", "count", f"Cloud archived list unreadable (HTTP {arch})")
        mapped = set(self.state.items("workitem").values())
        for cid in sorted(set(cloud) - mapped):
            self._bad(ident, cid, "unmapped_cloud_item", "Cloud item is not in the mapping")
        want_archived = sum(1 for r in rows if r.get("archived_at"))
        want_active = len(rows) - want_archived
        got_archived = sum(1 for r in cloud.values() if r.get("archived_at"))
        got_active = len(cloud) - got_archived
        for key, want, got in (
            ("active", want_active, got_active),
            ("archived", want_archived, got_archived),
        ):
            self.res.count(ident, f"cloud_items.{key}.expected", want)
            self.res.count(ident, f"cloud_items.{key}.found", got)
            if want != got:
                self._bad(ident, "-", "count", f"{key} items: CE {want}, Cloud {got}")

    @staticmethod
    def _ref(ident: str, row: dict) -> str:
        seq = row.get("sequence_id")
        return f"{ident}-{seq}" if isinstance(seq, int) else str(row["id"])

    def _expected(self, ident: str, kind: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for entry in self.bf._entries(ident, kind):
            items = entry.get("items")
            if entry.get("error") or not isinstance(items, list) or not entry.get("issue_id"):
                continue
            out[entry["issue_id"]] = out.get(entry["issue_id"], 0) + len(items)
        return out

    # ---- work items ---------------------------------------------------------------
    def _item(self, ident, cloud_pid, row, ref, cycles, modules, comments, links) -> None:
        ce_id = row["id"]
        cid = self.state.get("workitem", ce_id)
        if not cid:
            self._bad(ident, ref, "missing", "no Cloud match; run backfill --phase match")
            return
        path = f"projects/{cloud_pid}/work-items/{cid}/"
        ok, cloud = self._try(lambda: self.c.get(path))
        from_list = False
        if not ok and cloud == 404 and cid in self._arch_rows:
            ok, cloud, from_list = True, {**self._arch_rows[cid]}, True
            cloud["archived_at"] = cloud.get("archived_at") or "archived"
        if not ok or not isinstance(cloud, dict):
            self._bad(ident, ref, "missing", f"Cloud item unreadable (HTTP {cloud})")
            return
        self._seen[cid] = cloud
        self.res.count(ident, "items.checked")
        if row.get("archived_at"):
            self.res.count(ident, "items.archived")
        seq = cloud.get("sequence_id")
        if isinstance(seq, int):
            self.res.idmap[ident][ref] = f"{ident}-{seq}"
        self._fields(ident, ref, row, cloud)
        desc = cloud.get("description_html") or ""
        want = rewrite_html(self.bf._description_html(row), self.ctx).html
        if _digest(desc) != _digest(want):
            self._bad(ident, ref, "description", f"digest {_digest(desc)} != {_digest(want)}")
        self._flags(ident, ref, desc)
        if from_list:
            if comments.get(ce_id) or links.get(ce_id):
                self._skip(ident, ref, "archived item: comments and links routes not readable")
        else:
            self._children(ident, cloud_pid, ref, ce_id, cid, comments, links)
        self._membership(ident, cloud_pid, ref, row, cid, cycles, modules)

    def _fields(self, ident: str, ref: str, row: dict, cloud: dict) -> None:
        if (cloud.get("name") or "").strip() != (row.get("name") or "").strip():
            self._bad(ident, ref, "name", "name differs")
        if _priority(cloud.get("priority")) != _priority(row.get("priority")):
            self._bad(ident, ref, "priority", "priority differs")
        for key in ("start_date", "target_date"):
            if _day(cloud.get(key)) != _day(row.get(key)):
                self._bad(ident, ref, key, f"{key} differs")
        if bool(cloud.get("archived_at")) != bool(row.get("archived_at")):
            self._bad(ident, ref, "archive", "archive state differs")
        self._state(ident, ref, row, cloud)
        self._set(ident, ref, "labels", row.get("labels"), "label", cloud, ("labels", "label_ids"))
        self._set(
            ident,
            ref,
            "assignees",
            row.get("assignees"),
            "member",
            cloud,
            ("assignees", "assignee_ids"),
        )
        self._parent(ident, ref, row, cloud)

    def _state(self, ident: str, ref: str, row: dict, cloud: dict) -> None:
        if not row.get("state"):
            return
        want = self.state.get("state", row["state"])
        if not want:
            self._skip(ident, ref, "state has no Cloud mapping")
        elif _ref_id(cloud.get("state")) != want:
            self._bad(ident, ref, "state", "state differs")

    def _set(self, ident, ref, kind, ce_ids, state_kind, cloud, keys) -> None:
        want: set[str] = set()
        for i in ce_ids or []:
            mapped = self.state.get(state_kind, i)
            if mapped:
                want.add(mapped)
            else:
                what = "assignee" if state_kind == "member" else "label"
                self._skip(ident, ref, f"{what} has no Cloud mapping")
        have: set[str] = set()
        for key in keys:
            have |= _ids(cloud.get(key))
        if want != have:
            self._bad(ident, ref, kind, f"{kind} differ (expected {len(want)}, found {len(have)})")

    def _parent(self, ident: str, ref: str, row: dict, cloud: dict) -> None:
        want = None
        if row.get("parent"):
            want = self.state.get("workitem", self.bf._resolve(row["parent"]) or "")
            if not want:
                self._bad(ident, ref, "parent", "CE parent has no Cloud match")
                return
        have = _ref_id(cloud.get("parent")) if cloud.get("parent") else None
        if have != want:
            self._bad(ident, ref, "parent", "parent differs")

    def _children(self, ident, cloud_pid, ref, ce_id, cid, comments, links) -> None:
        base = f"projects/{cloud_pid}/work-items/{cid}/"
        want = comments.get(ce_id, 0)
        if want:
            ok, rows = self._try(lambda: self.c.get_all(f"{base}comments/"))
            if ok:
                mine = [r for r in rows if r.get("external_source") == EXTERNAL_SOURCE]
                self.res.count(ident, "comments.expected", want)
                self.res.count(ident, "comments.found", min(len(mine), want))
                if len(mine) != want:
                    self._bad(
                        ident, ref, "comments", f"comments: expected {want}, found {len(mine)}"
                    )
                for r in rows:
                    self._flags(ident, f"{ref} comment", r.get("comment_html"))
            else:
                self._bad(ident, ref, "comments", f"comments unreadable (HTTP {rows})")
        want = links.get(ce_id, 0)
        if want:
            ok, rows = self._try(lambda: self.c.get_all(f"{base}links/"))
            if ok:
                self.res.count(ident, "links.expected", want)
                self.res.count(ident, "links.found", min(len(rows), want))
                if len(rows) < want:
                    self._bad(ident, ref, "links", f"links: expected {want}, found {len(rows)}")
            else:
                self._bad(ident, ref, "links", f"links unreadable (HTTP {rows})")

    # ---- cycles and modules -------------------------------------------------------
    def _members_of(self, ident, cloud_pid, route, cloud_id) -> set[str] | None:
        key = (route, cloud_id)
        if key not in self._members:
            kind = "cycle-issues" if route == "cycles" else "module-issues"
            ok, rows = self._try(
                lambda: self.c.get_all(f"projects/{cloud_pid}/{route}/{cloud_id}/{kind}/")
            )
            self._members[key] = {_member_id(r) for r in rows} if ok else None
        return self._members[key]

    def _membership(self, ident, cloud_pid, ref, row, cid, cycles, modules) -> None:
        ce_id = row["id"]
        cyc = {n for c in cycles if ce_id in (c.get("issue_ids") or []) for n in (c["id"],)}
        want_cycles = sorted(cyc)[:1]
        if not want_cycles and row.get("cycle_name"):
            by_name = {_norm_name(c.get("name")): c["id"] for c in cycles}
            hit = by_name.get(_norm_name(row["cycle_name"]))
            if hit:
                want_cycles = [hit]
            else:
                self._skip(ident, ref, "cycle name matches no snapshot cycle")
        want_modules = {m["id"] for m in modules if ce_id in (m.get("issue_ids") or [])}
        names = row.get("module_names") or ([row["module_name"]] if row.get("module_name") else [])
        by_name = {_norm_name(m.get("name")): m["id"] for m in modules}
        for name in names:
            if by_name.get(_norm_name(name)):
                want_modules.add(by_name[_norm_name(name)])
            else:
                self._skip(ident, ref, "module name matches no snapshot module")
        self._check_members(ident, cloud_pid, ref, cid, "cycle", "cycles", want_cycles)
        self._check_members(ident, cloud_pid, ref, cid, "module", "modules", sorted(want_modules))

    def _check_members(self, ident, cloud_pid, ref, cid, kind, route, ce_ids) -> None:
        for ce_obj in ce_ids:
            cloud_id = self.state.get(kind, ce_obj)
            if not cloud_id:
                self._skip(ident, ref, f"{kind} has no Cloud mapping")
                continue
            members = self._members_of(ident, cloud_pid, route, cloud_id)
            if members is None:
                self._skip(ident, ref, f"{kind} membership unreadable")
                continue
            self.res.count(ident, f"{kind}.expected")
            if cid in members:
                self.res.count(ident, f"{kind}.found")
            else:
                self._bad(ident, ref, kind, f"not a member of its {kind}")

    # ---- relations ----------------------------------------------------------------
    def _relations(self, ident, cloud_pid, rows, refs) -> None:
        wanted: set[tuple[str, str, str]] = set()
        for entry in self.bf._entries(ident, "relations"):
            a, items = entry.get("issue_id"), entry.get("items")
            if entry.get("error") or not isinstance(items, dict):
                continue
            for kind, targets in items.items():
                for target in targets or []:
                    b = _ref_id(target)
                    if kind in RELATION_CANON and b and a:
                        wanted.add(canonical_relation(kind, a, b))
        if not wanted:
            return
        back = {v: k for k, v in self.state.items("workitem").items()}
        usable = []
        for triple in sorted(wanted):
            _k, x, y = triple
            if self.state.get("workitem", x) and self.state.get("workitem", y):
                usable.append(triple)
            else:
                self._skip(ident, refs.get(x, x), "relation endpoint has no Cloud match")
        own = {r["id"] for r in rows}
        seen: set[tuple[str, str, str]] = set()
        for ce_id in sorted({i for _k, x, y in usable for i in (x, y) if i in own}):
            cid = self.state.get("workitem", ce_id)
            ok, data = self._try(
                lambda: self.c.get(f"projects/{cloud_pid}/work-items/{cid}/relations/")
            )
            if not ok or not isinstance(data, dict):
                self._skip(ident, refs.get(ce_id, ce_id), "relations unreadable")
                continue
            for kind, entries in data.items():
                if kind not in RELATION_CANON:
                    continue
                for other in _ids(entries):
                    if other in back:
                        seen.add(canonical_relation(kind, ce_id, back[other]))
        for triple in usable:
            self.res.count(ident, "relations.expected")
            self.res.count(ident, "relations.found", 0)
            if triple in seen:
                self.res.count(ident, "relations.found")
            else:
                kind, x, y = triple
                self._bad(
                    ident,
                    refs.get(x, x),
                    "relations",
                    f"relation {kind} to {refs.get(y, y)} not found in Cloud",
                )

    # ---- pages --------------------------------------------------------------------
    def _pages(self, ident: str, cloud_pid: str) -> None:
        for p in self.bf._read(ident, "pages"):
            if (
                p.get("error")
                or not p.get("id")
                or (not p.get("name") and not p.get("description_html"))
            ):
                continue
            ref = f"page {p['id']}"
            cid = self.state.get("page", p["id"])
            if not cid:
                self._bad(ident, ref, "missing", "Page has no Cloud match")
                continue
            ok, cloud = self._try(lambda: self.c.get(f"projects/{cloud_pid}/pages/{cid}/"))
            if not ok or not isinstance(cloud, dict):
                self._bad(ident, ref, "missing", f"Cloud Page unreadable (HTTP {cloud})")
                continue
            self.res.count(ident, "pages.checked")
            if (cloud.get("name") or "").strip() != (p.get("name") or "Untitled").strip():
                self._bad(ident, ref, "page_name", "Page name differs")
            want = rewrite_html(p.get("description_html") or "<p></p>", self.ctx).html
            body = cloud.get("description_html") or ""
            if _digest(body) != _digest(want):
                self._bad(
                    ident, ref, "page_description", f"digest {_digest(body)} != {_digest(want)}"
                )
            if bool(cloud.get("archived_at")) != bool(p.get("archived_at")):
                self._bad(ident, ref, "page_archive", "Page archive state differs")
            self._flags(ident, ref, body)


# ---- report -----------------------------------------------------------------------


def report_data(res: VerifyResult) -> dict:
    return {
        "ok": res.ok,
        "counts": dict(sorted(res.counts.items())),
        "by_project": {k: dict(sorted(v.items())) for k, v in sorted(res.by_project.items())},
        "mismatches": [vars(m) for m in res.mismatches],
        "skips": [vars(s) for s in res.skips],
        "idmap": {k: dict(v) for k, v in sorted(res.idmap.items())},
        "losses": list(LOSSES),
    }


def render_report(res: VerifyResult) -> str:
    out = ["# Migration report", "", f"Result: {'PASS' if res.ok else 'FAIL'}", ""]
    out += ["## Counts per project", ""]
    for ident, counts in sorted(res.by_project.items()):
        out.append(f"### {ident}")
        out += [""] + [f"- {k}: {n}" for k, n in sorted(counts.items())] + [""]
    out += [f"## Mismatches ({len(res.mismatches)})", ""]
    out += [f"- {m.project} {m.ref} [{m.kind}] {m.detail}" for m in res.mismatches] or ["None."]
    out += ["", f"## Skips ({len(res.skips)})", ""]
    out += [f"- {s.project} {s.ref}: {s.reason}" for s in res.skips] or ["None."]
    out += ["", "## Identifier map (CE to Cloud)", ""]
    for ident, ids in sorted(res.idmap.items()):
        out += [f"### {ident}", ""] + [f"- {a} -> {b}" for a, b in ids.items()] + [""]
    out += ["## Known losses", ""] + [f"- {x}" for x in LOSSES] + [""]
    return "\n".join(out)


def write_report(data_dir: Path, res: VerifyResult) -> tuple[Path, Path]:
    md, js = Path(data_dir) / "report.md", Path(data_dir) / "report.json"
    write_private_text(md, render_report(res))
    write_private_json(js, report_data(res))
    return md, js
