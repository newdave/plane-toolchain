"""Validated Markdown task, comment and Page writes shared by CLI and facade."""

import asyncio
import sys
from typing import Any
from html import escape
from bs4 import BeautifulSoup
from plane_toolchain.cli_commands import (
    Call,
    UsageError,
    ReadbackError,
    PartialWriteError,
    body_text,
    resolve_task,
)
from plane_toolchain.ids import IDENTIFIER, is_uuid, canonical
from plane_toolchain.lifecycle import ConflictError
from plane_toolchain.connection import (
    ClientRefused,
    paginated,
    PageWriteError,
    PendingWriteError,
    RateLimited,
)
from plane_toolchain.markdown import (
    HTML_MESSAGE,
    LAYOUT,
    clean,
    empty_items,
    has_block_whitespace,
    looks_like_html,
    needs_repair,
    to_html,
    headings,
    check_layout,
    replace_section,
    structure,
    section_nodes,
)


def markdown_html(body: str) -> str:
    try:
        return to_html(body)
    except ValueError as error:
        raise UsageError(str(error)) from None


def task_body(body: str) -> str:
    html = markdown_html(body)
    problems = check_layout(headings(html))
    if problems:
        raise UsageError("; ".join(problems))
    for title in ("Scope", "Acceptance"):
        content = "".join(str(n) for n in section_nodes(html, title)[1:])
        if not BeautifulSoup(content, "html.parser").find(["ul", "ol"]):
            raise UsageError(title + " requires a list")
    return html


def warn_size(html: str) -> None:
    if len(body_text(html).encode("utf-8")) > 1500:
        print(
            "plane: warning: description exceeds 1,500 bytes; put narrative in a Page",
            file=sys.stderr,
        )


# Bulk repair waits out Plane's rate limit: Retry-After when Plane gives one, otherwise
# RATE_LIMIT_WAIT seconds times the attempt number, for at most RATE_LIMIT_ATTEMPTS tries.
RATE_LIMIT_ATTEMPTS = 6
RATE_LIMIT_WAIT = 15


