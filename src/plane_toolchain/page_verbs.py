"""Handlers of the Page verbs."""

import argparse
import hashlib
from typing import Any
from plane_toolchain.connection import AccessError, ClientRefused, paginated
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


PAGE_ROW_FIELDS = ("id", "name", "access", "parent_id", "archived_at", "updated_at")


def page_rows(rows: list[Any]) -> list[dict]:
    """Keep the identifying fields of each listed Page and drop null ones."""
    return [
        {key: row[key] for key in PAGE_ROW_FIELDS if row.get(key) is not None}
        for row in rows
        if isinstance(row, dict)
    ]


async def page_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return page_rows(await paginated(call, "page", {"action": "list", "project_id": project}))


async def page_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).page_show(
        project, namespace.page_id, section=namespace.section
    )


async def create_page(
    call: Call,
    project: str,
    name: str,
    body: str,
    *,
    parent_id=None,
    access=1,
    markdown=True,
    task=None,
    explicit=None,
) -> dict:
    """Create a Page, and attach it to a task in the same call when one is given.

    The task is resolved before anything is created, so an unknown task changes nothing. A
    failed attachment leaves the Page in place and is reported in the result.
    """
    from plane_toolchain.write_commands import WriteSession

    ids = None
    if task is not None:
        project_id, workitem_id = await resolve_task(call, project, task, explicit)
        if project_id != canonical(project):
            raise UsageError("Task is not in the Page's project")
        ids = {"project_id": project_id, "workitem_id": workitem_id}
    page = await WriteSession(call).page_create(
        project, name, body, parent_id=parent_id, access=access, markdown=markdown
    )
    if ids is None:
        return page
    try:
        await attach_page(call, ids, page["id"])
    except Exception as error:
        return {
            **page,
            "attached": False,
            "attachment_error": str(error) or type(error).__name__,
            "note": (
                f"Page {page['id']} was created but was not attached to the task. "
                "Run page link to retry the attachment."
            ),
        }
    return {**page, "attached": True, "task_id": ids["workitem_id"]}


async def page_create(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await create_page(
        call,
        project,
        namespace.name,
        namespace.body,
        parent_id=namespace.parent,
        access=0 if namespace.public else 1,
        markdown=namespace.markdown is not None,
        task=namespace.task,
        explicit=getattr(namespace, "project", None),
    )


async def page_patch(call: Call, project: str, namespace: argparse.Namespace) -> str:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).page_patch(
        project,
        namespace.page_id,
        namespace.markdown,
        section=namespace.section,
        append_section=namespace.append_section,
    )


async def page_links(call: Call, ids: dict) -> list[dict]:
    """Return the links between a work item and its Pages that name a Page.

    A reply that is not a list proves nothing about what is attached, so it is an error rather
    than an empty list.
    """
    rows = await call("page", {"action": "list_workitem_pages", **ids})
    if not isinstance(rows, list):
        raise ReadbackError(
            "Plane did not return the list of Pages attached to the task, so nothing is "
            "confirmed; check the task's Pages before repeating a write"
        )
    return [
        row
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("page"), dict) and row["page"].get("id")
    ]


async def attached_pages(call: Call, ids: dict) -> list[dict]:
    """Return the Pages attached to a work item as lean rows with the Page id and name."""
    return [
        {"id": row["page"]["id"], "name": str(row["page"].get("name") or "").strip()}
        for row in await page_links(call, ids)
    ]


async def attached(call: Call, ids: dict, page_id: str) -> bool:
    return any(str(row["id"]).lower() == page_id for row in await attached_pages(call, ids))


async def attach_page(call: Call, ids: dict, page_id: str) -> bool:
    """Attach a Page once and reread the attachment; return whether it was newly attached."""
    created = not await attached(call, ids, page_id)
    if created:
        await call("page", {"action": "attach_to_workitem", **ids, "page_id": page_id})
    if not await attached(call, ids, page_id):
        raise ReadbackError
    return created


async def page_attached(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.task, getattr(namespace, "project", None)
    )
    return await attached_pages(call, {"project_id": project_id, "workitem_id": workitem_id})


async def page_link(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.task, getattr(namespace, "project", None)
    )
    page_id = canonical(namespace.page_id)
    page = await call("page", {"action": "retrieve", "project_id": project_id, "page_id": page_id})
    if not isinstance(page, dict):
        raise UsageError("Page not found")
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    created = await attach_page(call, ids, page_id)
    return {"created": created, "page_id": page_id, "title": str(page.get("name") or "").strip()}


