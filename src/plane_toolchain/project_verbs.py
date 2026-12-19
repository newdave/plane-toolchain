"""Handlers of the project verbs that change a project, and its worklog summary."""

import argparse
from typing import Any
from plane_toolchain.connection import AccessError, ClientRefused
from plane_toolchain.ids import is_uuid
from plane_toolchain.write_outcome import (
    Call,
    ReadbackError,
)
from plane_toolchain.command_support import require_destructive
from plane_toolchain.errors import UsageError


PROJECT_FIELDS = ("name", "identifier", "description")


PROJECT_FEATURES = ("cycles", "modules", "views", "pages", "intakes")


PROJECT_READ = ("id", "name", "identifier", "description", "archived_at")


def validate_project(namespace: argparse.Namespace) -> None:
    """Check project arguments before any connection."""
    action = namespace.action
    if action == "archive":
        require_destructive(getattr(namespace, "destructive", None))
    if action in {"create", "update"}:
        for field in ("name", "identifier"):
            value = getattr(namespace, field, None)
            if value is not None and not value.strip():
                raise UsageError(f"{field} must not be empty")
    if action == "create" and (namespace.name is None or namespace.identifier is None):
        raise UsageError("create needs name and identifier")
    if action == "update":
        if namespace.identifier is not None:
            raise UsageError("identifier cannot be changed after creation")
        if namespace.name is None and namespace.description is None:
            raise UsageError("Nothing to update")
    if action == "update_features" and all(
        getattr(namespace, feature, None) is None for feature in PROJECT_FEATURES
    ):
        raise UsageError("Name at least one feature to turn on or off")


def project_sent(namespace: argparse.Namespace, names: tuple[str, ...]) -> dict:
    return {
        name: getattr(namespace, name)
        for name in names
        if getattr(namespace, name, None) is not None
    }


def project_holds(stored: Any, sent: dict) -> bool:
    if not isinstance(stored, dict):
        return False
    return all(
        str(stored.get(key) or "").strip() == str(value).strip()
        if isinstance(value, str)
        else stored.get(key) == value
        for key, value in sent.items()
    )


def lean_project(project: Any) -> dict:
    if not isinstance(project, dict):
        raise ReadbackError
    return {key: project[key] for key in PROJECT_READ if project.get(key) is not None}


async def project_write(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Create or update a project; a stored response that holds every value is the proof."""
    sent = project_sent(namespace, PROJECT_FIELDS)
    ids = {} if namespace.action == "create" else {"project_id": project}
    stored = await call("project", {"action": namespace.action, **ids, **sent})
    if (
        isinstance(stored, dict)
        and is_uuid(str(stored.get("id") or ""))
        and project_holds(stored, sent)
    ):
        return lean_project(stored)
    if not isinstance(stored, dict) or not is_uuid(str(stored.get("id") or "")):
        raise ReadbackError(
            "The project response has no project id, so the write cannot be read back by id"
        )
    found = await call("project", {"action": "retrieve", "project_id": stored["id"]})
    if not project_holds(found, sent):
        raise ReadbackError
    return lean_project(found)


async def project_archiving(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Archive or unarchive a project and check archived_at on the stored object."""
    archive = namespace.action == "archive"
    if archive:
        require_destructive(getattr(namespace, "destructive", None))
    stored = await call("project", {"action": namespace.action, "project_id": project})
    if not (isinstance(stored, dict) and "archived_at" in stored):
        try:
            stored = await call("project", {"action": "retrieve", "project_id": project})
        except (ClientRefused, AccessError) as error:
            # An archived project may be hidden from retrieve, so a refused read proves nothing.
            raise ReadbackError from error
    if not isinstance(stored, dict) or bool(stored.get("archived_at")) != archive:
        raise ReadbackError
    return {"project": project, "status": namespace.action + "d", **lean_project(stored)}


async def project_worklog_summary(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await call("project", {"action": "worklog_summary", "project_id": project})


async def project_update_features(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Change feature switches; the stored response or a get_features read must show them."""
    sent = project_sent(namespace, PROJECT_FEATURES)
    ids = {"project_id": project}
    stored = await call("project", {"action": "update_features", **ids, **sent})
    if not project_holds(stored, sent):
        stored = await call("project", {"action": "get_features", **ids})
        if not project_holds(stored, sent):
            raise ReadbackError
    return {"project": project, **{key: stored[key] for key in sent}}
