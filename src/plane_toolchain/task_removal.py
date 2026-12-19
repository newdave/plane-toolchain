"""Handlers that archive, restore and delete tasks."""

import argparse
from typing import Any
from plane_toolchain.connection import AccessError, ClientRefused, paginated
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.write_outcome import (
    Call,
    ReadbackError,
)
from plane_toolchain.command_support import (
    ARCHIVABLE,
    deletion_status,
    require_destructive,
    resolve_task,
)
from plane_toolchain.errors import UsageError


TASK_ARCHIVE_FIELDS = "id,name,state,sequence_id,archived_at"


async def task_look(call: Call, ids: dict) -> tuple[dict | None, int | None]:
    """The stored task and None, or None and the HTTP status (403 or 404) Plane answered with.

    Plane answers a retrieve of an archived task with 404 and a deleted one with 403 or 404, so
    a caller never reads an empty result as proof of absence without the archived list."""
    try:
        stored = await call(
            "workitem", {"action": "retrieve", **ids, "fields": TASK_ARCHIVE_FIELDS}
        )
    except AccessError:
        return None, 403
    except ClientRefused as refused:
        if refused.status in {403, 404}:
            return None, refused.status
        raise
    if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != ids["workitem_id"]:
        raise ReadbackError
    return stored, None


async def task_archived_rows(call: Call, project: str) -> list[dict]:
    """The project's archived tasks as id, name, sequence_id and archived_at."""
    return await paginated(
        call,
        "workitem",
        {
            "action": "list_archived",
            "project_id": project,
            "fields": "id,name,sequence_id,archived_at",
        },
    )


async def task_archived(call: Call, project: str, workitem: str) -> dict | None:
    """The task's row in the project's archived list, or None when it is not archived."""
    for row in await task_archived_rows(call, project):
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == workitem:
            return row if row.get("archived_at") else None
    return None


async def project_prefix(call: Call, project: str) -> str | None:
    """The project's identifier, such as PTC, or None when the project list does not show it."""
    for row in await paginated(call, "project", {"action": "list"}):
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == project:
            return row.get("identifier")
    return None


async def task_removal_target(
    call: Call, project: str, namespace: argparse.Namespace
) -> tuple[str, str, dict | None] | None:
    """Return the project, the task id and the task's archived row when Plane hides it.

    An identifier of an archived task cannot be retrieved, so it is matched by its sequence
    number in the archived list of the project its prefix names."""
    explicit = getattr(namespace, "project", None)
    try:
        project_id, workitem_id = await resolve_task(call, project, namespace.ref, explicit)
    except (AccessError, ClientRefused) as refused:
        if (not isinstance(refused, AccessError) and refused.status not in {403, 404}) or is_uuid(
            namespace.ref
        ):
            raise
        prefix, number = namespace.ref.upper().rsplit("-", 1)
        for row in await paginated(call, "project", {"action": "list"}):
            if not isinstance(row, dict) or str(row.get("identifier") or "").upper() != prefix:
                continue
            project_id = canonical(str(row["id"]))
            if explicit and canonical(explicit) != project_id:
                raise UsageError("Task is not in the --project given") from None
            for found in await task_archived_rows(call, project_id):
                if isinstance(found, dict) and str(found.get("sequence_id")) == number:
                    return project_id, canonical(str(found["id"])), found
        return None
    return project_id, workitem_id, None


async def task_state_group(call: Call, project: str, stored: dict) -> str | None:
    """The group of the task's state, read from the state field or the project's states."""
    state = stored.get("state")
    if isinstance(state, dict):
        return state.get("group")
    for row in await paginated(call, "state", {"action": "list", "project_id": project}):
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == canonical(str(state)):
            return row.get("group")
    return None


async def task_label(call: Call, project: str, ref: str, workitem: str, stored: dict) -> dict:
    """The identifier, id and name that every task removal confirmation starts with."""
    sequence = stored.get("sequence_id")
    identifier = ref.upper() if not is_uuid(ref) else None
    if identifier is None and sequence is not None:
        prefix = await project_prefix(call, project)
        identifier = f"{prefix}-{sequence}" if prefix else None
    return {"task": identifier or workitem, "id": workitem, "name": stored.get("name")}


