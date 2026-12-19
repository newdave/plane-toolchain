"""Handlers of the task, module and project verbs that only read through a ReadSession."""

import argparse
from typing import Any
from plane_toolchain.write_outcome import Call
from plane_toolchain.command_support import (
    current_member,
    reader,
    resolve_task,
)


async def task_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_list(
        project,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        pql=namespace.pql,
        complete=namespace.complete,
    )


async def task_search(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_search(project, namespace.query)


async def task_projects(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).projects()


async def task_states(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).states(project)


async def task_labels(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).labels(project)


async def task_config_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    session = reader(call, namespace)
    if namespace.action == "state_show":
        return await session.state_show(project, namespace.state)
    return await session.label_show(project, namespace.label)


async def task_archived_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).archived_tasks(
        project,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        pql=namespace.pql,
        complete=namespace.complete,
    )


async def task_label_tasks(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).label_tasks(
        project,
        namespace.label,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def task_members(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).members(project)


async def task_types(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_types(project)


async def task_history(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    return await reader(call, namespace).history(
        project_id,
        workitem_id,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def task_pql(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).pql_reference(project, detail=namespace.detail)


async def module_task_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).module_tasks(
        project,
        namespace.module_id,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def task_count(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_count(
        project, pql=namespace.pql, group_by=namespace.group_by
    )


async def task_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_show(
        project,
        namespace.ref,
        fields=namespace.fields,
        section=namespace.section,
        explicit=getattr(namespace, "project", None),
    )


async def project_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).projects()


async def project_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).project_show(project)


async def project_features(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).features(project)


async def project_members(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).members(project)


async def task_me(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await current_member(call)
