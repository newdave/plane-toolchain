"""Stateful fake hosted Plane MCP server for real stdio facade tests."""

import argparse
import json
import os
from copy import deepcopy
from functools import partial
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent

from plane_toolchain.connection import ToolError

PROJECT = "00000000-0000-4000-8000-000000000001"
ITEM = "00000000-0000-4000-8000-000000000002"
OTHER = "00000000-0000-4000-8000-000000000003"
PAGE = "00000000-0000-4000-8000-000000000004"
BACKLOG = "00000000-0000-4000-8000-000000000005"
STARTED = "00000000-0000-4000-8000-000000000006"
DONE = "00000000-0000-4000-8000-000000000007"
LINK = "00000000-0000-4000-8000-00000000000a"
LABEL = "00000000-0000-4000-8000-000000000008"
USER = "00000000-0000-4000-8000-000000000009"
TYPE_TASK = "00000000-0000-4000-8000-0000000000b1"
TYPE_BUG = "00000000-0000-4000-8000-0000000000b2"
BODY = "<h2>Context</h2><p>Example</p><h2>Scope</h2><ul><li>One</li></ul><h2>Acceptance</h2><ul><li>Check</li></ul>"
MARKDOWN = "## Context\n\nExample\n\n## Scope\n\n- One\n\n## Acceptance\n\n- Check\n"