async def task_archive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Archive one task, then check the archived list shows it with archived_at set.

    Plane archives only a task whose state is in the completed or cancelled group and answers
    HTTP 400 for any other, so a task in another state is refused before the write."""
    require_destructive(getattr(namespace, "destructive", None))
    target = await task_removal_target(call, project, namespace)
    if target is None:
        raise UsageError("Task not found; nothing was changed")
    project_id, workitem_id, hidden = target
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    before = None
    if hidden is None:
        before, _ = await task_look(call, ids)
        if before is None:
            hidden = await task_archived(call, project_id, workitem_id)
            if hidden is None:
                raise UsageError("Task not found in project; nothing was changed")
    if hidden is not None:
        return {
            **await task_label(call, project_id, namespace.ref, workitem_id, hidden),
            "status": "already archived",
            "verified": "Nothing was sent: the archived list shows archived_at set to "
            + str(hidden["archived_at"]),
        }
    if before.get("archived_at"):
        return {
            **await task_label(call, project_id, namespace.ref, workitem_id, before),
            "status": "already archived",
            "verified": f"Nothing was sent: the read showed archived_at set to {before['archived_at']}",
        }
    group = await task_state_group(call, project_id, before)
    if group not in ARCHIVABLE:
        raise UsageError(
            f"Task state group is {group}; Plane archives only a task in a completed or "
            "cancelled state. Nothing was changed"
        )
    label = await task_label(call, project_id, namespace.ref, workitem_id, before)
    try:
        await call("workitem", {"action": "archive", **ids})
    except ClientRefused as refused:
        if refused.status == 400:
            raise UsageError("Plane refused the archive (HTTP 400). Nothing was changed") from None
        raise
    after = await task_archived(call, project_id, workitem_id)
    if after is None:
        raise ReadbackError
    return {
        **label,
        "status": "archived",
        "verified": f"The archived list shows archived_at set to {after['archived_at']}",
    }


async def task_unarchive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Restore one archived task, then check it left the archived list and reads as open.

    The hosted tool has no unarchive action; archive with archive false restores a task. Plane
    answers a retrieve of an archived task with 404, so the archived list finds it first."""
    target = await task_removal_target(call, project, namespace)
    if target is None:
        raise UsageError("Task not found; nothing was changed")
    project_id, workitem_id, hidden = target
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    if hidden is None:
        hidden = await task_archived(call, project_id, workitem_id)
    if hidden is None:
        before, _ = await task_look(call, ids)
        if before is None:
            raise UsageError("Task not found in project; nothing was changed")
        return {
            **await task_label(call, project_id, namespace.ref, workitem_id, before),
            "status": "already open",
            "verified": "Nothing was sent: the archived list does not show the task",
        }
    label = await task_label(call, project_id, namespace.ref, workitem_id, hidden)
    await call("workitem", {"action": "archive", **ids, "archive": False})
    if await task_archived(call, project_id, workitem_id) is not None:
        raise ReadbackError
    after, _ = await task_look(call, ids)
    if after is None or after.get("archived_at"):
        raise ReadbackError
    return {
        **label,
        "status": "unarchived",
        "verified": "The archived list no longer shows the task and a read shows archived_at empty",
    }


async def task_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Delete one task, then read it again and check it is neither readable nor archived.

    A task that is archived cannot be deleted: Plane answers its retrieve with 404 and the
    transport refuses a delete it could not read first, so it must be unarchived first."""
    require_destructive(getattr(namespace, "destructive", None))
    target = await task_removal_target(call, project, namespace)
    if target is None:
        return {
            "task": namespace.ref.upper(),
            "status": "already absent",
            "verified": "Nothing was sent: the identifier resolves to no readable or archived task",
        }
    project_id, workitem_id, hidden = target
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    before = None
    if hidden is None:
        before, _ = await task_look(call, ids)
    if before is None:
        if hidden is not None or await task_archived(call, project_id, workitem_id) is not None:
            raise UsageError(
                "Task is archived and must be unarchived before it can be deleted. "
                "Nothing was changed"
            )
        return {
            "task": namespace.ref if not is_uuid(namespace.ref) else workitem_id,
            "id": workitem_id,
            "status": "already absent",
            "verified": "Nothing was sent: the task is neither readable nor archived in this project",
        }
    label = await task_label(call, project_id, namespace.ref, workitem_id, before)
    await call("workitem", {"action": "delete", **ids})
    after, answered = await task_look(call, ids)
    archived = await task_archived(call, project_id, workitem_id)
    status = deletion_status(True, after is not None or archived is not None)
    return {
        **label,
        "status": status,
        "verified": f"The follow-up read answered HTTP {answered}, which confirms the task is gone, "
        "and the archived list does not show it",
    }
