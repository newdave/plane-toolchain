"""Handlers of the comment verbs."""

import argparse
from typing import Any
from plane_toolchain.connection import ClientRefused
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.write_outcome import (
    Call,
    ReadbackError,
)
from plane_toolchain.command_support import (
    deletion_status,
    reader,
    require_destructive,
    resolve_task,
)
from plane_toolchain.errors import UsageError


async def comment_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    return await reader(call, namespace).comment_list(
        project_id,
        workitem_id,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def comment_add(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).comment_add(
        project,
        namespace.ref,
        namespace.body,
        markdown=namespace.markdown is not None,
        explicit=getattr(namespace, "project", None),
    )


async def comment_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """One comment of this task as the lean comment row, never HTML."""
    if not is_uuid(namespace.comment_id):
        raise UsageError("Comment must be a UUID")
    comment_id = canonical(namespace.comment_id)
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    try:
        stored = await call(
            "workitem_comment",
            {
                "action": "retrieve",
                "project_id": project_id,
                "workitem_id": workitem_id,
                "comment_id": comment_id,
            },
        )
    except ClientRefused as refused:
        if refused.status == 404:
            # Plane also answers 404 when the comment belongs to another task, so this proves
            # only that the comment is not on this task.
            raise UsageError("Comment not found on this task") from None
        raise
    if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != comment_id:
        raise ReadbackError
    return await reader(call, namespace).comment_row(project_id, stored)


async def comment_update(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).comment_update(
        project,
        namespace.ref,
        namespace.comment_id,
        namespace.body,
        explicit=getattr(namespace, "project", None),
    )


async def comment_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.comment_id):
        raise UsageError("Comment must be a UUID")
    comment_id = canonical(namespace.comment_id)
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    ids = {"project_id": project_id, "workitem_id": workitem_id}

    async def listed() -> set[str]:
        rows = await reader(call, namespace).comment_list(
            project_id, workitem_id, per_page=100, cursor=None, complete=True
        )
        rows = rows.get("results", []) if isinstance(rows, dict) else rows
        return {canonical(row["id"]) for row in rows if is_uuid(str(row.get("id")))}

    present_before = comment_id in await listed()
    if present_before:
        await call("workitem_comment", {"action": "delete", **ids, "comment_id": comment_id})
    status = deletion_status(
        present_before, comment_id in await listed() if present_before else False
    )
    return {
        "task": workitem_id,
        "comment": comment_id,
        "status": status,
        "verified": "The follow-up comment read no longer shows this comment on this task",
    }