class Host:
    def __init__(self, log=None, fail=None):
        self.log = log
        self.fail = fail
        self.calls = []
        self.item = dict(
            id=ITEM,
            project=PROJECT,
            name="Example",
            priority="high",
            state=BACKLOG,
            description_html=BODY,
            labels=[],
            assignees=[],
            start_date=None,
            target_date=None,
            updated_at="2026-12-05T00:00:00Z",
            sequence_id=1,
        )
        self.page = dict(id=PAGE, name="Example", description_html=BODY, access=1, parent_id=None)
        self.states = [
            dict(id=BACKLOG, name="Backlog", group="backlog"),
            dict(id=STARTED, name="In Progress", group="started"),
            dict(id=DONE, name="Done", group="completed"),
        ]
        self.labels = [dict(id=LABEL, name="awaiting-decision")]
        self.comments = []
        self.related = {"blocked_by": [], "blocking": []}
        self.attached = []
        self.page_deleted = False
        self.delete_refused = False
        self.noop = False
        self.module = dict(
            id=PROJECT,
            name="Example",
            description="",
            status="backlog",
            start_date=None,
            target_date=None,
            lead=None,
            members=[],
            view_props={},
        )
        self.module_items = [ITEM]
        self.module_gone = False
        self.item_gone = False

    def record(self, value):
        self.calls.append(value)
        if self.log:
            with Path(self.log).open("a") as output:
                output.write(json.dumps(value) + "\n")

    async def call(self, tool, args):
        self.record(dict(tool=tool, arguments=args))
        action = args.get("action")
        if self.fail == (tool, action):
            self.fail = None
            return CallToolResult(
                is_error=True,
                content=[
                    TextContent(type="text", text=os.environ.get("PLANE_API_KEY", "test-key"))
                ],
            )
        if tool == "workitem":
            hidden = self.item_gone or bool(self.item.get("archived_at"))
            if action in {"retrieve", "retrieve_by_identifier"} and hidden:
                return CallToolResult(
                    is_error=True,
                    content=[TextContent(type="text", text="HTTP 404: Not Found")],
                )
            if action == "archive":
                group = next(r["group"] for r in self.states if r["id"] == self.item["state"])
                if args.get("archive") is not False and group not in {"completed", "cancelled"}:
                    return CallToolResult(
                        is_error=True,
                        content=[TextContent(type="text", text="HTTP 400: Bad Request")],
                    )
                self.item["archived_at"] = None if args.get("archive") is False else "2026-12-12"
                return {"workitem_id": args["workitem_id"], "archived": True}
            if action == "delete":
                self.item_gone = True
                return None
            if action == "list_archived":
                shown = bool(self.item.get("archived_at")) and not self.item_gone
                return {
                    "results": [deepcopy(self.item)] if shown else [],
                    "next_page_results": False,
                }
            if action in {"retrieve", "retrieve_by_identifier"}:
                result = deepcopy(self.item)
                if (
                    args.get("workitem_identifier", "").endswith("-2")
                    or args.get("workitem_id") == OTHER
                ):
                    result["id"] = OTHER
                return result
            if action == "search":
                return {
                    "issues": [
                        {
                            "id": self.item["id"],
                            "name": "Example",
                            "sequence_id": 1,
                            "project__identifier": "ABC",
                            "project_id": PROJECT,
                        }
                    ]
                }
            if action == "create":
                self.item.update(
                    {key: args[key] for key in ("name", "priority", "description_html")}
                )
                return deepcopy(self.item)
            if action == "update":
                self.item.update(
                    {
                        key: value
                        for key, value in args.items()
                        if key not in {"action", "project_id", "workitem_id"}
                    }
                )
                return deepcopy(self.item)
            if action == "manage_assignee":
                if args.get("add_user_id"):
                    self.item["assignees"] = [args["add_user_id"]]
                if args.get("remove_user_id"):
                    self.item["assignees"] = []
                return None
            if action == "manage_label":
                if args.get("add_label_id"):
                    self.item["labels"] = [LABEL]
                if args.get("remove_label_id"):
                    self.item["labels"] = []
                return None
            if action == "count":
                return {"count": 1}
            rows = [] if hidden else [deepcopy(self.item)]
            return {"results": rows, "next_page_results": False}
        if tool == "workitem_comment":
            if action == "create":
                comment = dict(args, id="00000000-0000-0000-0000-%012d" % (len(self.comments) + 1))
                self.comments.append(comment)
                return comment
            if action in {"retrieve", "update"}:
                found = [c for c in self.comments if c["id"] == args["comment_id"]]
                if not found:
                    return None
                if action == "update":
                    found[0]["comment_html"] = args["comment_html"]
                return found[0]
            if action == "delete":
                self.comments = [c for c in self.comments if c["id"] != args["comment_id"]]
                return None
            return {"results": self.comments, "next_page_results": False}
        if tool == "page":
            if action == "create":
                self.page.update(
                    {
                        key: value
                        for key, value in args.items()
                        if key not in {"action", "project_id"}
                    }
                )
                return deepcopy(self.page)
            if action == "update":
                self.page.update(
                    {
                        key: value
                        for key, value in args.items()
                        if key not in {"action", "project_id", "page_id"}
                    }
                )
                return deepcopy(self.page)
            if action == "attach_to_workitem":
                self.attached = [{"id": LINK, "page": {"id": PAGE, "name": "Example"}}]
                return None
            if action == "detach_from_workitem":
                if not self.noop:
                    self.attached = [
                        r for r in self.attached if r["id"] != args["workitem_page_id"]
                    ]
                return None
            if action == "archive":
                if not self.noop:
                    self.page["archived_at"] = "2026-12-12T00:00:00Z"
                return None
            if action == "delete":
                if self.delete_refused:
                    raise ToolError("the service refuses Page deletion")
                self.page_deleted = not self.noop
                return None
            if action == "list_workitem_pages":
                return self.attached
            if action == "retrieve":
                return None if self.page_deleted else deepcopy(self.page)
            return {"results": [deepcopy(self.page)], "next_page_results": False}
        if tool == "workitem_relation":
            if action == "create":
                self.related[args["relation_type"]] = [
                    {"id": item, "project_id": PROJECT} for item in args["workitem_ids"]
                ]
                return None
            if action == "delete":
                kind = "blocked_by" if args.get("is_dependency") else "relates_to"
                self.related[kind] = [
                    row
                    for row in self.related.get(kind, [])
                    if row["id"] != args["related_workitem_id"]
                ]
                return None
            return {
                "dependencies": self.related
                if args["workitem_id"] == ITEM
                else {"blocked_by": [], "blocking": []},
                "custom": {},
            }
        if tool in {"state", "label"}:
            rows = self.states if tool == "state" else self.labels
            key = args.get(f"{tool}_id")
            fields = {
                name: value
                for name, value in args.items()
                if name in {"name", "color", "group", "description", "parent"}
            }
            if action == "create":
                rows.append({"id": f"{len(rows):08d}-0000-4000-8000-00000000000f", **fields})
                return deepcopy(rows[-1])
            if action == "delete":
                rows[:] = [row for row in rows if row["id"] != key]
                return {"deleted": True}
            if action in {"retrieve", "update"}:
                row = next(row for row in rows if row["id"] == key)
                row.update(fields if action == "update" else {})
                return deepcopy(row)
            return {"results": deepcopy(rows), "next_page_results": False}
        if tool == "workitem_type":
            if args.get("cursor") == "page-two":
                return {
                    "results": [
                        {"id": TYPE_BUG, "name": "Bug", "description": "", "is_active": False}
                    ],
                    "next_page_results": False,
                    "next_cursor": None,
                }
            return {
                "results": [
                    {
                        "id": TYPE_TASK,
                        "name": "Task",
                        "description": "Planned work",
                        "is_active": True,
                    }
                ],
                "next_page_results": True,
                "next_cursor": "page-two",
            }
        if tool == "workitem_activity":
            return {
                "results": [
                    {
                        "id": "00000000-0000-4000-8000-0000000000a1",
                        "created_at": "2026-12-18T19:22:28+11:00",
                        "actor_id": USER,
                        "verb": "created",
                        "field": None,
                        "old_value": "",
                        "new_value": None,
                        "comment": "created the work item",
                        "created_via": {"kind": "api_token"},
                        "attachments": [],
                    },
                    {
                        "id": "00000000-0000-4000-8000-0000000000a2",
                        "created_at": "2026-12-18T19:35:04+11:00",
                        "actor_id": USER,
                        "verb": "updated",
                        "field": "state",
                        "old_value": "Backlog",
                        "new_value": "Done",
                        "comment": "updated the state to",
                        "created_via": {"kind": "api_token"},
                        "attachments": [],
                    },
                ],
                "next_page_results": False,
                "next_cursor": None,
            }
        if tool == "get_pql_reference":
            return {"detail": args["detail"], "reference": f"PQL reference ({args['detail']})"}
        if tool == "member":
            if action == "me":
                return {"id": USER, "display_name": "Ada", "email": "ada@example.test"}
            return [{"id": USER, "display_name": "Ada", "email": "ada@example.test"}]
        if tool == "module":
            fields = {
                key: value
                for key, value in args.items()
                if key not in {"action", "project_id", "module_id"}
            }
            if "members" in fields:
                fields["members"] = fields["members"].split(",")
            if action in {"create", "update"}:
                self.module.update(fields)
                return deepcopy(self.module)
            if action == "archive":
                if self.module["status"] not in {"completed", "cancelled"}:
                    return CallToolResult(
                        is_error=True,
                        content=[TextContent(type="text", text="HTTP 400: Bad Request")],
                    )
                self.module["archived_at"] = "2026-12-12T00:00:00Z"
                return None
            if action == "unarchive":
                self.module["archived_at"] = None
                return None
            if action == "delete":
                self.module_gone = True
                return None
            if action == "retrieve":
                if self.module_gone or self.module.get("archived_at"):
                    return CallToolResult(
                        is_error=True,
                        content=[TextContent(type="text", text="HTTP 404: Not Found")],
                    )
                return dict(deepcopy(self.module), id=args["module_id"])
            if action == "manage_workitems":
                for item in (args.get("add_ids") or "").split(","):
                    if item and item not in self.module_items:
                        self.module_items.append(item)
                for item in (args.get("remove_ids") or "").split(","):
                    if item in self.module_items:
                        self.module_items.remove(item)
                return None
            if action == "list":
                shown = bool(self.module.get("archived_at")) == bool(args.get("archived"))
                rows = [deepcopy(self.module)] if shown and not self.module_gone else []
                return {"results": rows, "next_page_results": False}
            rows = [{"id": item} for item in self.module_items]
            return {"results": rows, "next_page_results": False}
        if tool == "project":
            if action == "get_features":
                return {"intakes": True, "modules": True}
            if action == "list":
                return {
                    "results": [{"id": PROJECT, "identifier": "ABC", "name": "Example"}],
                    "next_page_results": False,
                }
            return {"id": PROJECT, "name": "Example"}
        return {"results": [], "next_page_results": False}


