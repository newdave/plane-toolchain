"""Handlers of the intake verbs."""

import argparse
from typing import Any
from plane_toolchain.write_outcome import Call
from plane_toolchain.command_support import (
    markdown_body,
    reader,
    require_destructive,
    task_reference,
)
from plane_toolchain.errors import UsageError


def validate_intake(namespace: argparse.Namespace) -> None:
    """Check Intake arguments that need no connection; the session checks the rest."""
    for option in ("ref", "of"):
        if getattr(namespace, option, None) is not None:
            task_reference(getattr(namespace, option))
    if namespace.action == "delete":
        require_destructive(namespace.destructive)
    if namespace.action == "add":
        from plane_toolchain.write_commands import task_body

        namespace.markdown = markdown_body(namespace)
        if namespace.markdown is None:
            raise UsageError("--md or --md-file is required")
        task_body(namespace.markdown)
        if not namespace.name.strip():
            raise UsageError("--name must not be empty")


def intake_session(call: Call, namespace: argparse.Namespace):
    from plane_toolchain.intake import IntakeSession

    if not hasattr(namespace, "intake_session"):
        namespace.intake_session = IntakeSession(
            call, root=getattr(namespace, "root", None), reader=reader(call, namespace)
        )
    return namespace.intake_session


async def intake_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).list(
        project,
        status=namespace.status,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def intake_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).show(project, namespace.ref)


async def intake_add(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).add(
        project, namespace.name, namespace.priority, namespace.markdown, force=namespace.force
    )


async def intake_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).delete(
        project, namespace.ref, getattr(namespace, "destructive", None)
    )


async def intake_triage(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    session = intake_session(call, namespace)
    if namespace.action == "snooze":
        return await session.snooze(project, namespace.ref, namespace.until)
    if namespace.action == "duplicate":
        return await session.duplicate(project, namespace.ref, namespace.of)
    return await getattr(session, namespace.action)(project, namespace.ref)
