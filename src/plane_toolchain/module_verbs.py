"""Handlers of the module verbs that read or change modules."""

import argparse
import re
from datetime import date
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
    task_reference,
)
from plane_toolchain.errors import UsageError


# Hosted module statuses, as the hosted module tool documents them.
MODULE_STATUSES = ("backlog", "planned", "in-progress", "paused", "completed", "cancelled")


# Module fields a create or update may send; lead and members are member UUIDs.
MODULE_FIELDS = ("name", "description", "status", "start_date", "target_date", "lead", "members")


# Module fields a list or show returns, so a read stays lean.
MODULE_READ = ("id", "name", "description", "status", "start_date", "target_date", "lead")


def module_id(value: str) -> str:
    if not is_uuid(value):
        raise UsageError("Module must be a UUID; module list shows each module's id")
    return canonical(value)


def validate_module(namespace: argparse.Namespace) -> None:
    """Check module arguments before any connection, so the hosted tool sees valid input."""
    if namespace.action in {
        "show",
        "update",
        "add",
        "remove",
        "tasks",
        "archive",
        "unarchive",
        "delete",
    }:
        namespace.module_id = module_id(namespace.module_id)
    if namespace.action in {"archive", "delete"}:
        require_destructive(getattr(namespace, "destructive", None))
    if namespace.action in {"add", "remove"}:
        if not namespace.tasks:
            raise UsageError("Name at least one task")
        for ref in namespace.tasks:
            task_reference(ref)
        if len({ref.upper() for ref in namespace.tasks}) != len(namespace.tasks):
            raise UsageError("Module tasks must be distinct")
    if namespace.action not in {"create", "update"}:
        return
    if namespace.name is not None and not namespace.name.strip():
        raise UsageError("--name must not be empty")
    if namespace.status is not None and namespace.status not in MODULE_STATUSES:
        raise UsageError("Status must be one of " + ", ".join(MODULE_STATUSES))
    for option in ("start_date", "target_date"):
        value = getattr(namespace, option)
        if value is not None:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError
                date.fromisoformat(value)
            except ValueError:
                raise UsageError("Dates must be YYYY-MM-DD") from None
    if namespace.members is not None and not namespace.members:
        # The hosted tool ignores an empty member list, so it cannot clear members.
        raise UsageError("members must name at least one member")
    people = ([namespace.lead] if namespace.lead is not None else []) + list(
        namespace.members or []
    )
    if any(not is_uuid(person) for person in people):
        raise UsageError("Lead and members must be member UUIDs")
    if namespace.lead is not None:
        namespace.lead = canonical(namespace.lead)
    if namespace.members is not None:
        namespace.members = [canonical(member) for member in namespace.members]
    if namespace.action == "update" and all(
        getattr(namespace, field) is None for field in MODULE_FIELDS
    ):
        raise UsageError("Nothing to update")


def lean_module(module: Any, *, archived: bool = False) -> dict:
    """The module's lean fields, plus archived_at when the module is archived."""
    if not isinstance(module, dict):
        raise ReadbackError
    keys = (*MODULE_READ, "archived_at") if archived else MODULE_READ
    return {key: module[key] for key in keys if module.get(key) is not None}


def module_sent(namespace: argparse.Namespace) -> dict:
    sent = {
        field: getattr(namespace, field)
        for field in MODULE_FIELDS
        if getattr(namespace, field) is not None
    }
    if "members" in sent:
        # The hosted tool takes member ids as one comma-separated string.
        sent["members"] = ",".join(sent["members"])
    return sent


def module_holds(stored: Any, sent: dict) -> bool:
    """Say whether a module object carries every value sent."""
    from plane_toolchain.lifecycle import identifier

    if not isinstance(stored, dict):
        return False
    for field, value in sent.items():
        found = stored.get(field)
        if field == "members":
            wanted = {canonical(item) for item in (value or "").split(",") if item}
            if {canonical(str(identifier(item))) for item in found or []} != wanted:
                return False
        elif field == "lead":
            lead = identifier(found)
            if (canonical(str(lead)) if lead else "") != (canonical(value) if value else ""):
                return False
        elif field in {"name", "description"}:
            if str(found or "").strip() != str(value or "").strip():
                return False
        elif found != value:
            return False
    return True


