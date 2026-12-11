"""Lean read verbs shared by the shell CLI and MCP facade."""

from typing import Any

from plane_toolchain.cli_commands import Call, UsageError, task_reference, trim_pql_error
from plane_toolchain.connection import paginated
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.markdown import to_markdown

DEFAULT_FIELDS = "name,state,priority"
SHOW_FIELDS = "id,name,state,priority"
MAX_PAGE_SIZE = 100


def hosted_fields(fields: str) -> str:
    """Name the Markdown body `description`; `description_html` stays as a deprecated alias."""
    names = []
    for name in (part.strip() for part in fields.split(",")):
        name = "description_html" if name == "description" else name
        if name not in names:
            names.append(name)
    return ",".join(names)


class ReadSession:
    """One hosted session and its project-scoped name cache."""

    def __init__(self, call: Call):
        self.call = call
        self.names: dict[tuple[str, str], dict[str, str]] = {}
        self.loaded_names: set[tuple[str, str]] = set()

    async def _name(self, project: str, kind: str, value: Any) -> str:
        if isinstance(value, dict):
            name = value.get("name") or value.get("display_name")
            if name:
                self.names.setdefault((project, kind), {})[value.get("id", "")] = name
                return name
            value = value.get("id")
        key = (project, kind)
        if value not in self.names.get(key, {}) and key not in self.loaded_names:
            tool, action = {
                "state": ("state", "list"),
                "labels": ("label", "list"),
                "assignees": ("member", "list_project"),
            }[kind]
            if kind == "assignees":
                rows = await self.call(tool, {"action": action, "project_id": project})
                if isinstance(rows, dict):
                    rows = rows.get("results", [])
            else:
                rows = await paginated(self.call, tool, {"action": action, "project_id": project})
            self.names[key] = {
                row["id"]: row.get("name")
                or row.get("display_name")
                or row.get("first_name")
                or row["id"]
                for row in rows
            }
            self.loaded_names.add(key)
        return self.names.get(key, {}).get(value, value)

    async def _task(self, project: str, row: dict, fields: str, section=None) -> dict:
        result = {}
        for field in fields.split(","):
            field = field.strip()
            if field not in row:
                continue
            value = row[field]
            if field == "description_html":
                try:
                    result["description"] = to_markdown(value, section)
                except ValueError as error:
                    raise UsageError(str(error)) from None
            elif field == "state" and value:
                result[field] = await self._name(project, field, value)
            elif field in {"labels", "assignees"}:
                result[field] = [await self._name(project, field, item) for item in value or []]
            else:
                result[field] = value
        return result

    async def task_show(
        self, project: str, ref: str, *, fields=None, section=None, explicit=None
    ) -> dict:
        task_reference(ref)
        if section and fields is not None:
            raise UsageError("--fields cannot be combined with --section")
        fields = "description_html" if section else hosted_fields(fields or SHOW_FIELDS)
        arguments = {"fields": fields}
        expand = ",".join(f for f in ("state", "labels", "assignees") if f in fields.split(","))
        if expand:
            arguments["expand"] = expand
        if is_uuid(ref):
            arguments.update(action="retrieve", project_id=project, workitem_id=canonical(ref))
        else:
            # An explicit project is checked without a second retrieve.
            if "project" not in fields.split(","):
                arguments["fields"] += ",project"
            arguments.update(action="retrieve_by_identifier", workitem_identifier=ref.upper())
        row = await self.call("workitem", arguments)
        actual = row.get("project") or project
        actual = actual.get("id") if isinstance(actual, dict) else actual
        if (
            explicit
            and not is_uuid(ref)
            and (not row.get("project") or canonical(actual) != canonical(explicit))
        ):
            raise UsageError("Task is not in the --project given")
        return await self._task(actual, row, fields, section)

    async def _list(self, tool, arguments, complete):
        if arguments["per_page"] < 1:
            raise UsageError("per_page must be positive")
        if complete and arguments.get("cursor"):
            raise UsageError("Cannot combine --all and --cursor")
        if complete:
            return await paginated(self.call, tool, arguments)
        return trim_pql_error(await self.call(tool, arguments))

    async def task_list(
        self,
        project: str,
        *,
        fields=DEFAULT_FIELDS,
        per_page=MAX_PAGE_SIZE,
        cursor=None,
        pql=None,
        complete=False,
    ):
        fields = hosted_fields(fields)
        arguments = {
            "action": "list",
            "project_id": project,
            "fields": fields,
            "per_page": min(per_page, MAX_PAGE_SIZE),
        }
        expand = ",".join(f for f in ("state", "labels", "assignees") if f in fields.split(","))
        if expand:
            arguments["expand"] = expand
        if cursor:
            arguments["cursor"] = cursor
        if pql:
            arguments["pql"] = pql
        result = await self._list("workitem", arguments, complete)
        if isinstance(result, dict) and "error" in result and "hint" in result:
            return result
        rows = result.get("results", []) if isinstance(result, dict) else result
        converted = [await self._task(project, row, fields) for row in rows]
        return {**result, "results": converted} if isinstance(result, dict) else converted

    async def task_count(self, project: str, *, pql=None, group_by=None):
        arguments = {"action": "count", "project_id": project}
        if pql:
            arguments["pql"] = pql
        if group_by:
            arguments["group_by"] = group_by
        result = trim_pql_error(await self.call("workitem", arguments))
        if isinstance(result, dict) and "hint" in result:
            return result
        empty = isinstance(result, dict) and (
            result.get("total_count") == 0 or result.get("count") == 0
        )
        if not result or empty:
            # The hosted count reports zero for a project the key cannot see. A minimal
            # project-scoped list raises the access error instead of a false zero.
            probe = {"action": "list", "project_id": project, "fields": "id", "per_page": 1}
            await self.call("workitem", probe)
        return result

    async def page_show(self, project: str, page_id: str, *, section=None):
        page = await self.call(
            "page", {"action": "retrieve", "project_id": project, "page_id": page_id}
        )
        try:
            description = to_markdown(page.get("description_html") or "", section)
        except ValueError as error:
            raise UsageError(str(error)) from None
        return {"name": page.get("name"), "description": description}

    async def comment_list(
        self, project: str, workitem_id: str, *, per_page=MAX_PAGE_SIZE, cursor=None, complete=False
    ):
        arguments = {
            "action": "list",
            "project_id": project,
            "workitem_id": workitem_id,
            "per_page": min(per_page, MAX_PAGE_SIZE),
        }
        if cursor:
            arguments["cursor"] = cursor
        result = await self._list("workitem_comment", arguments, complete)
        rows = result.get("results", []) if isinstance(result, dict) else result
        converted = []
        for row in rows:
            item = dict(row)
            html = item.pop("comment_html", None)
            if html is not None:
                item.pop("comment_stripped", None)
                item["comment"] = to_markdown(html)
            converted.append(item)
        return {**result, "results": converted} if isinstance(result, dict) else converted
