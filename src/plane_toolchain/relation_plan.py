"""Bulk blocked-by relation plans: validate offline, check the remote, add what is missing.

A plan is JSON: a list of {"blocked": "ABC-12", "blocker": "ABC-7"} pairs, or an object
with that list under "pairs". The applier only ever adds `blocked_by` relations through
the official `workitem_relation` tool. It never deletes a relation, even to break a cycle.
"""

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import ReadbackError
from plane_toolchain.ids import IDENTIFIER, canonical

Call = Callable[[str, dict], Awaitable[Any]]
Plan = list[tuple[str, str]]
DEFAULT_PAUSE = 0.5
MAX_ITEMS = 500


def load(path: str | Path) -> list[dict]:
    """Read the plan file and return its raw pair objects."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise UsageError("Cannot read plan file as JSON") from None
    if isinstance(data, dict):
        data = data.get("pairs")
    if not isinstance(data, list) or not data:
        raise UsageError("Plan must be a non-empty list of {blocked, blocker} pairs")
    return data


def find_cycle(edges: set[tuple[str, str]]) -> list[str] | None:
    """Return one cycle as a node list when the directed graph has one."""
    graph: dict[str, list[str]] = {}
    for blocked, blocker in sorted(edges):
        graph.setdefault(blocked, []).append(blocker)
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            if state.get(nxt) == 1:
                return [*stack[stack.index(nxt) :], nxt]
            if nxt not in state and (found := visit(nxt)):
                return found
        stack.pop()
        state[node] = 2
        return None

    for node in list(graph):
        if node not in state and (found := visit(node)):
            return found
    return None


def refuse_cycle(edges: set[tuple[str, str]]) -> None:
    cycle = find_cycle(edges)
    if cycle:
        raise UsageError("Plan would create a cycle: " + " -> ".join(cycle))


def validate(raw: list[dict], known: set[str] | None = None) -> Plan:
    """Normalise to upper-case identifiers, drop duplicates, refuse bad pairs and cycles.

    `known`, when given, is the set of identifiers allowed in the plan.
    """
    plan: Plan = []
    for item in raw:
        if not isinstance(item, dict):
            raise UsageError("Each plan entry must be an object with blocked and blocker")
        pair = []
        for key in ("blocked", "blocker"):
            value = item.get(key)
            if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
                raise UsageError(f"Plan entry needs an identifier such as ABC-12 for {key}")
            pair.append(value.upper())
        blocked, blocker = pair
        if blocked == blocker:
            raise UsageError(f"{blocked} cannot block itself")
        if known is not None and not {blocked, blocker} <= known:
            unknown = sorted({blocked, blocker} - known)
            raise UsageError("Plan names unknown items: " + ", ".join(unknown))
        if (blocked, blocker) not in plan:
            plan.append((blocked, blocker))
    refuse_cycle(set(plan))
    return plan


def rows(listing: Any, kind: str) -> list[tuple[str, str | None]]:
    """Return (item id, project id) for each related item; the project id is None if absent."""
    found: list[tuple[str, str | None]] = []
    if isinstance(listing, dict):
        for row in (listing.get("dependencies") or {}).get(kind) or []:
            if isinstance(row, dict) and row.get("id"):
                project = row.get("project_id")
                try:
                    project = canonical(project) if project else None
                except (AttributeError, TypeError, ValueError):
                    raise UsageError(
                        f"Related item {row['id']} has a malformed project id; "
                        "cannot check it for cycles"
                    ) from None
                found.append((canonical(row["id"]), project))
    return found


async def walk(
    call: Call, project: str, start: list[str], *, blocking: bool = True
) -> tuple[dict[str, set[str]], set[tuple[str, str]]]:
    """Follow blocked_by relations, and blocking ones unless `blocking` is false,
    transitively from `start` within `project`.

    Return ({item: its blockers}, {(blocked, blocker)}) for every item fetched. It fetches
    at most MAX_ITEMS items, and related items in another project stay as edges but are
    never fetched."""
    existing: dict[str, set[str]] = {}
    edges: set[tuple[str, str]] = set()
    queue = list(start)
    fetched: set[str] = set()
    while queue:
        uuid = queue.pop(0)
        if uuid in fetched:
            continue
        if len(fetched) >= MAX_ITEMS:
            raise UsageError(f"Cycle check reached more than {MAX_ITEMS} items; split the plan")
        fetched.add(uuid)
        listing = await call(
            "workitem_relation",
            {"action": "list", "project_id": canonical(project), "workitem_id": uuid},
        )
        blocker_rows = rows(listing, "blocked_by")
        blockers = [i for i, _ in blocker_rows]
        existing[uuid] = set(blockers)
        edges |= {(uuid, blocker) for blocker in blockers}
        blocked_rows = rows(listing, "blocking") if blocking else []
        edges |= {(blocked, uuid) for blocked, _ in blocked_rows}
        queue.extend(
            i
            for i, item_project in [*blocker_rows, *blocked_rows]
            if i not in fetched and item_project in (None, canonical(project))
        )
    return existing, edges


async def inspect_remote(
    call: Call, project: str, plan: Plan
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Read-only checks. Return ({blocked_id: [missing blocker ids]}, {id: identifier}).

    Every item must exist and sit in `project`. Existing relations among plan items
    are read and combined with the plan for a cycle check. Any failed read propagates,
    so the run stops before the first write. The walk follows existing relations
    transitively from the plan items, fetching at most MAX_ITEMS items. Related items
    in another project stay as edges in the cycle check but are never fetched:
    relations are workspace-wide, and the relation tool only reads items in `project`.
    Limit: a cycle through a single foreign item is still refused, but edges between
    two foreign items are never read, so longer foreign paths are not detected. A row
    without a project id is treated as same-project and fetched. A row whose project id
    is malformed is refused with a UsageError naming the item, since the cycle check
    cannot place it.
    """
    names: dict[str, str] = {}
    for ident in dict.fromkeys(i for pair in plan for i in pair):
        found = await call(
            "workitem", {"action": "retrieve_by_identifier", "workitem_identifier": ident}
        )
        if not isinstance(found, dict) or not found.get("id") or not found.get("project"):
            raise UsageError(f"Plan names unknown items: {ident}")
        if canonical(found["project"]) != canonical(project):
            raise UsageError(f"Relation tasks must be in one project: {ident} is not")
        names[canonical(found["id"])] = ident
    ids = {ident: uuid for uuid, ident in names.items()}
    existing, edges = await walk(call, project, list(names))
    edges |= {(ids[blocked], ids[blocker]) for blocked, blocker in plan}
    refuse_cycle(edges)
    missing: dict[str, list[str]] = {}
    for blocked, blocker in plan:
        if ids[blocker] not in existing[ids[blocked]]:
            missing.setdefault(ids[blocked], []).append(ids[blocker])
    return missing, names