def module_stored(stored: Any, sent: dict) -> dict:
    """Return the lean module when a response with a module id holds every value sent."""
    if not isinstance(stored, dict) or not is_uuid(str(stored.get("id") or "")):
        raise ReadbackError(
            "The module response has no module id, so the write cannot be read back by id"
        )
    if not module_holds(stored, sent):
        raise ReadbackError
    return lean_module(stored)


async def module_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """List the open modules, or with archived the archived ones, each with its archived_at."""
    arguments = {"action": "list", "project_id": project}
    archived = getattr(namespace, "archived", None) is True
    if archived:
        arguments["archived"] = True
    rows = await paginated(call, "module", arguments)
    return [lean_module(row, archived=archived) for row in rows]


async def module_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Show one module. Plane answers a retrieve of an archived module with HTTP 404, so a
    refused read falls back to the archived list before the module is called missing."""
    try:
        stored = await call(
            "module",
            {"action": "retrieve", "project_id": project, "module_id": namespace.module_id},
        )
    except (AccessError, ClientRefused) as refused:
        if isinstance(refused, ClientRefused) and refused.status not in {403, 404}:
            raise
        found = await module_archived(call, project, namespace.module_id)
        if found is None:
            raise UsageError(
                "Module not found in this project, open or archived; module list shows the ids"
            ) from None
        return lean_module(found, archived=True)
    return lean_module(stored, archived=bool(stored.get("archived_at")))


async def module_create(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    sent = module_sent(namespace)
    stored = await call("module", {"action": "create", "project_id": project, **sent})
    if (
        isinstance(stored, dict)
        and is_uuid(str(stored.get("id") or ""))
        and not module_holds(stored, sent)
    ):
        # The response names the module but omits a sent value, so one retrieve decides.
        module_id = canonical(stored["id"])
        stored = await call(
            "module",
            {
                "action": "retrieve",
                "project_id": project,
                "module_id": module_id,
                "fields": ",".join(MODULE_READ),
            },
        )
        if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != module_id:
            raise ReadbackError
    return module_stored(stored, sent)


async def module_update(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    sent = module_sent(namespace)
    ids = {"project_id": project, "module_id": namespace.module_id}
    stored = await call("module", {"action": "update", **ids, **sent})
    if (
        isinstance(stored, dict)
        and is_uuid(str(stored.get("id") or ""))
        and module_holds(stored, sent)
    ):
        return lean_module(stored)
    # The hosted update can return a module with a null id or missing fields, which
    # proves nothing, so one retrieve decides whether the write stuck.
    stored = await call("module", {"action": "retrieve", **ids, "fields": ",".join(MODULE_READ)})
    if (
        not isinstance(stored, dict)
        or canonical(str(stored.get("id") or "")) != canonical(ids["module_id"])
        or not module_holds(stored, sent)
    ):
        raise ReadbackError
    return lean_module(stored)


async def module_members(call: Call, ids: dict) -> set[str]:
    rows = await paginated(call, "module", {"action": "list_workitems", **ids, "fields": "id"})
    return {canonical(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")}


async def module_look(call: Call, ids: dict) -> dict | None:
    """The stored module, or None when Plane answers 403 or 404 for it in this project.

    Plane answers 403 for a deleted object and also for one this key may not read, so a caller
    treats None as proof of absence only for a module it read successfully a moment before."""
    try:
        stored = await call("module", {"action": "retrieve", **ids})
    except AccessError:
        return None
    except ClientRefused as refused:
        if refused.status in {403, 404}:
            return None
        raise
    if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != ids["module_id"]:
        raise ReadbackError
    return stored


async def module_archived(call: Call, project: str, module: str) -> dict | None:
    """The module's row in the project's archived list, or None when it is not archived.

    Plane answers a retrieve of an archived module with HTTP 404, so the archived list is the
    only place that shows it and its archived_at."""
    rows = await paginated(
        call, "module", {"action": "list", "project_id": project, "archived": True}
    )
    for row in rows:
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == module:
            return row if row.get("archived_at") else None
    return None


async def module_archive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Archive one module, then check the archived list shows it with archived_at set.

    Plane archives only a completed or cancelled module and answers HTTP 400 for any other."""
    require_destructive(getattr(namespace, "destructive", None))
    ids = {"project_id": project, "module_id": namespace.module_id}
    before = await module_look(call, ids)
    if before is None:
        found = await module_archived(call, project, ids["module_id"])
        if found is None:
            raise UsageError("Module not found in project; nothing was changed")
        return {
            "module": ids["module_id"],
            "name": found.get("name"),
            "status": "already archived",
            "verified": "Nothing was sent: the archived list shows archived_at set to "
            + str(found["archived_at"]),
        }
    if before.get("archived_at"):
        return {
            "module": ids["module_id"],
            "name": before.get("name"),
            "status": "already archived",
            "verified": f"Nothing was sent: the read showed archived_at set to {before['archived_at']}",
        }
    if before.get("status") not in ARCHIVABLE:
        raise UsageError(
            f"Module status is {before.get('status')}; Plane archives only a completed or "
            "cancelled module. Nothing was changed"
        )
    try:
        await call("module", {"action": "archive", **ids})
    except ClientRefused as refused:
        if refused.status == 400:
            raise UsageError("Plane refused the archive (HTTP 400). Nothing was changed") from None
        raise
    after = await module_archived(call, project, ids["module_id"])
    if after is None:
        raise ReadbackError
    return {
        "module": ids["module_id"],
        "name": before.get("name"),
        "status": "archived",
        "verified": f"The archived list shows archived_at set to {after['archived_at']}",
    }


