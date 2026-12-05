"""Validated Markdown task and comment writes shared by CLI and facade."""

import sys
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
from plane_toolchain.connection import paginated
from plane_toolchain.markdown import (
    LAYOUT,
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


class WriteSession:
    def __init__(self, call: Call):
        self.call = call

    async def task_create(
        self, project: str, name: str, priority: str, markdown: str, *, module=None, dependencies=()
    ):
        if not name.strip():
            raise UsageError("--name must not be empty")
        if priority not in {"urgent", "high", "medium", "low"}:
            raise UsageError("priority must be urgent, high, medium or low")
        html = task_body(markdown)
        if module and not is_uuid(module):
            raise UsageError("--module must be a UUID")
        refs = list(dict.fromkeys(ref.upper() for ref in dependencies))
        if any(not IDENTIFIER.fullmatch(ref) for ref in refs):
            raise UsageError("Dependencies must be identifiers such as PTC-12")
        targets = []
        for ref in refs:
            found_project, uuid = await resolve_task(self.call, project, ref, project)
            targets.append(uuid)
        if module:
            found = await self.call(
                "module",
                {"action": "retrieve", "project_id": project, "module_id": canonical(module)},
            )
            if not found or found.get("id") != canonical(module):
                raise UsageError("Module not found in project")
        warn_size(html)
        sent = {"name": name, "priority": priority, "description_html": html}
        created = await self.call("workitem", {"action": "create", "project_id": project, **sent})
        uuid = created.get("id") if isinstance(created, dict) else None
        if not uuid or not is_uuid(uuid):
            raise ReadbackError
        if (
            created.get("name") != name
            or created.get("priority") != priority
            or structure(created.get("description_html") or "") != structure(html)
        ):
            raise PartialWriteError(uuid)
        try:
            if module:
                ids = {"project_id": project, "module_id": canonical(module)}
                await self.call("module", {"action": "manage_workitems", **ids, "add_ids": uuid})
                rows = await paginated(
                    self.call, "module", {"action": "list_workitems", **ids, "fields": "id"}
                )
                if uuid not in {row.get("id") for row in rows}:
                    raise ReadbackError
            if targets:
                from plane_toolchain.cli_commands import write_relations

                await write_relations(self.call, project, uuid, targets, "blocked_by")
        except Exception:
            # The create is already committed remotely. Preserve its identity for recovery,
            # and never retry a module/relation write with an uncertain outcome.
            raise PartialWriteError(uuid) from None
        return {"id": uuid, "sequence_id": created.get("sequence_id")}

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
            updated = replace_section(html, section, replacement)
        except ValueError as error:
            raise UsageError(str(error)) from None
        warn_size(updated)
        result = await self.call(
            "workitem", {"action": "update", **ids, "description_html": updated}
        )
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
        if (
            not isinstance(result, dict)
            or not result.get("id")
            or body_text(result.get("comment_html")) != body_text(html)
        ):
            raise ReadbackError
        return result