async def apply(
    call: Call,
    project: str,
    missing: dict[str, list[str]],
    pause: float = DEFAULT_PAUSE,
    sleep: Callable[[float], Any] = asyncio.sleep,
    written: list[tuple[str, str]] | None = None,
    verified: list[dict] | None = None,
) -> int:
    """Add the missing links, one write per blocked item, rereading each. Return links added.

    Waits `pause` seconds between items. A reread that lacks a link raises ReadbackError.
    A rerun is safe: only links still missing are written. `written` collects the
    (blocked, blocker) links confirmed so far, for reporting after a failure.
    """
    added = 0
    for index, (blocked, blockers) in enumerate(missing.items()):
        if index and pause:
            waited = sleep(pause)
            if inspect.isawaitable(waited):
                await waited
        ids = {"project_id": canonical(project), "workitem_id": blocked}
        await call(
            "workitem_relation",
            {"action": "create", **ids, "workitem_ids": blockers, "relation_type": "blocked_by"},
        )
        listing = await call("workitem_relation", {"action": "list", **ids})
        if not set(blockers) <= {i for i, _ in rows(listing, "blocked_by")}:
            raise ReadbackError
        if verified is not None:
            verified.append(listing)
        added += len(blockers)
        if written is not None:
            written.extend((blocked, blocker) for blocker in blockers)
    return added


def failing(missing: dict[str, list[str]], written: list[tuple[str, str]]) -> str:
    """Return the first blocked item that has no confirmed write: the one that failed."""
    done = {blocked for blocked, _ in written}
    return next(item for item in missing if item not in done)