async def module_unarchive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Restore one archived module, then check it left the archived list and reads as open.

    Only the archived list shows an archived module, so that list decides whether there is
    anything to restore. A module that is not archived is reported unchanged and nothing is sent."""
    ids = {"project_id": project, "module_id": namespace.module_id}
    before = await module_archived(call, project, ids["module_id"])
    if before is None:
        found = await module_look(call, ids)
        if found is None:
            raise UsageError("Module not found in project; nothing was changed")
        return {
            "module": ids["module_id"],
            "name": found.get("name"),
            "status": "already open",
            "verified": "Nothing was sent: the archived list does not show the module",
        }
    await call("module", {"action": "unarchive", **ids})
    if await module_archived(call, project, ids["module_id"]) is not None:
        raise ReadbackError
    after = await module_look(call, ids)
    if after is None or after.get("archived_at"):
        raise ReadbackError
    return {
        "module": ids["module_id"],
        "name": before.get("name"),
        "status": "unarchived",
        "verified": "The archived list no longer shows the module and a read shows archived_at empty",
    }


async def module_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Delete one module, then check it is in neither the open nor the archived list.

    A module that is archived cannot be deleted: Plane answers its retrieve with 404, so it must
    be unarchived first. Plane keeps the module's work items."""
    require_destructive(getattr(namespace, "destructive", None))
    ids = {"project_id": project, "module_id": namespace.module_id}
    before = await module_look(call, ids)
    if before is None:
        if await module_archived(call, project, ids["module_id"]) is not None:
            raise UsageError(
                "Module is archived and must be unarchived before it can be deleted. "
                "Nothing was changed"
            )
        return {
            "module": ids["module_id"],
            "status": "already absent",
            "verified": "Nothing was sent: the module is in neither the open nor the archived "
            "list of this project",
        }
    await call("module", {"action": "delete", **ids})
    after = await module_look(call, ids)
    archived = await module_archived(call, project, ids["module_id"])
    status = deletion_status(True, after is not None or archived is not None)
    return {
        "module": ids["module_id"],
        "name": before.get("name"),
        "status": status,
        "verified": "The follow-up read finds the module in neither the open nor the archived list",
    }


async def module_tasks(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Add tasks to a module, or remove them, and confirm membership by reading it back."""
    explicit = getattr(namespace, "project", None)
    target = canonical(explicit or project)
    tasks = []
    for ref in namespace.tasks:
        found_project, uuid = await resolve_task(call, target, ref, explicit)
        if found_project != target:
            raise UsageError(f"Task {ref} is not in the module's project")
        tasks.append(uuid)
    if len(set(tasks)) != len(tasks):
        raise UsageError("Module tasks must be distinct")
    ids = {"project_id": target, "module_id": namespace.module_id}
    found = await call("module", {"action": "retrieve", **ids})
    if not isinstance(found, dict) or canonical(str(found.get("id") or "")) != ids["module_id"]:
        raise UsageError("Module not found in project")
    adding = namespace.action == "add"
    before = await module_members(call, ids)
    pending = [uuid for uuid in tasks if (uuid in before) != adding]
    if pending:
        key = "add_ids" if adding else "remove_ids"
        await call("module", {"action": "manage_workitems", **ids, key: ",".join(pending)})
        after = await module_members(call, ids)
        if any((uuid in after) != adding for uuid in tasks):
            raise ReadbackError
    return {"module_id": ids["module_id"], "changed": len(pending), "tasks": tasks}