def create_server(host, *, missing_field=False):
    server = MCPServer("fake-hosted", log_level="ERROR")

    async def observe(ctx, call_next):
        if ctx.method == "initialize":
            host.record({"initialize": True})
        result = await call_next(ctx)
        if missing_field and ctx.method == "tools/list":
            result["tools"][0]["inputSchema"]["properties"].pop("fields", None)
        return result

    server.middleware.append(observe)

    async def tool_call(
        tool: str,
        action: str,
        project_id: str | None = None,
        workitem_id: str | None = None,
        workitem_identifier: str | None = None,
        page_id: str | None = None,
        module_id: str | None = None,
        fields: str | None = None,
        expand: str | None = None,
        per_page: int | None = None,
        cursor: str | None = None,
        pql: str | None = None,
        group_by: str | None = None,
        name: str | None = None,
        priority: str | None = None,
        description_html: str | None = None,
        comment_html: str | None = None,
        comment_id: str | None = None,
        access: int | None = None,
        parent_id: str | None = None,
        parent: str | None = None,
        state: str | None = None,
        start_date: str | None = None,
        target_date: str | None = None,
        add_label_id: str | None = None,
        remove_label_id: str | None = None,
        add_user_id: str | None = None,
        remove_user_id: str | None = None,
        external_source: str | None = None,
        external_id: str | None = None,
        add_ids: str | None = None,
        remove_ids: str | None = None,
        description: str | None = None,
        status: str | None = None,
        lead: str | None = None,
        members: str | None = None,
        archived: bool | None = None,
        archive: bool | None = None,
        workitem_ids: list[str] | None = None,
        assignees: list[str] | None = None,
        relation_type: str | None = None,
        related_workitem_id: str | None = None,
        is_dependency: bool | None = None,
        query: str | None = None,
        state_id: str | None = None,
        label_id: str | None = None,
        color: str | None = None,
        group: str | None = None,
        snoozed_till: str | None = None,
        duplicate_to: str | None = None,
        workitem_page_id: str | None = None,
        identifier: str | None = None,
        cycles: bool | None = None,
        modules: bool | None = None,
        views: bool | None = None,
        pages: bool | None = None,
        intakes: bool | None = None,
        epics: bool | None = None,
        timezone: str | None = None,
    ):
        values = locals()
        result = await host.call(
            tool,
            {
                key: value
                for key, value in values.items()
                if key in tool_call.__annotations__ and key != "tool" and value is not None
            },
        )

        if isinstance(result, CallToolResult):
            return result
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(result))])

    for name in (
        "workitem",
        "page",
        "workitem_comment",
        "workitem_relation",
        "workitem_type",
        "workitem_activity",
        "state",
        "label",
        "member",
        "module",
        "project",
        "intake",
        "cycle",
    ):
        tool = partial(tool_call, name)
        tool.__name__ = name
        server.add_tool(tool, name=name, structured_output=False)

    async def get_pql_reference(detail: str = "full"):
        result = await host.call("get_pql_reference", {"detail": detail})
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(result))])

    server.add_tool(get_pql_reference, name="get_pql_reference", structured_output=False)
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("log")
    parser.add_argument("--fail", nargs=2)
    parser.add_argument("--missing-field", action="store_true")
    args = parser.parse_args()
    host = Host(args.log, tuple(args.fail) if args.fail else None)
    create_server(host, missing_field=args.missing_field).run(
        transport="streamable-http", host="127.0.0.1", port=args.port
    )


if __name__ == "__main__":
    main()
