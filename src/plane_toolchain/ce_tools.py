"""Explicit compatibility tools for Plane CE's supported public relations API.

Run this file as the hosted MCP entry point. Official tools remain available;
CE tools use the same request authentication, SDK and backend permissions.
"""

# Dependencies below exist in the hosted Plane MCP image, not this toolchain's environment.
# pyright: reportMissingImports=false

import asyncio
import hashlib
import os
import re
from datetime import datetime
from typing import Literal
from uuid import UUID

DEPENDENCIES = (
    "blocking",
    "blocked_by",
    "start_before",
    "start_after",
    "finish_before",
    "finish_after",
)


def canonical_uuid(value):
    """Return the canonical lowercase hyphenated form; UUID() also accepts braces, urn: and hex."""
    if not isinstance(value, str):
        raise ValueError("Expected a UUID string")
    return str(UUID(value))


def sdk_private(resource, name):
    """Fetch a private SDK method, failing clearly if an SDK upgrade removed it."""
    method = getattr(resource, name, None)
    if not callable(method):
        raise RuntimeError(
            f"Plane SDK {type(resource).__name__} has no {name}(); "
            "SDK changed, retest ce_tools before upgrading"
        )
    return method


def bind_host(env):
    """Bind host from FASTMCP_HOST; default 0.0.0.0 because the container must listen publicly."""
    host = env.get("FASTMCP_HOST", "").strip() or "0.0.0.0"
    if not re.fullmatch(r"[A-Za-z0-9._:\-]+", host):
        raise ValueError("FASTMCP_HOST must be a bare host name or address")
    return host


def bind_port(env):
    """Port from FASTMCP_PORT: an integer 1..65535, default 8211."""
    raw = env.get("FASTMCP_PORT", "").strip() or "8211"
    if not re.fullmatch(r"[0-9]{1,5}", raw) or not 1 <= int(raw) <= 65535:
        raise ValueError("FASTMCP_PORT must be an integer from 1 to 65535")
    return int(raw)


def relation_result(response):
    """Translate CE issue IDs into the MCP dependency response contract.

    CE relations are workspace-wide, so a row may name an issue in another project.
    Rows keep their own project_id and are not filtered: only ids are returned, never
    content, and reading the issue still needs that project's membership.
    """
    # SDK's legacy response model expects strings, while CE v1.4.3 returns
    # issue_id/project_id objects. Decode its public API payload directly.
    data = response if isinstance(response, dict) else response.model_dump()
    groups = {}
    for kind, rows in data.items():
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Malformed relation group")
        groups[kind] = [
            {"id": row.get("issue_id"), "project_id": row.get("project_id")} for row in rows
        ]
        if any(not row["id"] for row in groups[kind]):
            raise ValueError("Missing relation identity")
    return {
        "dependencies": {kind: groups.get(kind, []) for kind in DEPENDENCIES},
        "custom": {kind: groups.get(kind, []) for kind in ("duplicate", "relates_to")},
    }


CE_PAGE_DESCRIPTION = """Plane CE project Pages: list, retrieve, create, update.

Create and update validate HTML and use Plane Live to generate the editor document.
access (create only): 0 public within project, 1 private (default). Project membership
and private-page permissions are enforced by the backend with the caller's API key.
Retrieve/list before creating to avoid duplicate pages after an uncertain write.

update replaces the whole body of page_id with description_html and changes nothing
else: name and access are refused on update, before any request. Pass
expected_updated_at exactly as returned by retrieve; a changed page is refused (409).
Locked and archived pages are refused. update requires force=true because it
disconnects everyone editing the page in Live first; unsaved edits from the last
few seconds may be lost. The replaced body is kept as a page version.
After the write the tool waits the backend's late_store_check seconds (about 12), retrieves
the page and compares its body digest. The result carries late_store: "unchanged"; if the
page changed after the update (usually an open editor's late save), the tool fails naming
the page: retrieve it and compare the content before retrying.
"""


