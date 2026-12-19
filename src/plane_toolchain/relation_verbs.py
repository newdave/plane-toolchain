"""Handlers of the relation verbs."""

import argparse
import sys
from typing import Any
from plane_toolchain.ids import canonical
from plane_toolchain.write_outcome import (
    Call,
    ReadbackError,
)
from plane_toolchain.command_support import (
    deletion_status,
    require_destructive,
    resolve_task,
)
from plane_toolchain.errors import UsageError


def lean_relations(listing: Any) -> Any:
    """Group related tasks by relation type, keeping id, identifier and name, without empty groups."""
    if not isinstance(listing, dict):
        return listing
    grouped: dict[str, list[dict]] = {}
    for section in listing.values():
        if not isinstance(section, dict):
            continue
        for kind, rows in section.items():
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict) or not row.get("id"):
                    continue
                identifier = row.get("identifier")
                if not identifier and row.get("project_identifier") and row.get("sequence_id"):
                    identifier = f"{row['project_identifier']}-{row['sequence_id']}"
                lean = {"id": row["id"], "identifier": identifier, "name": row.get("name")}
                grouped.setdefault(kind, []).append(
                    {key: value for key, value in lean.items() if value is not None}
                )
    return grouped


async def relation_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    return lean_relations(
        await call(
            "workitem_relation",
            {"action": "list", "project_id": project_id, "workitem_id": workitem_id},
        )
    )


async def relation_add(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    resolved = [
        await resolve_task(call, project, ref, getattr(namespace, "project", None))
        for ref in namespace.others
    ]
    targets = [target for _, target in resolved]
    if workitem_id in targets:
        raise UsageError("A task cannot be related to itself")
    if len(set(targets)) != len(targets):
        raise UsageError("Relation tasks must be distinct")
    if any(other != project_id for other, _ in resolved):
        raise UsageError("Relation tasks must be in one project")
    await write_relations(call, project_id, workitem_id, targets, namespace.type)
    return {"id": workitem_id, "relation_type": namespace.type, "related": targets}


async def relation_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    resolved = [
        await resolve_task(call, project, ref, getattr(namespace, "project", None))
        for ref in namespace.others
    ]
    targets = [target for _, target in resolved]
    if workitem_id in targets:
        raise UsageError("A task cannot be related to itself")
    if len(set(targets)) != len(targets):
        raise UsageError("Relation tasks must be distinct")
    if any(other != project_id for other, _ in resolved):
        raise UsageError("Relation tasks must be in one project")
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    kind = namespace.type

    def related(listing: Any) -> set[str]:
        rows = lean_relations(listing).get(kind, []) if isinstance(listing, dict) else []
        return {canonical(row["id"]) for row in rows}

    before = related(await call("workitem_relation", {"action": "list", **ids}))
    for target in targets:
        if target in before:
            await call(
                "workitem_relation",
                {
                    "action": "delete",
                    **ids,
                    "related_workitem_id": target,
                    "is_dependency": kind in DEPENDENCY_TYPES,
                },
            )
    after = (
        related(await call("workitem_relation", {"action": "list", **ids}))
        if before & set(targets)
        else before
    )
    outcome = [
        {
            "task": workitem_id,
            "related": target,
            "type": kind,
            "status": deletion_status(target in before, target in after),
        }
        for target in targets
    ]
    return {
        "relations": outcome,
        "verified": "The follow-up relation read no longer shows any of these relations",
    }


DEPENDENCY_TYPES = ("blocked_by", "blocking")


async def write_relations(
    call: Call, project_id: str, workitem_id: str, targets: list[str], kind: str
) -> Any:
    if kind == "blocked_by":
        from plane_toolchain import relation_plan

        verified = []
        await relation_plan.apply(call, project_id, {workitem_id: targets}, verified=verified)
        return verified[0]
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    await call(
        "workitem_relation",
        {
            "action": "create",
            **ids,
            "workitem_ids": targets,
            "relation_type": kind,
        },
    )
    listing = await call("workitem_relation", {"action": "list", **ids})
    rows = []
    if isinstance(listing, dict):
        rows = (listing.get("dependencies") or {}).get(kind) or []
    found = {canonical(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")}
    if not set(targets) <= found:
        raise ReadbackError
    return lean_relations(listing)


async def relation_plan_run(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain import relation_plan

    target = getattr(namespace, "project", None) or project
    missing, names = await relation_plan.inspect_remote(call, target, namespace.plan)
    report: dict[str, Any] = {
        "applied": bool(namespace.apply),
        "pairs": len(namespace.plan),
        "missing": sum(len(blockers) for blockers in missing.values()),
        "links": [
            {"blocked": names[blocked], "blocker": names[blocker]}
            for blocked, blockers in missing.items()
            for blocker in blockers
        ],
    }
    if namespace.apply:
        written: list[tuple[str, str]] = []
        try:
            report["added"] = await relation_plan.apply(
                call, target, missing, namespace.pause, written=written
            )
        except Exception:
            done = "; ".join(f"{names[b]} blocked_by {names[k]}" for b, k in written)
            print(f"plane: written: {done or 'none'}", file=sys.stderr)
            print(
                f"plane: failed at {names[relation_plan.failing(missing, written)]}",
                file=sys.stderr,
            )
            raise
    return report
