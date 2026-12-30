"""Lean read verbs shared by the shell CLI and MCP facade."""

from typing import Any

from plane_toolchain.command_support import task_reference
from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import Call
from plane_toolchain.connection import ToolError, TransportError, paginated
from plane_toolchain.ids import COUNT_GROUPS, canonical, is_uuid
from plane_toolchain.markdown import to_markdown
from plane_toolchain.names import NameResolver


PQL_HINT = "The PQL query was rejected; call task pql for the syntax."


def trim_pql_error(result: Any) -> Any:
    """Replace the PQL reference a failed query carries with the error and a short hint."""
    if not isinstance(result, dict) or "pql_reference" not in result:
        return result
    trimmed = {key: value for key, value in result.items() if key != "pql_reference"}
    trimmed["hint"] = PQL_HINT
    if not trimmed.get("results"):
        trimmed.pop("results", None)
    return trimmed


DEFAULT_FIELDS = "name,state,priority"
SHOW_FIELDS = "id,name,state,priority"
ARCHIVED_FIELDS = "name,state,priority,archived_at"
MAX_PAGE_SIZE = 100
MAX_SHOW_REFS = 10
MAX_TYPE_PAGES = 20
TYPE_FIELDS = ("name", "description", "is_active")
HISTORY_FIELDS = ("created_at", "verb", "field", "old_value", "new_value", "comment")
PQL_DETAILS = ("brief", "full")


def hosted_fields(fields: str) -> str:
    """Name the Markdown body `description`; `description_html` stays as a deprecated alias."""
    names = []
    for name in (part.strip() for part in fields.split(",")):
        name = "description_html" if name == "description" else name
        if name not in names:
            names.append(name)
    return ",".join(names)


def member_row(row: dict) -> dict:
    """Keep a member's id, display name and role. Emails and every other field stay out.

    A display name that looks like an email address is replaced by the first name, so a member
    who used their address as a name still leaks nothing."""
    name = row.get("display_name")
    if not name or "@" in name:
        name = row.get("first_name") or None
    lean = {"id": row.get("id"), "name": name, "role": row.get("role_slug") or row.get("role")}
    return {key: value for key, value in lean.items() if value is not None}


def type_row(row: dict) -> dict:
    """Keep a work item type's id, name, description and active flag; an inactive type keeps false."""
    lean = {"id": row.get("id")} | {name: row.get(name) for name in TYPE_FIELDS}
    return {key: value for key, value in lean.items() if value is not None and value != ""}


def list_result(hosted: Any, rows: list) -> Any:
    """Shape one page of a list as `results`, `total_count` and, when more exist, `next_cursor`.

    The hosted paging envelope carries many more fields. `next_page_results` alone says whether
    another page exists, because the hosted `next_cursor` stays set on the last page. A complete
    read has no envelope and stays the plain list of rows."""
    if not isinstance(hosted, dict):
        return rows
    total = next(
        (hosted[k] for k in ("total_count", "total_results", "count") if k in hosted), None
    )
    result = {"results": rows, "total_count": len(rows) if total is None else total}
    if hosted.get("next_page_results") and hosted.get("next_cursor"):
        result["next_cursor"] = hosted["next_cursor"]
    return result


def sparse(stored: Any, identity: str, fields: tuple[str, ...]) -> dict:
    """Keep the id and each wanted field that holds a value; refuse a response for another object."""
    if not isinstance(stored, dict) or canonical(str(stored.get("id"))) != canonical(identity):
        raise UsageError("The hosted response did not return the requested object")
    return {"id": stored["id"]} | {name: stored[name] for name in fields if stored.get(name)}