def page_request(action, project_id, page_id):
    """Keep Pages compatibility explicit and project scoped."""
    project_id = canonical_uuid(project_id)
    if action not in {"list", "retrieve", "create", "update"}:
        raise ValueError("CE Pages supports list, retrieve, create and update only")
    path = f"{project_id}/ce-pages"
    if action in {"retrieve", "update"}:
        path += "/" + canonical_uuid(page_id)
    return path


def page_update_body(description_html, expected_updated_at, force, name="", access=None):
    """Request body for a whole-body Page update; the backend validates it again.

    Fields update cannot apply are refused, never dropped, so a caller cannot believe they
    changed. An empty name and access None mean "not supplied".
    """
    supplied = (("name", name != ""), ("access", access is not None))
    unsupported = [field for field, given in supplied if given]
    if unsupported:
        raise ValueError(
            f"update cannot change {' or '.join(unsupported)}; it replaces only the whole "
            "body (description_html)"
        )
    if not isinstance(expected_updated_at, str) or not expected_updated_at:
        raise ValueError("update requires expected_updated_at from retrieve")
    # An empty body would wipe the page; create may still be empty, update may not.
    if not isinstance(description_html, str) or not description_html.strip():
        raise ValueError("update requires a non-empty description_html")
    return {
        "description_html": description_html,
        "expected_updated_at": expected_updated_at,
        "force": force,
    }


INTAKE_STATUSES = (-1, 0, 1, 2)