class WriteSession:
    def __init__(self, call: Call, *, sleep=asyncio.sleep):
        self.call = call
        self.sleep = sleep

    async def task_create(
        self,
        project: str,
        name: str,
        priority: str,
        markdown: str,
        *,
        module=None,
        dependencies=(),
        parent=None,
        state=None,
        labels=(),
        assignees=(),
        start=False,
    ):
        from plane_toolchain.cli_commands import validate_create_setup
        from plane_toolchain.lifecycle import LifecycleSession

        # Plane trims a name before it stores it, so the same trimmed name is sent and compared.
        name = name.strip()
        if not name:
            raise UsageError("--name must not be empty")
        if priority not in {"urgent", "high", "medium", "low"}:
            raise UsageError("priority must be urgent, high, medium or low")
        html = task_body(markdown)
        if module and not is_uuid(module):
            raise UsageError("--module must be a UUID")
        refs = list(dict.fromkeys(ref.upper() for ref in dependencies))
        if any(not IDENTIFIER.fullmatch(ref) for ref in refs):
            raise UsageError("Dependencies must be identifiers such as PTC-12")
        labels, assignees = list(dict.fromkeys(labels)), list(dict.fromkeys(assignees))
        validate_create_setup(state, labels, assignees, start)
        parent_id = None
        if parent is not None:
            from plane_toolchain.cli_commands import resolve_parent

            parent_id = await resolve_parent(self.call, canonical(project), parent)
        targets = []
        for ref in refs:
            try:
                found_project, uuid = await resolve_task(self.call, project, ref, project)
            except UsageError:
                raise UsageError(
                    f"Dependency {ref} is not in the project the task is created in"
                ) from None
            targets.append(uuid)
        if module:
            found = await self.call(
                "module",
                {"action": "retrieve", "project_id": project, "module_id": canonical(module)},
            )
            if not found or found.get("id") != canonical(module):
                raise UsageError("Module not found in project")
        lifecycle = LifecycleSession(self.call)
        state_id = await lifecycle.names.state_id(project, state) if state else None
        if start:
            await lifecycle.state_for(project, "In Progress", "started")
        label_ids = [await lifecycle.names.label_id(project, label) for label in labels]
        member_ids = [await lifecycle.names.member_id(project, who) for who in assignees]
        label_ids, member_ids = list(dict.fromkeys(label_ids)), list(dict.fromkeys(member_ids))
        warn_size(html)
        sent = {"name": name, "priority": priority, "description_html": html}
        if parent_id:
            sent["parent"] = parent_id
        created = await self.call("workitem", {"action": "create", "project_id": project, **sent})
        uuid = created.get("id") if isinstance(created, dict) else None
        if not uuid or not is_uuid(uuid):
            raise ReadbackError
        if (
            str(created.get("name") or "").strip() != name
            or created.get("priority") != priority
            or structure(created.get("description_html") or "") != structure(html)
        ):
            raise PartialWriteError(uuid)
        ids = {"project_id": project, "workitem_id": uuid}

        async def check_parent():
            from plane_toolchain.lifecycle import identifier

            stored = created.get("parent") if "parent" in created else None
            if "parent" not in created:
                again = await self.call(
                    "workitem", {"action": "retrieve", **ids, "fields": "id,parent"}
                )
                stored = again.get("parent") if isinstance(again, dict) else None
            if canonical(identifier(stored) or "") != parent_id:
                raise ReadbackError

        async def add_to_module():
            ids = {"project_id": project, "module_id": canonical(module)}
            await self.call("module", {"action": "manage_workitems", **ids, "add_ids": uuid})
            rows = await paginated(
                self.call, "module", {"action": "list_workitems", **ids, "fields": "id"}
            )
            if uuid not in {row.get("id") for row in rows}:
                raise ReadbackError

        async def add_relations():
            from plane_toolchain.cli_commands import write_relations

            await write_relations(self.call, project, uuid, targets, "blocked_by")

        async def set_labels():
            for label_id in label_ids:
                await self.call(
                    "workitem", {"action": "manage_label", **ids, "add_label_id": label_id}
                )

        async def set_assignees():
            for member in member_ids:
                await self.call(
                    "workitem", {"action": "manage_assignee", **ids, "add_user_id": member}
                )

        # Each step runs once, in this order. The create is already committed remotely, so a
        # failing step reports the identity, the step with an unknown outcome and the steps
        # not attempted; a module or relation write with an uncertain outcome is never retried.
        steps = [
            ("parent", parent_id, check_parent),
            ("module", module, add_to_module),
            ("dependencies", targets, add_relations),
            ("state", state_id, lambda: lifecycle.update(ids, {"state": state_id})),
            ("labels", label_ids, set_labels),
            ("assignees", member_ids, set_assignees),
            ("start", start, lambda: lifecycle.start(project, uuid)),
        ]
        steps = [(name, run) for name, wanted, run in steps if wanted]
        for index, (name, run) in enumerate(steps):
            try:
                await run()
            except Exception:
                pending = [later for later, _ in steps[index + 1 :]]
                raise PartialWriteError(uuid, [name], pending) from None
        result = {"id": uuid, "sequence_id": created.get("sequence_id")}
        if parent_id:
            result["parent"] = parent_id
        if state_id or label_ids or member_ids or start:
            result.update(await self.stored_setup(ids, state_id, label_ids, member_ids, start))
        return result

    async def stored_setup(self, ids, state_id, label_ids, member_ids, start):
        """Read the new task back and return the state, labels and assignees it now holds."""
        from plane_toolchain.cli_commands import member_view
        from plane_toolchain.lifecycle import identifier, labels as label_set

        fields = ["state", "start_date"] if state_id or start else []
        fields += (["labels"] if label_ids else []) + (["assignees"] if member_ids else [])
        try:
            item = await self.call(
                "workitem", {"action": "retrieve", **ids, "fields": ",".join(["id", *fields])}
            )
            if not isinstance(item, dict) or any(field not in item for field in fields):
                raise ReadbackError
            missing = (
                ({canonical(i) for i in label_ids} - {canonical(i) for i in label_set(item)})
                if label_ids
                else set()
            )
            people = {canonical(identifier(v)) for v in item.get("assignees") or []}
            if missing or {canonical(i) for i in member_ids} - people:
                raise ReadbackError
            if state_id and canonical(identifier(item["state"]) or "") != canonical(state_id):
                raise ReadbackError
            if start and not item.get("start_date"):
                raise ReadbackError
        except Exception:
            raise PartialWriteError(ids["workitem_id"], ["readback"]) from None
        stored = {field: item[field] for field in fields}
        if "state" in stored:
            stored["state"] = identifier(stored["state"])
        if "labels" in stored:
            stored["labels"] = sorted(label_set(item))
        if "assignees" in stored:
            stored["assignees"] = [member_view(v) for v in stored["assignees"] or []]
        return stored

    async def task_update_section(
        self, project: str, ref: str, section: str, markdown: str, *, explicit=None
    ):
        replacement = markdown_html(markdown)
        allowed = {title.casefold(): title for title, _ in LAYOUT}
        if section.casefold() not in allowed:
            raise UsageError("Unknown heading: " + section)
        section = allowed[section.casefold()]
        soup = BeautifulSoup(replacement, "html.parser")
        if soup.find(["h1", "h2"]):
            raise UsageError("Section body must not contain level-1 or level-2 headings")
        if section in {"Scope", "Acceptance"} and not soup.find(["ul", "ol"]):
            raise UsageError(section + " requires a list")
        project, uuid = await resolve_task(self.call, project, ref, explicit)
        ids = {"project_id": project, "workitem_id": uuid}
        old = await self.call(
            "workitem", {"action": "retrieve", **ids, "fields": "description_html"}
        )
        html = old.get("description_html") or ""
        problems = check_layout(headings(html), required=False)
        if problems:
            raise UsageError("; ".join(problems))
        try:
            nodes = section_nodes(html, section)
            if nodes[0].name != "h2":
                raise UsageError("Task section must be a level-2 heading: " + section)
            # Cleaning the whole body also repairs empty items elsewhere in the task.
            updated = clean(replace_section(html, section, replacement))
        except ValueError as error:
            raise UsageError(str(error)) from None
        warn_size(updated)
        return await self._replace_body(ids, html, updated)

    async def task_repair(self, project: str, ref: str, *, explicit=None):
        """Remove the empty list items and paragraphs Plane's editor made from whitespace.

        A body whose only damage is whitespace between blocks is repaired too: it shows no
        empty bullets yet, but Plane's editor adds them as soon as the task is opened.
        """
        project, uuid = await resolve_task(self.call, project, ref, explicit)
        found = await self._repair_one({"project_id": project, "workitem_id": uuid}, self.call)
        return {"id": uuid, "repaired": found is not None, **(found or {})}

    async def task_repair_bulk(
        self, project: str, *, every_project=False, apply=False, explicit=None
    ):
        """Find, and with apply repair, every damaged task in one project or the workspace.

        Without apply nothing is written. Each task is read again before it is written, so a
        task repaired or edited since the list was read is handled correctly. Rate-limited
        calls wait and are sent again, because Plane refuses them before acting on them. A task
        that still fails is reported, and the run continues with the next one.
        """
        call = self._patient
        if every_project:
            projects = await self._all_pages(call, "project", {"action": "list"})
        else:
            project = canonical(explicit or project)
            projects = [await call("project", {"action": "retrieve", "project_id": project})]
        checked, affected, failed, repaired = 0, [], [], 0
        for entry in projects:
            rows = await paginated(
                call,
                "workitem",
                {
                    "action": "list",
                    "project_id": entry["id"],
                    "fields": "id,sequence_id,description_html",
                },
            )
            for row in rows:
                checked += 1
                html = row.get("description_html") or ""
                if not needs_repair(html):
                    continue
                ref = f"{entry.get('identifier', entry['id'])}-{row.get('sequence_id')}"
                affected.append(ref)
                if not apply:
                    continue
                ids = {"project_id": entry["id"], "workitem_id": row["id"]}
                try:
                    if await self._repair_one(ids, call) is not None:
                        repaired += 1
                # One failing task must not stop the run; each failure is reported by name.
                except Exception as error:  # noqa: BLE001
                    failed.append({"task": ref, "error": str(error) or type(error).__name__})
        return {
            "scope": "workspace" if every_project else "project",
            "applied": bool(apply),
            "projects": len(projects),
            "checked": checked,
            "affected": affected,
            "repaired": repaired,
            "failed": failed,
        }

    async def _repair_one(self, ids: dict, call):
        """Repair one task from a fresh read; None when it needs nothing."""
        old = await call("workitem", {"action": "retrieve", **ids, "fields": "description_html"})
        html = (old.get("description_html") if isinstance(old, dict) else None) or ""
        if not needs_repair(html):
            return None
        result = await self._replace_body(ids, html, clean(html), call=call)
        if needs_repair(result.get("description_html") or ""):
            raise ReadbackError
        return {
            "empty_list_items_removed": empty_items(html),
            "whitespace_compacted": has_block_whitespace(html),
        }

    async def _patient(self, name, arguments):
        """Call the hosted tool, waiting out Plane's rate limit (HTTP 429) a few times.

        Plane refuses a rate-limited request before acting on it, so the same call can be
        repeated. Every other error is raised at once.
        """
        for attempt in range(RATE_LIMIT_ATTEMPTS):
            try:
                return await self.call(name, arguments)
            except RateLimited as error:
                if attempt == RATE_LIMIT_ATTEMPTS - 1:
                    raise
                await self.sleep(error.retry_after or RATE_LIMIT_WAIT * (attempt + 1))

    @staticmethod
    async def _all_pages(call, name, arguments):
        """Follow a list's cursors without sending paging arguments the tool may not take."""
        rows, seen, cursor = [], set(), None
        while True:
            data = await call(name, dict(arguments, cursor=cursor) if cursor else arguments)
            if isinstance(data, list):
                return rows + data
            rows.extend(data["results"])
            cursor = data.get("next_cursor")
            if not data.get("next_page_results") or not cursor or cursor in seen:
                return rows
            seen.add(cursor)

    async def _replace_body(self, ids: dict, html: str, updated: str, *, call=None):
        call = call or self.call
        # The hosted update takes no version precondition, so reread right before the write
        # and refuse when another client changed the body after it was read.
        latest = await call("workitem", {"action": "retrieve", **ids, "fields": "description_html"})
        if not isinstance(latest, dict) or (latest.get("description_html") or "") != html:
            raise ConflictError(
                "Task description changed since it was read; read it again and repeat the edit"
            )
        result = await call("workitem", {"action": "update", **ids, "description_html": updated})
        if not isinstance(result, dict) or structure(
            result.get("description_html") or ""
        ) != structure(updated):
            raise ReadbackError
        return result

    async def comment_add(self, project: str, ref: str, body: str, *, markdown=True, explicit=None):
        html = markdown_html(body) if markdown else body
        project, uuid = await resolve_task(self.call, project, ref, explicit)
        result = await self.call(
            "workitem_comment",
            {"action": "create", "project_id": project, "workitem_id": uuid, "comment_html": html},
        )

        def added(comment: Any) -> bool:
            return (
                isinstance(comment, dict)
                and bool(comment.get("id"))
                and body_text(comment.get("comment_html")) == body_text(html)
            )

        if not added(result):
            # A response that names the comment but not its body is settled by one retrieve. A
            # response with no id cannot be looked up, so it is a read-back error.
            found = result.get("id") if isinstance(result, dict) else None
            if not found or not is_uuid(str(found)):
                raise ReadbackError
            result = await self.call(
                "workitem_comment",
                {
                    "action": "retrieve",
                    "project_id": project,
                    "workitem_id": uuid,
                    "comment_id": canonical(found),
                },
            )
            if not added(result):
                raise ReadbackError
        return {key: result[key] for key in ("id", "created_at") if result.get(key) is not None}

    async def comment_update(
        self, project: str, ref: str, comment_id: str, body: str, *, explicit=None
    ):
        if not is_uuid(comment_id):
            raise UsageError("Comment must be a UUID")
        if looks_like_html(body):
            raise UsageError(HTML_MESSAGE)
        if not body.strip():
            raise UsageError("Comment body must not be empty")
        html = markdown_html(body)
        project, uuid = await resolve_task(self.call, project, ref, explicit)
        ids = {
            "project_id": project,
            "workitem_id": uuid,
            "comment_id": canonical(comment_id),
        }

        async def stored(action: str, **extra: Any) -> Any:
            try:
                return await self.call("workitem_comment", {"action": action, **ids, **extra})
            except ClientRefused as refused:
                if refused.status == 404:
                    # Plane answers 404 for a comment of another task as well, so say only that
                    # it is not on this task.
                    raise UsageError(
                        "Comment not found on this task; nothing was changed"
                    ) from None
                raise

        def matches(comment: Any) -> bool:
            return (
                isinstance(comment, dict)
                and canonical(str(comment.get("id") or "")) == ids["comment_id"]
                and body_text(comment.get("comment_html")) == body_text(html)
            )

        result = await stored("update", comment_html=html)
        if not matches(result):
            # A response that names the comment but not its body is settled by one retrieve.
            if not isinstance(result, dict) or not result.get("id"):
                raise ReadbackError
            result = await stored("retrieve")
            if not matches(result):
                raise ReadbackError
        return {key: result[key] for key in ("id", "updated_at") if result.get(key) is not None}

    async def page_patch(
        self, project: str, page_id: str, body: str, *, section=None, append_section=None
    ) -> str:
        if not is_uuid(page_id):
            raise UsageError("Page must be a UUID")
        if (section is None) == (append_section is None):
            raise UsageError("Choose exactly one section to replace or append")
        title = section if section is not None else append_section
        if not isinstance(title, str) or not title.strip():
            raise UsageError("Section heading must not be empty")
        if not body.strip():
            raise UsageError("Markdown section body must not be empty")
        replacement = markdown_html(body)
        ids = {"project_id": project, "page_id": canonical(page_id)}
        old = await self.call("page", {"action": "retrieve", **ids})
        if not isinstance(old, dict):
            raise UsageError("Page not found")
        if old.get("is_locked"):
            raise UsageError("Page is locked")
        if old.get("archived_at"):
            raise UsageError("Page is archived")
        if not isinstance(old.get("description_html"), str):
            raise UsageError("Page has no HTML body")
        html = old["description_html"]
        if section is not None:
            try:
                updated = replace_section(html, title, replacement)
            except ValueError as error:
                raise UsageError(str(error)) from None
        else:
            soup = BeautifulSoup(html, "html.parser")
            if any(
                heading.get_text(" ", strip=True).casefold() == title.strip().casefold()
                for heading in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
            ):
                raise UsageError("Section already exists: " + title)
            updated = html + "<h2>" + escape(title.strip()) + "</h2>" + replacement
        # The hosted update takes no version precondition, so reread right before the write
        # and refuse when another client changed the Page after it was read.
        latest = await self.call("page", {"action": "retrieve", **ids})
        if (
            not isinstance(latest, dict)
            or latest.get("description_html") != html
            or latest.get("updated_at") != old.get("updated_at")
        ):
            raise ConflictError("Page changed since it was read; read it again and repeat the edit")
        try:
            result = await self.call(
                "page", {"action": "update", **ids, "description_html": updated}
            )
        except Exception as error:
            reason = (
                str(error)
                if isinstance(error, PageWriteError)
                else "Page update failed, remote outcome must be checked"
            )
            raise PendingWriteError(reason, body) from None

        def patched(page: Any) -> bool:
            return (
                isinstance(page, dict)
                and isinstance(page.get("description_html"), str)
                and canonical(str(page.get("id") or "")) == ids["page_id"]
                and structure(page["description_html"]) == structure(updated)
            )

        if not patched(result):
            # An empty or partial response proves nothing, so one retrieve decides (decision 0009).
            result = await self.call("page", {"action": "retrieve", **ids})
            if not patched(result):
                raise ReadbackError
        stored = result["description_html"]
        return (
            f"Page {ids['page_id']} patched: {len(html.encode())} -> {len(stored.encode())} bytes"
        )

    async def page_create(
        self, project: str, name: str, body: str, *, parent_id=None, access=1, markdown=True
    ) -> dict:
        if not name.strip():
            raise UsageError("--name must not be empty")
        if parent_id is not None and not is_uuid(parent_id):
            raise UsageError("--parent must be a Page UUID")
        if access not in (0, 1):
            raise UsageError("Page access must be 0 or 1")
        html = markdown_html(body) if markdown else body
        if not body_text(html):
            raise UsageError("Page body must not be empty")
        arguments = {
            "action": "create",
            "project_id": project,
            "name": name,
            "description_html": html,
            "access": access,
        }
        if parent_id is not None:
            arguments["parent_id"] = canonical(parent_id)

        def created(page: Any) -> bool:
            page_id = page.get("id") if isinstance(page, dict) else None
            return not (
                not page_id
                or not is_uuid(page_id)
                or str(page.get("name") or "").strip() != name.strip()
                or page.get("access") != access
                or not isinstance(page.get("description_html"), str)
                or structure(page["description_html"]) != structure(html)
                or (parent_id is not None and page.get("parent_id") != canonical(parent_id))
            )

        result = await self.call("page", arguments)
        if not created(result):
            # A response that names the Page but omits a value is settled by one retrieve. A
            # response with no id cannot be looked up, so it is a read-back error.
            found = result.get("id") if isinstance(result, dict) else None
            if not found or not is_uuid(str(found)):
                raise ReadbackError
            result = await self.call(
                "page", {"action": "retrieve", "project_id": project, "page_id": canonical(found)}
            )
            if not created(result):
                raise ReadbackError
        page_id = result["id"]
        return {
            "id": canonical(page_id),
            "name": result["name"],
            "access": access,
            "parent_id": result.get("parent_id"),
        }