async def look_page(call: Call, project_id: str, page_id: str, *, after: bool = False) -> Any:
    """The stored Page, or None when it is not there.

    Plane answers 404 for a Page it does not have in the project, and a live check on Plane
    Cloud on 12 December 2026 found 404 for a deleted Page too. An archived Page stays
    retrievable with archived_at set. Plane may also answer 403 for a deleted Page, and for one
    this key may not read, so a 403 counts as absence only for the read that follows a delete."""

    try:
        page = await call(
            "page", {"action": "retrieve", "project_id": project_id, "page_id": page_id}
        )
    except AccessError:
        if after:
            return None
        raise
    except ClientRefused as refused:
        if refused.status == 404 or (after and refused.status == 403):
            return None
        raise
    if not isinstance(page, dict) or not page.get("id"):
        return None
    owner = page.get("project") or page.get("project_id")
    if owner and canonical(str(owner)) != canonical(project_id):
        raise UsageError("Page is not in this project")
    return page


def page_shown(page: Any, page_id: str) -> dict:
    return {"page_id": page_id, "title": str((page or {}).get("name") or "").strip()}


async def page_archive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.page_id):
        raise UsageError("Page must be a UUID")
    page_id = canonical(namespace.page_id)
    page = await look_page(call, project, page_id)
    if page is None:
        raise UsageError("Page not found in this project")
    status = "already archived"
    if not page.get("archived_at"):
        await call("page", {"action": "archive", "project_id": project, "page_id": page_id})
        page = await look_page(call, project, page_id)
        if page is None or not page.get("archived_at"):
            raise ReadbackError
        status = "archived"
    return {
        **page_shown(page, page_id),
        "status": status,
        "archived_at": page["archived_at"],
        "verified": "The follow-up Page read shows archived_at set",
    }


async def page_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.connection import ToolError

    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.page_id):
        raise UsageError("Page must be a UUID")
    page_id = canonical(namespace.page_id)
    before = await look_page(call, project, page_id)
    if before is not None and not before.get("archived_at"):
        raise UsageError(
            "Archive the Page first with page archive; Plane deletes only archived Pages"
        )
    if before is None:
        after = None
    else:
        try:
            await call("page", {"action": "delete", "project_id": project, "page_id": page_id})
        except ToolError:
            if await look_page(call, project, page_id, after=True) is not None:
                raise ToolError(
                    "Plane refused to delete the Page, which is still stored; nothing changed"
                ) from None
        after = await look_page(call, project, page_id, after=True)
    status = deletion_status(before is not None, after is not None)
    return {
        **page_shown(before, page_id),
        "status": status,
        "verified": "The follow-up Page read no longer finds the Page"
        if before is not None
        else "Nothing was sent: the read before the delete did not find the Page",
    }


async def page_unlink(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.page_id):
        raise UsageError("Page must be a UUID")
    page_id = canonical(namespace.page_id)
    project_id, workitem_id = await resolve_task(
        call, project, namespace.task, getattr(namespace, "project", None)
    )
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    rows = await page_links(call, ids)
    link = next((row for row in rows if str(row["page"]["id"]).lower() == page_id), None)
    if link is None:
        return {
            "task": workitem_id,
            "page_id": page_id,
            "status": "already unlinked",
            "verified": "Nothing was sent: the task's attached Pages did not list the Page",
        }
    if not link.get("id"):
        raise ReadbackError
    await call("page", {"action": "detach_from_workitem", **ids, "workitem_page_id": link["id"]})
    if await attached(call, ids, page_id):
        raise ReadbackError
    return {
        "task": workitem_id,
        **page_shown(link["page"], page_id),
        "status": "unlinked",
        "verified": "The follow-up read of the task's attached Pages no longer lists the Page",
    }


def lean_page_write(page: Any) -> Any:
    """Keep a written Page's identity and a short body check instead of every body encoding."""
    if not isinstance(page, dict) or not isinstance(page.get("description_html"), str):
        return page
    body = page["description_html"]
    lean = {
        key: page[key]
        for key in ("id", "name", "access", "updated_at")
        if page.get(key) is not None
    }
    lean["body_length"] = len(body)
    lean["body_sha256"] = hashlib.sha256(body.encode()).hexdigest()[:16]
    return lean