def intake_decide_body(status, snoozed_till, duplicate_to):
    """Top-level body for CE intake-issues/<id>/ PATCH (IntakeIssueUpdateSerializer fields).

    status: -1 rejected, 0 snoozed (needs snoozed_till), 1 accepted, 2 duplicate (needs
    duplicate_to, a work item UUID). Fields not needed by the status are refused, not dropped.
    """
    if isinstance(status, bool) or status not in INTAKE_STATUSES:
        raise ValueError(
            "status must be one of -1 (rejected), 0 (snoozed), 1 (accepted), 2 (duplicate)"
        )
    if status == 0 and not snoozed_till:
        raise ValueError("status 0 (snoozed) requires snoozed_till")
    if status != 0 and snoozed_till:
        raise ValueError("snoozed_till is only valid with status 0")
    if status == 0:
        try:
            if not isinstance(snoozed_till, str):
                raise ValueError
            datetime.fromisoformat(snoozed_till.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("snoozed_till must be an ISO 8601 date or datetime") from None
    if status == 2 and not duplicate_to:
        raise ValueError("status 2 (duplicate) requires duplicate_to")
    if status != 2 and duplicate_to:
        raise ValueError("duplicate_to is only valid with status 2")
    body = {"status": status}
    if status == 0:
        body["snoozed_till"] = snoozed_till
    if status == 2:
        body["duplicate_to"] = canonical_uuid(duplicate_to)
    return body


def intake_path(workspace, project_id, workitem_id):
    """Plain CE detail path; never the unrouted .../status suffix."""
    return (
        f"{workspace}/projects/{canonical_uuid(project_id)}"
        f"/intake-issues/{canonical_uuid(workitem_id)}"
    )


def decide_intake(intake, workspace, project_id, workitem_id, status, snoozed_till, duplicate_to):
    """Precheck access, PATCH the decision, reread, and fail if the status did not change.

    CE applies intake fields only for project admins and silently ignores them for
    others, so the reread is compared with the request rather than trusted.
    """
    body = intake_decide_body(status, snoozed_till, duplicate_to)
    path = intake_path(workspace, project_id, workitem_id)
    sdk_private(intake, "_get")(path)
    sdk_private(intake, "_patch")(path, body)
    record = sdk_private(intake, "_get")(path)
    if not isinstance(record, dict):
        record = record.model_dump()
    if record.get("status") != body["status"]:
        raise RuntimeError(
            "Intake status was not changed; CE needs project admin to decide intake items"
        )
    return record


MAX_LATE_STORE_SECONDS = 60


async def confirm_late_store(result, retrieve, sleep):
    """Wait out Live's store debounce, then check the update survived.

    result is the backend's update response; retrieve is an async callable returning the
    page; sleep is asyncio.sleep or a test stand-in. A backend without late_store_check
    (older payload) is returned unchanged. A body digest that differs from the hint means
    the page changed after the update (usually Live's late store, possibly a later
    legitimate edit); the error names the page id only.
    """
    hint = result.get("late_store_check") if isinstance(result, dict) else None
    if not isinstance(hint, dict):
        return result
    seconds = hint.get("seconds")
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ValueError("Backend sent an invalid late_store_check")
    await sleep(min(max(seconds, 0), MAX_LATE_STORE_SECONDS))
    page = await retrieve()
    html = page.get("description_html") if isinstance(page, dict) else None
    if hashlib.sha256((html or "").encode()).hexdigest() != hint.get("html_sha256"):
        # Usually Live's late store replaced the update, but it may be a legitimate later
        # edit; a blind retry would then fail with 409 or overwrite that edit.
        raise RuntimeError(
            f"Page {result.get('id')} changed after the update, probably an open editor's "
            "late save; retrieve it and compare the content before retrying"
        )
    return {**result, "late_store": "unchanged"}


async def sdk_call(function, *args):
    """Run a blocking SDK call in a thread; the one place SDK calls leave the event loop."""
    return await asyncio.to_thread(function, *args)


async def run_page_action(client, workspace, path, action, project_id, fields):
    """Run a ce_page action; every blocking SDK call runs in a thread, off the event loop."""
    await sdk_call(client.projects.retrieve, workspace, project_id)
    endpoint = f"{workspace}/projects/{path}"
    if action == "create":
        return await sdk_call(
            sdk_private(client.pages, "_post"),
            endpoint,
            {
                "name": fields["name"],
                "description_html": fields["description_html"],
                "access": 1 if fields["access"] is None else fields["access"],
            },
        )
    if action == "update":
        result = await sdk_call(sdk_private(client.pages, "_patch"), endpoint, fields["update"])
        return await confirm_late_store(
            result,
            lambda: sdk_call(sdk_private(client.pages, "_get"), endpoint),
            asyncio.sleep,
        )
    return await sdk_call(sdk_private(client.pages, "_get"), endpoint)


def _relations(client, workspace, relation_model, action, project_id, workitem_id, targets, kind):
    """Blocking body of ce_workitem_relation (after list_definitions); runs in one thread."""
    project_id = canonical_uuid(project_id)
    workitem_id = canonical_uuid(workitem_id)
    # Verify project-scoped access before using CE's workspace-wide relation
    # query. Never use a supplied issue ID to bypass project membership.
    client.work_items.retrieve(workspace, project_id, workitem_id)
    if action == "create":
        targets = list(dict.fromkeys(canonical_uuid(t) for t in targets or []))
        if not targets or len(targets) > 100 or workitem_id in targets:
            raise ValueError("Expected one to 100 distinct non-self dependencies")
        for target in targets:
            client.work_items.retrieve(workspace, project_id, target)
        client.work_items.relations.create(
            workspace,
            project_id,
            workitem_id,
            relation_model(relation_type=kind, issues=targets),
        )
    return relation_result(
        sdk_private(client.work_items.relations, "_get")(
            f"{workspace}/projects/{project_id}/work-items/{workitem_id}/relations"
        )
    )


async def run_relation_action(
    client, workspace, relation_model, action, project_id, workitem_id, workitem_ids, relation_type
):
    """Run a ce_workitem_relation action; relation_model is the SDK's CreateWorkItemRelation."""
    if action == "list_definitions":
        return {"built_in_dependencies": list(DEPENDENCIES), "custom_definitions": []}
    return await sdk_call(
        _relations,
        client,
        workspace,
        relation_model,
        action,
        project_id,
        workitem_id,
        workitem_ids,
        relation_type,
    )


async def run_intake_action(
    client, workspace, action, project_id, workitem_id, status, snoozed_till, duplicate_to
):
    """Run a ce_intake action against client.intake."""
    if action != "decide":
        raise ValueError("ce_intake supports decide only")
    return await sdk_call(
        decide_intake,
        client.intake,
        workspace,
        project_id,
        workitem_id,
        status,
        snoozed_till,
        duplicate_to,
    )


async def run_ce_page(
    client,
    workspace,
    action,
    project_id,
    page_id,
    name,
    description_html,
    access,
    expected_updated_at,
    force,
):
    """Validate a ce_page request, then run it; update fields are checked before any request."""
    path = page_request(action, project_id, page_id)
    project_id = canonical_uuid(project_id)
    update = None
    if action == "update":
        update = page_update_body(description_html, expected_updated_at, force, name, access)
    return await run_page_action(
        client,
        workspace,
        path,
        action,
        project_id,
        dict(
            name=name,
            description_html=description_html,
            access=access,
            expected_updated_at=expected_updated_at,
            force=force,
            update=update,
        ),
    )


def main():
    from plane.models.work_items import CreateWorkItemRelation
    from plane_mcp.client import get_plane_client_context
    from plane_mcp.server import get_header_mcp

    server = get_header_mcp()

    @server.tool(name="ce_workitem_relation")
    async def ce_workitem_relation(
        action: Literal["list_definitions", "list", "create"],
        project_id: str = "",
        workitem_id: str = "",
        workitem_ids: list[str] | None = None,
        relation_type: Literal[
            "blocking", "blocked_by", "start_before", "start_after", "finish_before", "finish_after"
        ] = "blocked_by",
    ) -> dict:
        """Plane CE public relations API.

        Additive dependencies only; no custom definitions or deletion.

        list_definitions returns built-in types. list returns dependencies and legacy
        duplicate/relates_to groups. create sets direction from workitem_id's perspective.
        All operations retain official MCP API-key authentication and backend permissions.
        """
        client, workspace = await sdk_call(get_plane_client_context)
        return await run_relation_action(
            client,
            workspace,
            CreateWorkItemRelation,
            action,
            project_id,
            workitem_id,
            workitem_ids,
            relation_type,
        )

    @server.tool(name="ce_intake")
    async def ce_intake(
        action: Literal["decide"],
        project_id: str,
        workitem_id: str,
        status: int,
        snoozed_till: str = "",
        duplicate_to: str = "",
    ) -> dict:
        """Plane CE intake decision (the official intake update calls an unrouted /status path).

        decide sets status on an intake record: -1 rejected, 0 snoozed (needs snoozed_till,
        ISO 8601 datetime), 1 accepted, 2 duplicate (needs duplicate_to, a work item UUID).
        workitem_id is the intake record's issue id (its work item id), as listed by intake.
        Sends a plain PATCH to intake-issues/<id>/ with the caller's API key; CE allows it
        for project admins only. Returns the reread intake record.
        """
        client, workspace = await sdk_call(get_plane_client_context)
        return await run_intake_action(
            client, workspace, action, project_id, workitem_id, status, snoozed_till, duplicate_to
        )

    @server.tool(name="ce_page", description=CE_PAGE_DESCRIPTION)
    async def ce_page(
        action: Literal["list", "retrieve", "create", "update"],
        project_id: str,
        page_id: str = "",
        name: str = "",
        description_html: str = "",
        access: int | None = None,
        expected_updated_at: str = "",
        force: bool = False,
    ) -> dict | list:
        client, workspace = await sdk_call(get_plane_client_context)
        return await run_ce_page(
            client,
            workspace,
            action,
            project_id,
            page_id,
            name,
            description_html,
            access,
            expected_updated_at,
            force,
        )

    server.run(
        transport="streamable-http",
        host=bind_host(os.environ),
        port=bind_port(os.environ),
        path="/http/api-key/mcp",
        stateless_http=True,
    )


if __name__ == "__main__":
    main()