class ReadSession:
    """One hosted session and its project-scoped name cache."""

    def __init__(self, call: Call, names: NameResolver | None = None):
        self.call = call
        self.resolver = names or NameResolver(call)

    async def _name(self, project: str, kind: str, value: Any) -> str:
        return await self.resolver.display(project, kind, value)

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
        self, project: str, ref: str | list[str], *, fields=None, section=None, explicit=None
    ) -> dict:
        if section and fields is not None:
            raise UsageError("--fields cannot be combined with --section")
        if isinstance(ref, list):
            return await self._task_show_many(project, ref, fields, section, explicit)
        task_reference(ref)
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

    async def _task_show_many(self, project, refs, fields, section, explicit) -> dict:
        """Read each reference in turn so every request passes through the shared rate budget.

        A reference that is malformed or cannot be read becomes an error entry and never
        stops the others."""
        if not refs:
            raise UsageError("ref must contain at least one task")
        if len(refs) > MAX_SHOW_REFS:
            raise UsageError(f"task show reads at most {MAX_SHOW_REFS} tasks in one call")
        tasks = []
        for ref in refs:
            try:
                task = await self.task_show(
                    project, ref, fields=fields, section=section, explicit=explicit
                )
                tasks.append({"ref": ref, **task})
            except TransportError:
                # The connection is gone, so the other tasks would fail too.
                raise
            except (UsageError, ToolError) as error:
                tasks.append({"ref": ref, "error": str(error)})
        return {"tasks": tasks}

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
        action="list",
    ):
        fields = hosted_fields(fields)
        arguments = {
            "action": action,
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
        return list_result(result, converted)

    async def archived_tasks(
        self,
        project: str,
        *,
        fields=ARCHIVED_FIELDS,
        per_page=MAX_PAGE_SIZE,
        cursor=None,
        pql=None,
        complete=False,
    ):
        """List the project's archived tasks as task list rows; archived_at shows when each left."""
        return await self.task_list(
            project,
            fields=fields,
            per_page=per_page,
            cursor=cursor,
            pql=pql,
            complete=complete,
            action="list_archived",
        )

    async def task_count(self, project: str, *, pql=None, group_by=None):
        arguments = {"action": "count", "project_id": project}
        if pql:
            arguments["pql"] = pql
        if group_by:
            # Other verbs call this field state, so accept that name here too.
            group = "state_id" if group_by == "state" else group_by
            if group not in COUNT_GROUPS:
                raise UsageError(
                    f"Unknown group_by {group_by!r}. Use one of: {', '.join(COUNT_GROUPS)}"
                )
            arguments["group_by"] = group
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
        return {"name": page.get("name"), "body": description}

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
        converted = [await self.comment_row(project, row) for row in rows]
        return list_result(result, converted)

    async def comment_row(self, project: str, row: dict) -> dict:
        """Keep a comment's id, Markdown body, creation time and the author's display name."""
        lean = {
            "id": row.get("id"),
            "comment": to_markdown(row["comment_html"]) if row.get("comment_html") else None,
            "created_at": row.get("created_at"),
        }
        author = row.get("actor") or row.get("created_by")
        if author:
            lean["author"] = await self._name(project, "assignees", author)
        return {key: value for key, value in lean.items() if value is not None}

    async def task_search(self, project: str, query: str) -> dict:
        """Search task names and keep only results whose own project is the configured one.

        The hosted search takes no project, page size or cursor, and ignores fields, so it
        searches the whole workspace and returns one fixed set of rows. Each row names its
        project, and a row that does not name this project, or names none, is left out."""
        if not query.strip():
            raise UsageError("query must not be empty")
        found = await self.call("workitem", {"action": "search", "query": query})
        rows = found.get("issues", []) if isinstance(found, dict) else []
        wanted = canonical(project)
        results = []
        for row in rows:
            try:
                same = canonical(str(row.get("project_id") or "")) == wanted
            except ValueError:
                same = False
            if not same:
                continue
            identifier = f"{row['project__identifier']}-{row['sequence_id']}"
            results.append({"id": row["id"], "identifier": identifier, "name": row.get("name")})
        result: dict = {"results": results}
        if len(rows) > len(results):
            result["other_projects_omitted"] = len(rows) - len(results)
        return result

    async def module_tasks(
        self,
        project: str,
        module_id: str,
        *,
        fields=DEFAULT_FIELDS,
        per_page=MAX_PAGE_SIZE,
        cursor=None,
        complete=False,
    ):
        """List the tasks of one module as lean rows, with the same fields as task list."""
        fields = hosted_fields(fields)
        arguments = {
            "action": "list_workitems",
            "project_id": project,
            "module_id": canonical(module_id),
            "fields": fields,
            "per_page": min(per_page, MAX_PAGE_SIZE),
        }
        expand = ",".join(f for f in ("state", "labels", "assignees") if f in fields.split(","))
        if expand:
            arguments["expand"] = expand
        if cursor:
            arguments["cursor"] = cursor
        result = await self._list("module", arguments, complete)
        rows = result.get("results", []) if isinstance(result, dict) else result
        converted = [await self._task(project, row, fields) for row in rows]
        return list_result(result, converted)

    async def projects(self, project: str | None = None) -> list[dict]:
        """List the workspace's projects as id, identifier and name."""
        rows = await paginated(self.call, "project", {"action": "list"})
        keys = ("id", "identifier", "name")
        return [{key: row[key] for key in keys if row.get(key) is not None} for row in rows]

    async def states(self, project: str) -> list[dict]:
        rows = await self.resolver.rows(project, "state", fresh=True)
        return [{key: row[key] for key in ("id", "name", "group") if key in row} for row in rows]

    async def labels(self, project: str) -> list[dict]:
        rows = await self.resolver.rows(project, "labels", fresh=True)
        return [{key: row[key] for key in ("id", "name") if key in row} for row in rows]

    async def state_show(self, project: str, state: str) -> dict:
        """Return one state, found by name or UUID, as its id plus the fields that hold a value."""
        identity = await self.resolver.state_id(project, state, fresh=False)
        stored = await self.call(
            "state", {"action": "retrieve", "project_id": project, "state_id": identity}
        )
        return sparse(stored, identity, ("name", "color", "group", "description"))

    async def _label(self, project: str, label: str) -> dict:
        """Find one label of the project by exact name or UUID; refuse unknown or ambiguous ones."""
        if is_uuid(label):
            found = await self.resolver.find(
                project, "labels", lambda row: canonical(row["id"]) == canonical(label)
            )
        else:
            found = await self.resolver.find(project, "labels", lambda row: row["name"] == label)
        if len(found) > 1:
            raise UsageError(f"Label {label} is ambiguous; give the label UUID")
        if not found:
            names = ", ".join(row["name"] for row in await self.resolver.rows(project, "labels"))
            raise UsageError(f"Unknown label {label}; labels of this project: {names or '(none)'}")
        return found[0]

    async def label_show(self, project: str, label: str) -> dict:
        """Return one label, found by exact name or UUID, as its id plus the fields that hold a value."""
        found = await self._label(project, label)
        stored = await self.call(
            "label", {"action": "retrieve", "project_id": project, "label_id": found["id"]}
        )
        return sparse(stored, found["id"], ("name", "color", "description", "parent"))

    async def label_tasks(
        self,
        project: str,
        label: str,
        *,
        fields=DEFAULT_FIELDS,
        per_page=MAX_PAGE_SIZE,
        cursor=None,
        complete=False,
    ):
        """List the tasks that carry one label, found by exact name or UUID, as task list rows."""
        found = await self._label(project, label)
        return await self.task_list(
            project,
            fields=fields,
            per_page=per_page,
            cursor=cursor,
            pql=f'label = "{canonical(found["id"])}"',
            complete=complete,
        )

    async def project_show(self, project: str) -> dict:
        """Return one project as its id plus the name, identifier, description and archive time it holds."""
        stored = await self.call("project", {"action": "retrieve", "project_id": project})
        return sparse(stored, project, ("name", "identifier", "description", "archived_at"))

    async def features(self, project: str) -> dict:
        """Return the project's feature switches, each as true or false; nothing else is kept."""
        stored = await self.call("project", {"action": "get_features", "project_id": project})
        if not isinstance(stored, dict):
            raise UsageError("The hosted response did not return the project's features")
        return {"project": project} | {
            name: value for name, value in stored.items() if isinstance(value, bool)
        }

    async def members(self, project: str) -> list[dict]:
        """List project members as id, name and role; no other member field is ever returned."""
        rows = await self.resolver.rows(project, "assignees", fresh=True)
        return [member_row(row) for row in rows]

    async def task_types(self, project: str) -> list[dict]:
        """List the project's work item types as id, name, description and whether each is active.

        The hosted list takes a cursor but no page size, and a project holds few types, so every
        page is followed here. The project is always sent, because omitting it lists the workspace."""
        rows: list = []
        seen: set = set()
        cursor = None
        for _ in range(MAX_TYPE_PAGES):
            arguments = {"action": "list", "project_id": project}
            if cursor:
                arguments["cursor"] = cursor
            page = await self.call("workitem_type", arguments)
            if isinstance(page, list):
                rows.extend(page)
                break
            rows.extend(page.get("results", []))
            cursor = page.get("next_cursor")
            if not page.get("next_page_results"):
                break
            if not cursor or cursor in seen:
                raise UsageError("The hosted work item type list repeated a page")
            seen.add(cursor)
        else:
            raise UsageError("The hosted work item type list has too many pages")
        return [type_row(row) for row in rows]

    async def history(
        self, project: str, workitem_id: str, *, per_page=MAX_PAGE_SIZE, cursor=None, complete=False
    ):
        """List one task's change history, oldest first, as lean rows: see history_row."""
        arguments = {
            "action": "list",
            "project_id": project,
            "workitem_id": workitem_id,
            "per_page": min(per_page, MAX_PAGE_SIZE),
        }
        if cursor:
            arguments["cursor"] = cursor
        result = await self._list("workitem_activity", arguments, complete)
        rows = result.get("results", []) if isinstance(result, dict) else result
        return list_result(result, [await self.history_row(project, row) for row in rows])

    async def history_row(self, project: str, row: dict) -> dict:
        """Keep an activity's id, time, verb, field, old and new values, summary and actor's name."""
        lean = {"id": row.get("id")} | {name: row.get(name) for name in HISTORY_FIELDS}
        if row.get("actor_id"):
            lean["actor"] = await self._name(project, "assignees", row["actor_id"])
        return {key: value for key, value in lean.items() if value is not None and value != ""}

    async def pql_reference(self, project: str | None = None, *, detail: str = "brief") -> Any:
        """Return the hosted PQL syntax reference; brief is the compact quick reference."""
        if detail not in PQL_DETAILS:
            raise UsageError("detail must be brief or full")
        found = await self.call("get_pql_reference", {"detail": detail})
        # The hosted tool now answers with the Markdown alone.
        return {"detail": detail, "reference": found} if isinstance(found, str) else found
