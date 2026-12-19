"""Handlers of the state and label configuration verbs."""

import argparse
from typing import Any
from plane_toolchain.write_outcome import Call
from plane_toolchain.command_support import reader


def config_session(call: Call, namespace: argparse.Namespace):
    from plane_toolchain.config_writes import ConfigSession

    if not hasattr(namespace, "config_session"):
        namespace.config_session = ConfigSession(
            call, reader(call, namespace).resolver, root=getattr(namespace, "root", None)
        )
    return namespace.config_session


async def task_config_write(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    session = config_session(call, namespace)
    # The option --group is stored as state_group because the parser's own group is the verb group.
    fields = {
        key: getattr(namespace, option)
        for key, option in (
            ("name", "name"),
            ("color", "color"),
            ("group", "state_group"),
            ("description", "description"),
            ("parent", "parent"),
        )
        if hasattr(namespace, option)
    }
    destructive = getattr(namespace, "destructive", None)
    if namespace.action == "state_delete":
        return await session.state_delete(project, namespace.state, destructive)
    if namespace.action == "label_delete":
        return await session.label_delete(project, namespace.label, destructive)
    if namespace.action == "state_create":
        return await session.state_create(project, **fields)
    if namespace.action == "label_create":
        return await session.label_create(project, **fields)
    if namespace.action == "state_update":
        return await session.state_update(project, namespace.state, **fields)
    return await session.label_update(project, namespace.label, **fields)
