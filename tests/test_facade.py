"""Facade contracts, transport ownership, and real client stdio entry points."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import tomllib
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from mcp.types import CallToolResult
from plane_toolchain.connection import ToolError, decode
from plane_toolchain.facade import INSTRUCTIONS, create_server, main
from plane_toolchain.errors import UsageError
from plane_toolchain.persistent import DISABLED, PersistentSession
from plane_toolchain.verbs import FacadeCore, VerbSession, check_contract, validate_arguments
from support_facade_host import BODY, ITEM, LINK, MARKDOWN, OTHER, PAGE, PROJECT, STARTED, Host
from support_facade_host import create_server as hosted_server

ROOT = Path(__file__).parents[1]
KEY = "facade-test-sentinel-credential"
ENV = {
    "PLANE_ENABLED": "true",
    "PLANE_MCP_URL": "http://127.0.0.1:1/mcp",
    "PLANE_PROJECT": PROJECT,
    "PLANE_WORKSPACE": "example",
    "PLANE_API_KEY": KEY,
}
# This repository starts its own facade through the launcher template, run in place.
LAUNCHER = "templates/project/plane.sh"
FAST_PACING = {"PLANE_MCP_PACING_SECONDS": "0"}
CASES = [
    ("task", "show", {"ref": ITEM}),
    ("task", "list", {}),
    ("task", "count", {}),
    ("task", "search", {"query": "Example"}),
    ("task", "projects", {}),
    ("task", "states", {}),
    ("task", "labels", {}),
    ("task", "members", {}),
    ("project", "list", {}),
    ("project", "show", {}),
    ("project", "features", {}),
    ("project", "members", {}),
    (
        "task",
        "create",
        {
            "name": "Example",
            "priority": "high",
            "markdown": MARKDOWN,
            "module": PROJECT,
            "dependencies": ["ABC-2"],
        },
    ),
    ("task", "update", {"ref": ITEM, "section": "Scope", "markdown": "- Updated"}),
    ("task", "update", {"ref": ITEM, "name": "Renamed", "priority": "low", "state": STARTED}),
    ("task", "me", {}),
    ("task", "update", {"ref": ITEM, "assign": "me"}),
    ("task", "update", {"ref": ITEM, "unassign": "Ada"}),
    ("task", "start", {"ref": ITEM}),
    (
        "task",
        "pause",
        {"ref": ITEM, "done": "Checked", "remaining": "One", "next_step": "Continue"},
    ),
    ("task", "block", {"ref": ITEM, "question": "Which?", "options": ["A", "B"]}),
    ("task", "unblock", {"ref": ITEM}),
    ("task", "finish", {"ref": ITEM, "done": True}),
    ("page", "list", {}),
    ("page", "show", {"page_id": PAGE}),
    ("page", "create", {"name": "Example", "body": MARKDOWN}),
    ("page", "patch", {"page_id": PAGE, "section": "Scope", "body": "- Updated"}),
    ("page", "patch", {"page_id": PAGE, "append_section": "Notes", "body": "Added"}),
    ("page", "link", {"page_id": PAGE, "task": ITEM}),
    ("page", "attached", {"task": ITEM}),
    ("page", "unlink", {"page_id": PAGE, "task": ITEM, "destructive": True}),
    ("page", "archive", {"page_id": PAGE, "destructive": True}),
    ("page", "delete", {"page_id": PAGE, "destructive": True}),
    ("comment", "list", {"ref": ITEM}),
    ("comment", "add", {"ref": ITEM, "body": "**Checked**"}),
    ("comment", "show", {"ref": ITEM, "comment_id": "00000000-0000-0000-0000-000000000001"}),
    (
        "comment",
        "update",
        {
            "ref": ITEM,
            "comment_id": "00000000-0000-0000-0000-000000000001",
            "body": "**Rechecked**",
        },
    ),
    ("relation", "list", {"ref": ITEM}),
    ("relation", "add", {"ref": ITEM, "others": [OTHER]}),
    ("relation", "add", {"ref": ITEM, "others": [OTHER], "type": "start_before"}),
    ("relation", "delete", {"ref": ITEM, "others": [OTHER], "destructive": True}),
    ("comment", "delete", {"ref": ITEM, "comment_id": OTHER, "destructive": True}),
    ("relation", "plan", {"pairs": [{"blocked": "ABC-1", "blocker": "ABC-2"}], "apply": True}),
    ("module", "list", {}),
    ("module", "show", {"module_id": PROJECT}),
    ("module", "tasks", {"module_id": PROJECT}),
    (
        "module",
        "create",
        {"name": "Example", "status": "planned", "start_date": "2026-12-01", "members": [OTHER]},
    ),
    ("module", "update", {"module_id": PROJECT, "status": "in-progress", "lead": OTHER}),
    ("module", "add", {"module_id": PROJECT, "tasks": [OTHER]}),
    ("module", "remove", {"module_id": PROJECT, "tasks": [OTHER]}),
    ("module", "delete", {"module_id": PROJECT, "destructive": True}),
    (
        "raw",
        "update",
        {
            "tool": "module",
            "arguments": {"project_id": PROJECT, "module_id": PROJECT, "external_id": "X-1"},
        },
    ),
    ("raw", "retrieve", {"tool": "project", "arguments": {"project_id": PROJECT}}),
    (
        "raw",
        "update",
        {
            "tool": "workitem",
            "arguments": {"project_id": PROJECT, "workitem_id": ITEM, "assignees": [OTHER]},
            "destructive": True,
        },
    ),
    (
        "raw",
        "update",
        {
            "tool": "page",
            "arguments": {"project_id": PROJECT, "page_id": PAGE, "name": "Renamed Page"},
        },
    ),
]
BAD = [
    ("relation", "delete", {"ref": ITEM, "others": [OTHER], "destructive": "true"}),
    ("comment", "delete", {"ref": ITEM, "comment_id": OTHER, "destructive": "true"}),
    ("page", "archive", {"page_id": PAGE, "destructive": "true"}),
    ("task", "create", {"name": "X", "priority": "high", "markdown": MARKDOWN, "external_id": "g"}),
    ("task", "update", {"ref": ITEM, "external_source": "github"}),
    ("task", "finish", {"ref": ITEM, "done": "maybe"}),
    ("task", "block", {"ref": ITEM, "question": "?", "options": ["A", "B"], "keep_active": 1}),
    ("task", "pause", {"ref": ITEM, "done": False, "remaining": "x", "next_step": "y"}),
    ("task", "list", {"complete": "false"}),
    ("relation", "plan", {"pairs": [], "apply": "false"}),
    ("page", "create", {"name": "X", "body": "<p>HTML</p>", "markdown": False}),
    ("page", "create", {"name": "X", "body": "Text", "access": True}),
    ("comment", "add", {"ref": ITEM, "body": "Text", "markdown": False}),
    (
        "task",
        "create",
        {"name": "X", "priority": "high", "markdown": MARKDOWN, "dependencies": [1]},
    ),
    ("relation", "add", {"ref": ITEM, "others": []}),
    ("task", "show", {}),
    ("page", "attached", {}),
    ("page", "attached", {"task": "bad"}),
    ("task", "unknown", {}),
    ("task", "update", {"ref": ITEM, "priority": "invalid"}),
    ("task", "update", {"ref": ITEM, "name": "X", "section": "Scope", "markdown": "- X"}),
    ("task", "update", {"ref": ITEM, "add_label": "alpha", "section": "Scope", "markdown": "- X"}),
    ("task", "update", {"ref": ITEM, "remove_label": "awaiting-decision"}),
    ("task", "update", {"ref": ITEM, "assign": "Ada", "unassign": "ada"}),
    ("task", "update", {"ref": ITEM, "assign": 3}),
    ("task", "me", {"ref": ITEM}),
    ("module", "show", {}),
    ("module", "show", {"module_id": "bad"}),
    ("module", "create", {"name": " "}),
    ("module", "create", {"name": "X", "status": "done"}),
    ("module", "create", {"name": "X", "target_date": "12/01/2026"}),
    ("module", "create", {"name": "X", "members": "bad"}),
    ("module", "create", {"name": "X", "lead": "bad"}),
    ("module", "update", {"module_id": PROJECT}),
    ("module", "update", {"module_id": PROJECT, "members": []}),
    ("module", "add", {"module_id": PROJECT, "tasks": []}),
    ("module", "remove", {"module_id": PROJECT, "tasks": ["bad"]}),
    ("module", "archive", {"module_id": PROJECT}),
]


async def schema():
    return {
        "tools": [
            tool.model_dump(by_alias=True, exclude_none=True)
            for tool in await hosted_server(Host()).list_tools()
        ]
    }


def unit_core(tmp_path, *, host=None, env=None):
    host = host or Host()
    opened = []

    @asynccontextmanager
    async def connect(values):
        opened.append(asyncio.current_task())
        listing = await schema()

        async def call(name, arguments):
            if name == "tools/list":
                return listing
            result = await host.call(name, arguments)
            return decode(result) if isinstance(result, CallToolResult) else result

        try:
            yield call
        finally:
            assert opened[-1] is asyncio.current_task()

    return FacadeCore(env=env or dict(ENV), root=tmp_path, connect=connect), host, opened


def test_task_show_reads_a_list_in_one_facade_call(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            result = await core.execute("task", "show", {"ref": [ITEM, "PTC-1"], "fields": "name"})
            assert [entry["ref"] for entry in result["tasks"]] == [ITEM, "PTC-1"]
            with pytest.raises(ToolError, match="at most 10"):
                await core.execute("task", "show", {"ref": ["PTC-1"] * 11})
            with pytest.raises(ToolError, match="must contain strings"):
                await core.execute("task", "show", {"ref": [1]})
            with pytest.raises(ToolError, match="Invalid JSON type"):
                await core.execute("task", "update", {"ref": [ITEM], "name": "x"})

    asyncio.run(go())


def test_all_verbs_use_shared_core_and_one_owned_connection(tmp_path):
    async def go():
        core, host, opened = unit_core(tmp_path)
        server = create_server(core)
        tools = await server.list_tools()
        assert {tool.name for tool in tools} == {
            "task",
            "page",
            "comment",
            "relation",
            "project",
            "module",
            "intake",
            "raw",
        }
        assert len(json.dumps([tool.model_dump(by_alias=True) for tool in tools]).encode()) < 8000
        assert len(INSTRUCTIONS.encode()) < 1500
        async with core:
            for group, action, arguments in CASES:
                data = dict(action=action, arguments=arguments)
                if group == "raw":
                    data = dict(action=action, **arguments)
                result = await server.call_tool(group, data)
                assert not result.is_error, (group, action, result)
            checked = await core.execute("contract", "check", {})
            # The test host documents no per-action lists, so every action is a fallback.
            assert {k: checked[k] for k in ("status", "tools", "actions")} == {
                "status": "ok",
                "tools": 12,
                "actions": 66,
            }
            assert len(checked["fallback"]) == 66
        assert len(opened) == 1
        assert any(c["arguments"].get("description_html") for c in host.calls)

    asyncio.run(go())


@pytest.mark.parametrize("group,action,arguments", BAD)
def test_invalid_arguments_never_write(tmp_path, group, action, arguments):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(ToolError):
                await core.execute(group, action, arguments)
        assert not host.calls

    asyncio.run(go())


def test_module_archive_and_delete_use_the_archived_list(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        arguments = {"module_id": PROJECT, "destructive": True}
        async with core:
            with pytest.raises(ToolError, match="completed or cancelled"):
                await core.execute("module", "archive", arguments)
            assert [c["arguments"]["action"] for c in host.calls][-1] == "retrieve"
            await core.execute("module", "update", {"module_id": PROJECT, "status": "completed"})
            result = await core.execute("module", "archive", arguments)
            assert result["status"] == "archived" and "archived_at" in result["verified"]
            again = await core.execute("module", "archive", arguments)
            assert again["status"] == "already archived"
            with pytest.raises(ToolError, match="unarchived"):
                await core.execute("module", "delete", arguments)
            assert not [c for c in host.calls if c["arguments"]["action"] == "delete"]

    asyncio.run(go())


def test_task_archive_and_delete_use_the_archived_list(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        arguments = {"ref": ITEM, "destructive": True}
        async with core:
            with pytest.raises(ToolError, match="Destructive hosted action"):
                await core.execute("task", "archive", {"ref": ITEM})
            with pytest.raises(ToolError, match="completed or cancelled"):
                await core.execute("task", "archive", arguments)
            assert "archive" not in [c["arguments"]["action"] for c in host.calls]
            await core.execute("task", "update", {"ref": ITEM, "state": "Done"})
            result = await core.execute("task", "archive", arguments)
            assert result["status"] == "archived" and "archived_at" in result["verified"]
            assert (result["task"], result["id"]) == ("ABC-1", ITEM)
            again = await core.execute("task", "archive", arguments)
            assert again["status"] == "already archived"
            with pytest.raises(ToolError, match="unarchived"):
                await core.execute("task", "delete", arguments)
            assert "delete" not in [c["arguments"]["action"] for c in host.calls]
            host.item["archived_at"] = None
            deleted = await core.execute("task", "delete", arguments)
            assert deleted["status"] == "deleted" and "HTTP 404" in deleted["verified"]
            gone = await core.execute("task", "delete", arguments)
            assert gone["status"] == "already absent"

    asyncio.run(go())


def test_contract_reports_missing_tool_argument_and_action():
    async def go():
        listing = await schema()
        assert check_contract(listing)["status"] == "ok"
        missing_tool = {"tools": listing["tools"][1:]}
        with pytest.raises(Exception, match="workitem"):
            check_contract(missing_tool)
        workitem = listing["tools"][0]
        workitem["inputSchema"]["properties"].pop("fields")
        with pytest.raises(Exception, match="workitem.retrieve.fields"):
            check_contract(listing)
        workitem["inputSchema"]["properties"]["fields"] = {}
        workitem["inputSchema"]["properties"]["action"]["enum"] = ["list"]
        with pytest.raises(Exception, match="workitem.retrieve"):
            check_contract(listing)
        workitem["inputSchema"]["properties"].pop("action")
        with pytest.raises(Exception, match="workitem.action"):
            check_contract(listing)

    asyncio.run(go())


def test_raw_is_action_aware_and_cannot_bypass_verbs(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            for tool, action, arguments, message in [
                ("workitem", "retrieve", {}, "Use task show"),
                ("workitem", "update", {"name": "New"}, "Use task update"),
                ("page", "update", {"description_html": "<p>New</p>"}, "Use page patch"),
                ("workitem_comment", "retrieve", {}, "Use comment show"),
                (
                    "workitem_comment",
                    "update",
                    {"comment_html": "<p>New</p>"},
                    "Use comment update",
                ),
                ("workitem", "update", {"parent": ITEM}, "Use task update"),
                (
                    "workitem",
                    "update",
                    {"parent": ITEM, "target_date": "2026-01-02"},
                    "Separate verb-covered",
                ),
                (
                    "workitem",
                    "update",
                    {"name": "New", "point": 3},
                    "Separate verb-covered",
                ),
                (
                    "page",
                    "update",
                    {"name": "New", "description_html": "<p>New</p>"},
                    "Separate verb-covered",
                ),
                ("module", "create", {"name": "New"}, "Use module create"),
                ("module", "manage_workitems", {"add_ids": ITEM}, "Use module add or module"),
                (
                    "module",
                    "update",
                    {"status": "paused", "external_id": "X-1"},
                    "Separate verb-covered",
                ),
                ("missing", "list", {}, "Unknown hosted tool"),
                ("project", "retrieve", {"action": "update"}, "Pass action separately"),
                ("project", "retrieve", {"fields": "name"}, "does not accept fields"),
                ("cycle", "list_workitems", {}, "fields is required"),
                ("cycle", "list_workitems", {"unexpected": True}, "Unsupported hosted arguments"),
            ]:
                with pytest.raises(ToolError, match=message):
                    await core.execute("raw", action, dict(tool=tool, arguments=arguments))
            await core.execute(
                "raw", "retrieve", dict(tool="project", arguments={"project_id": PROJECT})
            )
            await core.execute(
                "raw", "list_workitems", dict(tool="cycle", arguments={"fields": "id"})
            )
        assert [call["tool"] for call in host.calls] == ["project", "cycle"]

    asyncio.run(go())


def test_raw_stays_in_the_configured_project_unless_another_is_named(tmp_path):
    other = "11111111-2222-4333-8444-555555555555"

    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            for arguments in ({"project_id": other}, {"project_id": "not-a-uuid"}):
                with pytest.raises(ToolError, match="differs from the configured project"):
                    await core.execute("raw", "retrieve", dict(tool="project", arguments=arguments))
            assert host.calls == []
            await core.execute(
                "raw", "retrieve", dict(tool="project", arguments={"project_id": PROJECT.upper()})
            )
            await core.execute(
                "raw",
                "retrieve",
                dict(tool="project", arguments={"project_id": other}, project=other),
            )
            with pytest.raises(ToolError, match="differs from the configured project"):
                await core.execute(
                    "raw",
                    "retrieve",
                    dict(tool="project", arguments={"project_id": other}, project=PROJECT),
                )
        assert [call["tool"] for call in host.calls] == ["project", "project"]

    asyncio.run(go())


def described_core(tmp_path, descriptions):
    host = Host()

    @asynccontextmanager
    async def connect(values):
        listing = await schema()
        for tool in listing["tools"]:
            tool["description"] = descriptions.get(tool["name"], "")

        async def call(name, arguments):
            return listing if name == "tools/list" else await host.call(name, arguments)

        yield call

    return FacadeCore(env=dict(ENV), root=tmp_path, connect=connect), host


PAGE_ACTIONS = (
    "Pages.\n\nActions:\n  archive (page_id; optional project_id, archive);\n"
    "  delete (page_id; optional project_id)\n  set_collection (page_id, collection_id)\n"
)


def test_raw_defaults_project_id_where_the_action_documents_it(tmp_path):
    async def go():
        core, host = described_core(tmp_path, {"cycle": PAGE_ACTIONS})
        async with core:
            for action, project in (("archive", None), ("delete", None), ("delete", OTHER)):
                await core.execute(
                    "raw",
                    action,
                    dict(
                        tool="cycle", arguments={"page_id": PAGE}, destructive=True, project=project
                    ),
                )
        assert [call["arguments"] for call in host.calls] == [
            {"action": "archive", "page_id": PAGE, "project_id": PROJECT},
            {"action": "delete", "page_id": PAGE, "project_id": PROJECT},
            {"action": "delete", "page_id": PAGE, "project_id": OTHER},
        ]

    asyncio.run(go())


def test_raw_leaves_project_id_out_where_the_action_does_not_document_it(tmp_path):
    async def go():
        core, host = described_core(tmp_path, {"cycle": PAGE_ACTIONS})
        async with core:
            await core.execute(
                "raw", "set_collection", dict(tool="cycle", arguments={"page_id": PAGE})
            )
            await core.execute("raw", "retrieve", dict(tool="project", arguments={}))
        assert [call["arguments"] for call in host.calls] == [
            {"action": "set_collection", "page_id": PAGE},
            {"action": "retrieve"},
        ]

    asyncio.run(go())


def test_raw_still_refuses_a_mismatching_explicit_project_id_when_defaulting(tmp_path):
    async def go():
        core, host = described_core(tmp_path, {"cycle": PAGE_ACTIONS})
        async with core:
            with pytest.raises(ToolError, match="differs from the configured project"):
                await core.execute(
                    "raw",
                    "delete",
                    dict(
                        tool="cycle",
                        arguments={"page_id": PAGE, "project_id": OTHER},
                        destructive=True,
                    ),
                )
        assert host.calls == []

    asyncio.run(go())


@pytest.mark.parametrize("action", ["archive", "unarchive", "delete", "bulk_delete", "remove"])
def test_raw_refuses_destructive_actions_without_the_flag(tmp_path, action):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            arguments = {"project_id": PROJECT, "page_id": PAGE}
            with pytest.raises(ToolError, match="Destructive hosted action"):
                await core.execute("raw", action, dict(tool="cycle", arguments=arguments))
            with pytest.raises(ToolError, match="Destructive hosted action"):
                await core.execute(
                    "raw", action, dict(tool="cycle", arguments=arguments, destructive="yes")
                )
            assert host.calls == []
            await core.execute(
                "raw", action, dict(tool="cycle", arguments=arguments, destructive=True)
            )
        assert [call["arguments"]["action"] for call in host.calls] == [action]

    asyncio.run(go())


@pytest.mark.parametrize(
    ("tool", "action", "arguments", "message"),
    [
        ("release_label", "detach", {"release_id": "r", "label_id": "l"}, "action"),
        (
            "workitem_property",
            "manage_type_properties",
            {"detach_ids": ["a"]},
            "argument detach_ids",
        ),
        (
            "customer",
            "manage_workitems",
            {"customer_id": "c", "unlink_ids": ["w"]},
            "argument unlink_ids",
        ),
        (
            "cycle",
            "manage_workitems",
            {"cycle_id": "c", "remove_ids": ["w"]},
            "argument remove_ids",
        ),
        (
            "workitem",
            "manage_assignee",
            {"workitem_id": "w", "remove_user_id": "u"},
            "argument remove_user_id",
        ),
        (
            "workitem",
            "manage_label",
            {"workitem_id": "w", "remove_label_id": "l"},
            "argument remove_label_id",
        ),
        (
            "workitem_subscriber",
            "manage",
            {"workitem_id": "w", "remove_user_id": "u"},
            "argument remove_user_id",
        ),
        ("page", "update", {"page_id": "p", "archive": False}, "argument archive"),
        ("collection", "remove_page", {"collection_id": "c"}, "action"),
        (
            "collection",
            "add_pages",
            {"collection_id": "c", "archive_pages": True},
            "argument archive_pages",
        ),
        ("dashboard", "update_widget", {"widget_id": "w", "clear": True}, "argument clear"),
        ("workitem", "update", {"workitem_id": "w", "labels": []}, "replacement of labels"),
        (
            "workitem",
            "update",
            {"workitem_id": "w", "assignees": ["u"]},
            "replacement of assignees",
        ),
        ("module", "update", {"module_id": "m", "members": ["u"]}, "replacement of members"),
        (
            "initiative",
            "update",
            {"initiative_id": "i", "project_ids": []},
            "replacement of project_ids",
        ),
        ("customer_property", "set_values", {"values": ["x"]}, "replacement of values"),
    ],
)
def test_raw_refuses_removal_arguments_and_list_replacement(
    tmp_path, tool, action, arguments, message
):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(ToolError, match="Destructive hosted " + message):
                await core.execute("raw", action, dict(tool=tool, arguments=arguments))
            assert host.calls == []

    asyncio.run(go())


@pytest.mark.parametrize(
    ("tool", "action", "arguments"),
    [
        ("workitem", "create", {"name": "n", "labels": ["l"], "assignees": ["u"]}),
        ("workitem", "manage_assignee", {"workitem_id": "w", "add_user_id": "u"}),
        ("workitem", "manage_label", {"workitem_id": "w", "add_label_id": "l"}),
        ("cycle", "manage_workitems", {"cycle_id": "c", "add_ids": ["w"], "remove_ids": []}),
        ("project", "update", {"project_id": PROJECT, "archive_in": 6, "close_in": 3}),
        ("release_label", "attach", {"release_id": "r", "label_ids": ["l"]}),
        ("customer", "manage_workitems", {"customer_id": "c", "link_ids": ["w"]}),
        ("workitem", "update", {"workitem_id": "w", "point": 3}),
    ],
)
def test_raw_allows_additive_calls_without_the_flag(tmp_path, tool, action, arguments):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            try:
                await core.execute("raw", action, dict(tool=tool, arguments=arguments))
            except ToolError as error:
                assert "Destructive" not in str(error)

    asyncio.run(go())


def test_raw_destructive_flag_lets_a_removal_argument_through(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            arguments = {"workitem_id": "w", "remove_label_id": "l"}
            try:
                await core.execute(
                    "raw",
                    "manage_label",
                    dict(tool="workitem", arguments=arguments, destructive=True),
                )
            except ToolError as error:
                assert "Destructive" not in str(error)

    asyncio.run(go())


@pytest.mark.parametrize("tool", ["delete_page", "page_archive", "remove"])
def test_raw_refuses_a_destructive_tool_name_even_for_a_read(tmp_path, tool):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(ToolError, match="Destructive hosted action"):
                await core.execute("raw", "read", dict(tool=tool, arguments={}))
        assert host.calls == []

    asyncio.run(go())


def test_page_create_with_task_attaches_in_one_call_and_reports_a_failed_attachment(tmp_path):
    class Refusing(Host):
        async def call(self, name, arguments):
            if arguments.get("action") == "attach_to_workitem":
                raise RuntimeError("untrusted remote text")
            return await super().call(name, arguments)

    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            made = await core.execute(
                "page", "create", dict(name="Example", body=MARKDOWN, task=ITEM)
            )
            assert made["attached"] is True and made["id"] == PAGE
            assert [row["page"]["id"] for row in host.attached] == [PAGE]
        core, _, _ = unit_core(tmp_path, host=Refusing())
        async with core:
            made = await core.execute(
                "page", "create", dict(name="Example", body=MARKDOWN, task=ITEM)
            )
            assert made["attached"] is False and made["id"] == PAGE
            assert "was not attached" in made["note"]

    asyncio.run(go())


def test_failed_page_patch_returns_the_pending_markdown_through_the_core(tmp_path):
    from plane_toolchain.connection import PendingWriteError

    class Failing(Host):
        async def call(self, name, arguments):
            if name == "page" and arguments.get("action") == "update":
                raise RuntimeError("untrusted remote text")
            return await super().call(name, arguments)

    async def go():
        core, _, _ = unit_core(tmp_path, host=Failing())
        async with core:
            with pytest.raises(PendingWriteError) as caught:
                await core.execute(
                    "page", "patch", dict(page_id=PAGE, section="Scope", body="- Keep me")
                )
        assert not isinstance(caught.value, ToolError)
        assert "- Keep me" in str(caught.value) and "untrusted" not in str(caught.value)

    asyncio.run(go())


def test_disabled_hot_switch_closes_session_and_reenable_connects(tmp_path):
    async def go():
        env = dict(ENV)
        core, host, opened = unit_core(tmp_path, env=env)
        async with core:
            await core.execute("task", "show", {"ref": ITEM})
            before = len(host.calls)
            env["PLANE_ENABLED"] = "false"
            for group in ("task", "page", "comment", "relation", "raw"):
                with pytest.raises(ToolError, match=DISABLED):
                    await core.execute(group, "unknown", {})
            assert len(host.calls) == before
            env["PLANE_ENABLED"] = "true"
            await core.execute("task", "show", {"ref": ITEM})
        assert len(opened) == 2

    asyncio.run(go())


def test_persistent_session_failure_reconnect_and_cancellation():
    async def go():
        attempts = []
        closed = []
        env = dict(ENV)

        @asynccontextmanager
        async def connect(values):
            attempts.append(asyncio.current_task())
            try:
                yield len(attempts)
            finally:
                closed.append(asyncio.current_task())

        async def fail(call, project):
            raise ValueError(KEY)

        async def result(call, project):
            return call

        async with PersistentSession(lambda: env, connect=connect) as owner:
            with pytest.raises(ValueError):
                await owner.run(fail)
            assert await owner.run(result) == 2
            env["PLANE_API_KEY"] = "different-test-value"
            assert await owner.run(result) == 3
            assert len(attempts) == 3
        assert attempts == closed

    asyncio.run(go())


@pytest.fixture
def live_host(tmp_path, request):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    log = tmp_path / "calls.jsonl"
    stderr = tmp_path / "host.stderr"
    with stderr.open("w") as output:
        command = [sys.executable, str(ROOT / "tests/support_facade_host.py"), str(port), str(log)]
        scenario = getattr(request, "param", None)
        if scenario == "missing-field":
            command.append("--missing-field")
        elif scenario:
            command.extend(["--fail", *scenario])
        process = subprocess.Popen(  # noqa: S603 - fixed interpreter and local fixture script
            command,
            env=dict(os.environ, PLANE_API_KEY=KEY),
            stdout=output,
            stderr=output,
        )  # noqa: S603
        try:
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail(stderr.read_text())
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                pytest.fail("Fake hosted server did not start")
            # Only these local stdio tests lower the pacing; the production launcher never sets it.
            yield dict(ENV, PLANE_MCP_URL=f"http://127.0.0.1:{port}/mcp", **FAST_PACING), log
        finally:
            process.terminate()
            process.wait(timeout=5)
    assert KEY not in stderr.read_text()


async def stdio_calls(env, cases, stderr, *, command=None, args=None, cwd=ROOT, before_call=None):
    params = StdioServerParameters(
        command=command or sys.executable,
        args=args or ["-m", "plane_toolchain.facade"],
        # The child keeps its rate-budget state in the per-test cache, not in the user's real one.
        env={**env, "XDG_CACHE_HOME": os.environ["XDG_CACHE_HOME"]},
        cwd=cwd,
    )
    async with (
        stdio_client(params, errlog=stderr) as streams,
        ClientSession(*streams) as session,
    ):
        initialization = await session.initialize()
        listing = await session.list_tools()
        assert len(listing.model_dump_json(by_alias=True).encode()) < 8000
        assert len(initialization.instructions.encode()) < 1500
        results = []
        for index, (group, action, arguments) in enumerate(cases):
            if before_call:
                before_call(index)
            data = dict(action=action, arguments=arguments)
            if group == "raw":
                data = dict(action=action, **arguments)
            results.append(await session.call_tool(group, data))
        return results


def clear_rate_budget():
    """Give the next call a fresh rate window, so a long list of cases never waits for one.

    The facade reads the shared state file again for every hosted call, and it is idle here.
    """
    for state in Path(os.environ["XDG_CACHE_HOME"]).glob("plane-toolchain/rate-*.json"):
        state.unlink()


def test_real_stdio_covers_every_verb_and_rejects_unsafe_json(live_host, tmp_path):
    env, log = live_host
    path = tmp_path / "facade.stderr"
    with path.open("w") as stderr:

        def before_call(index):
            clear_rate_budget()
            if index == len(CASES):
                completed = [json.loads(line) for line in log.read_text().splitlines()]
                assert sum(call.get("initialize", False) for call in completed) == 1

        results = asyncio.run(stdio_calls(env, CASES + BAD, stderr, before_call=before_call))
    assert all(not result.is_error for result in results[: len(CASES)]), [
        (case[:2], result.content)
        for case, result in zip(CASES, results, strict=False)
        if result.is_error
    ]
    assert all(result.is_error for result in results[len(CASES) :])
    # A response carries a rate note when its call waited or the window was nearly spent.
    assert not [
        case[:2] for case, result in zip(CASES, results, strict=False) if '"waited"' in str(result)
    ]
    assert KEY not in path.read_text()
    assert KEY not in log.read_text()


def test_real_stdio_disabled_unknown_actions_open_no_connection(tmp_path):
    path = tmp_path / "facade.stderr"
    cases = [
        (group, "unknown", dict(tool="project", arguments={}) if group == "raw" else {})
        for group in ("task", "page", "comment", "relation", "raw")
    ]
    with path.open("w") as stderr:
        results = asyncio.run(stdio_calls(dict(ENV, PLANE_ENABLED="false"), cases, stderr))
    assert all(result.is_error for result in results)
    assert all(DISABLED in result.content[0].text for result in results)
    assert KEY not in path.read_text()


def test_registrations_use_same_startup_and_codex_env_boundary():
    claude = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["plane"]
    codex = tomllib.loads((ROOT / ".codex/config.toml").read_text())["mcp_servers"]["plane"]
    assert claude["command"] == codex["command"] == "mise"
    # The launcher installed projects use finds PLANE_API_KEY in the environment or through sops.
    # mise sets PLANE_TOOLCHAIN to the checkout root, so a client started in a subdirectory, or in
    # the extracted stdio release where there is no git repository, still finds the launcher.
    launch = f'exec bash "$PLANE_TOOLCHAIN/{LAUNCHER}" mcp'
    assert claude["args"] == codex["args"] == ["exec", "--", "bash", "-c", launch]
    assert (ROOT / LAUNCHER).is_file()
    assert 'PLANE_TOOLCHAIN = "{{config_root}}"' in (ROOT / "mise.toml").read_text()
    assert set(ENV) <= set(codex["env_vars"])
    assert {"SOPS_AGE_KEY", "SOPS_AGE_KEY_FILE", "XDG_CONFIG_HOME"} <= set(codex["env_vars"])
    assert "url" not in claude and "url" not in codex


def test_contract_command_failure_is_fixed_and_secret_free(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLANE_ENABLED", "false")
    assert main(["--check-contract"]) == 1
    output = capsys.readouterr()
    assert DISABLED in output.err
    assert KEY not in output.err


def test_persistent_owner_survives_cancelled_caller_and_transport_owner():
    async def go():
        ready, release = asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def connect(env):
            yield None

        async def slow(call, project):
            ready.set()
            await release.wait()

        async def normal(call, project):
            return "ok"

        async def cancelled(call, project):
            raise asyncio.CancelledError

        async with PersistentSession(lambda: ENV, connect=connect) as owner:
            active = asyncio.create_task(owner.run(slow))
            await ready.wait()
            queued = asyncio.create_task(owner.run(normal))
            await asyncio.sleep(0)
            queued.cancel()
            active.cancel()
            with pytest.raises(asyncio.CancelledError):
                await active
            with pytest.raises(asyncio.CancelledError):
                await queued
            release.set()
            assert await owner.run(normal) == "ok"
            with pytest.raises(ToolError, match="remote outcome"):
                await owner.run(cancelled)
            assert await owner.run(normal) == "ok"
        async with PersistentSession(lambda: ENV, connect=connect):
            pass

    asyncio.run(go())


def test_settled_refusals_keep_the_connection_open_and_transport_errors_close_it():
    from plane_toolchain.errors import UsageError
    from plane_toolchain.write_outcome import ReadbackError
    from plane_toolchain.connection import RateLimited
    from plane_toolchain.lifecycle import ConflictError

    async def go():
        attempts = []

        @asynccontextmanager
        async def connect(values):
            attempts.append(1)
            yield len(attempts)

        def refuse(error):
            async def operation(call, project):
                raise error

            return operation

        async def result(call, project):
            return call

        async with PersistentSession(lambda: ENV, connect=connect) as owner:
            assert await owner.run(result) == 1
            for error in (UsageError("x"), ConflictError("x"), ReadbackError("x"), RateLimited()):
                with pytest.raises(type(error)):
                    await owner.run(refuse(error))
                assert await owner.run(result) == 1
            with pytest.raises(ToolError):
                await owner.run(refuse(ToolError("transport")))
            assert await owner.run(result) == 2
        assert len(attempts) == 2

    asyncio.run(go())


def test_a_usage_error_through_the_core_does_not_reopen_the_session(tmp_path):
    async def go():
        core, host, opened = unit_core(tmp_path)
        async with core:
            await core.execute("task", "show", {"ref": ITEM})
            with pytest.raises(ToolError, match="Destructive hosted action"):
                await core.execute("raw", "delete", dict(tool="page", arguments={}))
            await core.execute("task", "show", {"ref": ITEM})
        assert len(opened) == 1

    asyncio.run(go())


def test_one_tool_call_reads_the_configuration_once(tmp_path, monkeypatch):
    from plane_toolchain import verbs

    reads = []
    real = verbs.environment

    def counting(env, root):
        reads.append(1)
        return real(env, root)

    monkeypatch.setattr(verbs, "environment", counting)

    async def go():
        core, host, opened = unit_core(tmp_path)
        async with core:
            await core.execute("task", "show", {"ref": ITEM})
            assert len(reads) == 1
            await core.execute("task", "show", {"ref": ITEM})
            assert len(reads) == 2

    asyncio.run(go())


def test_requests_that_were_never_sent_are_not_reported_as_uncertain():
    async def go():
        ready, release = asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def connect(env):
            yield None

        async def dies(call, project):
            ready.set()
            await release.wait()
            raise asyncio.CancelledError

        async def never(call, project):
            raise AssertionError("must not run")

        async with PersistentSession(lambda: ENV, connect=connect) as owner:
            active = asyncio.create_task(owner.run(dies))
            await ready.wait()
            queued = asyncio.create_task(owner.run(never))
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(ToolError, match="remote outcome"):
                await active
            with pytest.raises(ToolError) as caught:
                await queued
            assert "remote outcome" not in str(caught.value)
            assert "nothing changed" in str(caught.value)

    asyncio.run(go())


def test_raw_schema_validation_and_actionless_tools():
    async def go():
        host = Host()
        session = VerbSession(host.call)
        listing = await schema()
        project = next(tool for tool in listing["tools"] if tool["name"] == "project")
        project["inputSchema"]["properties"]["action"]["enum"] = ["retrieve"]
        listing["tools"].append(
            {"name": "reference", "inputSchema": {"type": "object", "properties": {}}}
        )
        session.listing = listing
        with pytest.raises(Exception, match="Unknown hosted action"):
            await session.raw("project", "unknown", {})
        with pytest.raises(Exception, match="Invalid hosted argument types"):
            await session.raw("project", "retrieve", {"project_id": True})
        with pytest.raises(Exception, match="action read"):
            await session.raw("reference", "retrieve", {})
        assert await session.raw("reference", "read", {}) == {
            "results": [],
            "next_page_results": False,
        }

    asyncio.run(go())


def test_stdio_reads_local_switch_again_for_each_request(live_host, tmp_path):
    env, log = live_host
    env.pop("PLANE_ENABLED")
    env["PLANE_CONFIG_ROOT"] = str(tmp_path)
    config = tmp_path / "config/local.env"
    config.parent.mkdir()
    enabled = [False, True, False, True]

    def switch(index):
        config.write_text("PLANE_ENABLED=" + str(enabled[index]).lower() + "\n")

    cases = [("task", "show", {"ref": ITEM, "fields": "name"})] * 4
    path = tmp_path / "facade.stderr"
    with path.open("w") as stderr:
        results = asyncio.run(stdio_calls(env, cases, stderr, before_call=switch))
    assert [result.is_error for result in results] == [True, False, True, False]
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert sum(call.get("initialize", False) for call in calls) == 2
    assert KEY not in path.read_text()


@pytest.mark.parametrize("live_host", [("workitem", "create")], indirect=True)
def test_stdio_failed_write_is_not_retried_and_next_read_reconnects(live_host, tmp_path):
    env, log = live_host
    cases = [
        ("task", "create", {"name": "Example", "priority": "high", "markdown": MARKDOWN}),
        ("task", "show", {"ref": ITEM, "fields": "name"}),
    ]
    path = tmp_path / "facade.stderr"
    with path.open("w") as stderr:
        results = asyncio.run(stdio_calls(env, cases, stderr))
    assert [result.is_error for result in results] == [True, False]
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert sum(call.get("arguments", {}).get("action") == "create" for call in calls) == 1
    assert sum(call.get("initialize", False) for call in calls) == 2
    assert KEY not in path.read_text()
    assert KEY not in str(results)


@pytest.mark.parametrize("subdir", [".", "docs"])
def test_normal_project_registration_startup(live_host, tmp_path, subdir):
    env, _ = live_host
    config = tomllib.loads((ROOT / ".codex/config.toml").read_text())["mcp_servers"]["plane"]
    forwarded = {name: env[name] for name in config["env_vars"] if name in env}
    # The launcher runs `uv run` with the Python version that mise pins. In the checkout's own
    # environment that would rebuild .venv while this test run uses it.
    forwarded["UV_PROJECT_ENVIRONMENT"] = str(tmp_path / "venv")
    checkout = ROOT / ".venv/pyvenv.cfg"
    before = checkout.read_bytes() if checkout.exists() else None
    path = tmp_path / "facade.stderr"
    with path.open("w") as stderr:
        results = asyncio.run(
            stdio_calls(
                forwarded,
                [("task", "show", {"ref": ITEM, "fields": "name"})],
                stderr,
                command=config["command"],
                args=config["args"],
                cwd=ROOT / subdir,
            )
        )
    assert not results[0].is_error
    assert (tmp_path / "venv/pyvenv.cfg").is_file()
    assert (checkout.read_bytes() if checkout.exists() else None) == before
    assert KEY not in path.read_text()


@pytest.mark.parametrize(
    "live_host,expected", [(None, 0), ("missing-field", 1)], indirect=["live_host"]
)
def test_contract_cli_checks_real_hosted_listing(live_host, expected):
    env, _ = live_host
    result = subprocess.run(
        [sys.executable, "-m", "plane_toolchain.facade", "--check-contract"],
        env=dict(os.environ, **env),
        cwd=ROOT,
        capture_output=True,
        text=True,
    )  # noqa: S603
    assert result.returncode == expected
    if expected:
        assert result.returncode == 1
        assert "workitem.retrieve.fields" in result.stderr
    else:
        assert result.returncode == 0
        assert json.loads(result.stdout)["status"] == "ok"
    assert KEY not in result.stdout + result.stderr


def test_one_configuration_reading_decides_validation_and_connection(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        readings = []

        def environment():
            readings.append(1)
            return dict(ENV)

        core.environment = environment
        core.sessions.environment = environment
        async with core:
            with pytest.raises(ToolError, match="done must be true or false"):
                await core.execute("task", "finish", {"ref": ITEM, "done": "maybe"})
        assert len(readings) == 1 and not host.calls

    asyncio.run(go())


def test_task_metadata_update_reuses_cli_validation_and_keeps_html_private(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            result = await core.execute(
                "task", "update", {"ref": ITEM, "name": "Renamed", "priority": "low"}
            )
        assert result["name"] == "Renamed"
        assert result["priority"] == "low"
        assert "description_html" not in result
        assert host.item["description_html"] == BODY

    asyncio.run(go())


@pytest.mark.parametrize(
    "url,accepted",
    [
        (None, True),
        ("https://mcp.plane.so/http/api-key/mcp", True),
        ("http://127.0.0.1:1/mcp", True),
        ("http://localhost:1/mcp", True),
        ("https://plane.example.com/mcp", False),
        ("https://mcp.plane.so.evil.example/http/api-key/mcp", False),
    ],
)
def test_facade_endpoint_policy_is_cloud_or_loopback_only(tmp_path, url, accepted):
    env = {k: v for k, v in ENV.items() if k != "PLANE_MCP_URL"}
    if url:
        env["PLANE_MCP_URL"] = url
    core = FacadeCore(env=env, root=tmp_path)
    if accepted:
        assert core.environment()["PLANE_ENABLED"] == "true"
    else:
        with pytest.raises(UsageError, match="Facade requires the hosted Plane API-key endpoint"):
            core.environment()


def test_a_rate_limit_reaches_the_agent_with_its_wait_and_keeps_the_connection(tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError as MCPToolError
    from plane_toolchain.connection import RateLimited

    class Throttled(Host):
        limited = True

        async def call(self, tool, args):
            if self.limited:
                self.limited = False
                raise RateLimited(7)
            return await super().call(tool, args)

    async def go():
        core, host, opened = unit_core(tmp_path, host=Throttled())
        server = create_server(core)
        async with core:
            data = dict(action="show", arguments={"ref": ITEM})
            with pytest.raises(MCPToolError) as caught:
                await server.call_tool("task", data)
            text = str(caught.value)
            assert "Plane rate limit exceeded (HTTP 429): wait 7 seconds" in text
            assert "check the remote state before repeating a write" in text
            await server.call_tool("task", data)
        assert len(opened) == 1

    asyncio.run(go())


def test_overlapping_requests_each_report_their_own_wait(tmp_path):
    from plane_toolchain.rate_budget import RateBudget

    async def go():
        waiting, release = asyncio.Event(), asyncio.Event()

        async def sleep(seconds):
            waiting.set()
            await release.wait()
            clock[0] += seconds

        clock = [100.0]
        budget = RateBudget(tmp_path / "rate.json", 20, clock=lambda: clock[0], sleep=sleep)
        budget.exhaust(7)

        @asynccontextmanager
        async def connect(env):
            async def call(tool, arguments):
                await budget.acquire()
                return {}

            yield call

        class Core:
            async def execute(self, group, action, arguments):
                async def operation(call, project):
                    await call("workitem", {})
                    return {"ref": arguments["ref"]}

                return await owner.run(operation)

        async def ask(ref):
            reply = await server.call_tool("task", dict(action="show", arguments={"ref": ref}))
            return json.loads(reply.content[0].text)

        server = create_server(Core())
        async with PersistentSession(lambda: ENV, connect=connect) as owner:
            first = asyncio.create_task(ask("first"))
            await waiting.wait()
            second = asyncio.create_task(ask("second"))
            while owner.queue.empty():
                await asyncio.sleep(0)
            release.set()
            assert await first == {
                "ref": "first",
                "rate": {"used": 1, "budget": 20, "waited": 7},
            }
            assert await second == {"ref": "second"}

    asyncio.run(asyncio.wait_for(go(), 10))


def test_access_refusals_keep_the_connection_and_endpoint_refusals_replace_it():
    from plane_toolchain.connection import ACCESS_REFUSED, AccessError, EndpointRefused

    async def connections(error):
        opened = []

        @asynccontextmanager
        async def connect(env):
            opened.append(1)
            yield None

        async def refused(call, project):
            raise error

        async with PersistentSession(lambda: ENV, connect=connect) as owner:
            for _ in range(3):
                with pytest.raises(type(error)):
                    await owner.run(refused)
        return len(opened)

    assert asyncio.run(connections(AccessError(ACCESS_REFUSED))) == 1
    assert asyncio.run(connections(EndpointRefused(ACCESS_REFUSED))) == 3
    assert asyncio.run(connections(ToolError("transport"))) == 3


def test_a_throttled_handshake_never_leaves_the_closed_connection_in_use():
    from plane_toolchain.connection import RateLimited

    async def go():
        attempts = []
        envs = [ENV, {**ENV, "PLANE_PROJECT": OTHER}, ENV]

        @asynccontextmanager
        async def connect(values):
            attempts.append(values["PLANE_PROJECT"])
            if len(attempts) == 2:
                raise RateLimited()
            yield len(attempts)

        async def result(call, project):
            return call

        async with PersistentSession(lambda: envs.pop(0), connect=connect) as owner:
            assert await owner.run(result) == 1
            with pytest.raises(RateLimited):
                await owner.run(result)
            assert await owner.run(result) == 3

    asyncio.run(go())


def test_facade_results_are_compact_json_without_indentation(tmp_path):
    async def go():
        core, _, _ = unit_core(tmp_path)
        server = create_server(core)
        async with core:
            result = await server.call_tool("page", dict(action="list", arguments={}))
        text = result.content[0].text
        assert "\n" not in text
        assert ": " not in text.split('"name"')[0]
        assert isinstance(json.loads(text), list)

    asyncio.run(go())


def test_worker_failure_names_the_exception_classes_but_never_their_text():
    async def go():
        @asynccontextmanager
        async def connect(env):
            yield None

        async def cancelled(call, project):
            raise asyncio.CancelledError

        async def grouped(call, project):
            raise BaseExceptionGroup("secret text", [KeyError("secret"), asyncio.CancelledError()])

        async with PersistentSession(lambda: ENV, connect=connect) as owner:
            with pytest.raises(ToolError) as one:
                await owner.run(cancelled)
        owner = PersistentSession(lambda: ENV, connect=connect)
        with pytest.raises(ToolError) as two:
            try:
                await owner.run(grouped)
            finally:
                with suppress(BaseException):
                    await owner.__aexit__(None, None, None)
        base = "Plane MCP request failed; remote outcome must be checked"
        assert str(one.value) == f"{base} (cause: CancelledError)"
        assert str(two.value) == f"{base} (cause: KeyError, CancelledError)"

    asyncio.run(go())


def test_module_entry_without_configuration_refuses_with_the_launcher_hint(
    tmp_path, monkeypatch, capsys
):
    import plane_toolchain.facade as facade

    env = {"PLANE_ENABLED": "true", "PLANE_WORKSPACE": "example", "PLANE_PROJECT": PROJECT}
    monkeypatch.setattr(facade.os, "environ", env)
    monkeypatch.setattr(facade, "FacadeCore", lambda env: FacadeCore(env=env, root=tmp_path))
    started = []
    monkeypatch.setattr(facade, "create_server", lambda core: started.append(core))
    assert main([]) == 1
    err = capsys.readouterr().err
    assert "Missing or invalid PLANE_API_KEY" in err and "plane.sh mcp" in err
    assert not started
    env["PLANE_API_KEY"] = KEY
    monkeypatch.setattr(
        facade, "create_server", lambda core: type("S", (), {"run": lambda s: None})()
    )
    assert main([]) == 0
    env["PLANE_ENABLED"] = "false"
    del env["PLANE_API_KEY"]
    assert main([]) == 0


def test_project_only_in_a_checkout_file_does_not_start_the_facade(tmp_path, monkeypatch, capsys):
    import plane_toolchain.facade as facade

    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text(f"PLANE_PROJECT={PROJECT}\n")
    env = {key: value for key, value in ENV.items() if key != "PLANE_PROJECT"}
    monkeypatch.setattr(facade.os, "environ", env)
    monkeypatch.setattr(facade, "FacadeCore", lambda env: FacadeCore(env=env, root=tmp_path))
    started = []
    monkeypatch.setattr(facade, "create_server", lambda core: started.append(core))
    assert main([]) == 1
    err = capsys.readouterr().err
    assert "PLANE_PROJECT must be set in the facade's environment" in err
    assert "plane.sh mcp" in err and KEY not in err
    assert not started
    # An empty value counts as missing; a disabled facade still starts without one.
    env["PLANE_PROJECT"] = ""
    assert main([]) == 1
    env["PLANE_ENABLED"] = "false"
    monkeypatch.setattr(
        facade, "create_server", lambda core: type("S", (), {"run": lambda s: None})()
    )
    assert main([]) == 0


def test_a_call_after_the_project_leaves_the_environment_is_refused_unsent(tmp_path):
    async def go():
        env = dict(ENV)
        core, host, _ = unit_core(tmp_path, env=env)
        async with core:
            await core.execute("task", "show", {"ref": ITEM})
            before = len(host.calls)
            del env["PLANE_PROJECT"]
            for group, action, arguments in (("task", "show", {"ref": ITEM}), ("raw", "x", {})):
                with pytest.raises(ToolError, match="PLANE_PROJECT must be set"):
                    await core.execute(group, action, arguments)
            assert len(host.calls) == before

    asyncio.run(go())


def test_rate_note_is_added_only_to_dict_results_when_delayed_or_low(tmp_path):
    from plane_toolchain.rate_budget import USAGE

    class Core:
        def __init__(self, result, used, waited):
            self.result, self.used, self.waited = result, used, waited

        async def execute(self, group, action, arguments):
            usage = USAGE.get()
            usage.budget, usage.used, usage.waited = 45, self.used, self.waited
            return self.result

    async def go(result, used, waited):
        reply = await create_server(Core(result, used, waited)).call_tool(
            "task", dict(action="list", arguments={})
        )
        return reply.content[0].text

    assert asyncio.run(go({"a": 1}, 5, 0)) == '{"a":1}'
    assert asyncio.run(go({"a": 1}, 40, 0)) == '{"a":1,"rate":{"used":40,"budget":45,"waited":0}}'
    assert asyncio.run(go({"a": 1}, 5, 12.4)) == '{"a":1,"rate":{"used":5,"budget":45,"waited":12}}'
    assert asyncio.run(go([1], 44, 30)) == "[1]"
    assert asyncio.run(go("text", 44, 30)) == "text"


@pytest.mark.parametrize(
    ("tool", "action", "arguments", "message"),
    [
        ("workitem", "update", {"workitem_id": "w", "parent": None}, "null for parent"),
        ("module", "update", {"module_id": "m", "lead": None}, "null for lead"),
        ("workitem", "update", {"workitem_id": "w", "start_date": None}, "null for start_date"),
        ("cycle", "update", {"cycle_id": "c", "target_date": None}, "null for target_date"),
        ("workitem", "set", {"workitem_id": "w", "extra": {"cycle": None}}, "null for cycle"),
        ("cycle", "transfer_workitems", {"cycle_id": "c", "new_cycle_id": "d"}, "action"),
        ("project", "change_project_role", {"user_id": "u", "role": 5}, "action"),
        ("workspace", "change_workspace_role", {"user_id": "u", "role": 5}, "action"),
        ("workitem_property", "set_value", {"property_id": "p", "value": "x"}, "action"),
    ],
)
def test_raw_refuses_nulling_transfer_role_and_value_overwrites(
    tmp_path, tool, action, arguments, message
):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(ToolError, match=f"Destructive hosted .*{message}"):
                await core.execute("raw", action, dict(tool=tool, arguments=arguments))
            assert host.calls == []
            try:
                await core.execute(
                    "raw", action, dict(tool=tool, arguments=arguments, destructive=True)
                )
            except ToolError as error:
                assert "Destructive" not in str(error)

    asyncio.run(go())


def test_raw_allows_scalar_updates_that_send_values(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            arguments = {"workitem_id": "w", "priority": "high", "target_date": "2026-01-02"}
            try:
                await core.execute("raw", "update", dict(tool="workitem", arguments=arguments))
            except ToolError as error:
                assert "Destructive" not in str(error)

    asyncio.run(go())


def test_lifecycle_verbs_return_the_stored_fields_they_verified(tmp_path, monkeypatch):
    from plane_toolchain import lifecycle

    monkeypatch.setattr(lifecycle, "today", lambda: "2026-12-05")

    async def go():
        core, _, _ = unit_core(tmp_path)
        server = create_server(core)
        async with core:
            results = []
            for action, arguments in (
                ("start", {"ref": ITEM}),
                ("finish", {"ref": ITEM, "done": True}),
            ):
                result = await server.call_tool("task", dict(action=action, arguments=arguments))
                assert not result.is_error, result.content
                results.append(json.loads(result.content[0].text))
        started, finished = results
        assert started["outcome"] == "started" and started["id"] == ITEM
        assert started["state"] == {"name": "In Progress", "group": "started"}
        assert started["start_date"] == "2026-12-05"
        assert finished["outcome"] == "finished" and finished["target_date"] == "2026-12-05"
        assert finished["state"] == {"name": "Done", "group": "completed"}
        assert "previous_target_date" not in finished

    asyncio.run(go())


def test_relation_delete_without_destructive_is_refused_before_any_hosted_call(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(Exception, match="Destructive hosted action"):
                await core.execute("relation", "delete", {"ref": ITEM, "others": [OTHER]})
            with pytest.raises(Exception, match="Destructive hosted action"):
                await core.execute(
                    "relation", "delete", {"ref": ITEM, "others": [OTHER], "destructive": False}
                )
        assert host.calls == []

    asyncio.run(go())


def test_comment_delete_without_destructive_is_refused_before_any_hosted_call(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(Exception, match="Destructive hosted action"):
                await core.execute("comment", "delete", {"ref": ITEM, "comment_id": OTHER})
        assert host.calls == []

    asyncio.run(go())


def test_comment_delete_removes_one_comment_and_verifies(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        host.comments = [{"id": OTHER}, {"id": ITEM}]
        async with core:
            result = await core.execute(
                "comment", "delete", {"ref": ITEM, "comment_id": OTHER, "destructive": True}
            )
        assert result["status"] == "deleted" and result["comment"] == OTHER
        assert host.comments == [{"id": ITEM}]

    asyncio.run(go())


def page_removal(tmp_path, action, arguments, *, setup=None):
    """Run one Page removal verb against the fake host; return its result or the raised error."""

    async def go():
        core, host, _ = unit_core(tmp_path)
        if setup:
            setup(host)
        async with core:
            try:
                return host, await core.execute("page", action, arguments)
            except Exception as error:
                return host, error

    return asyncio.run(go())


def hosted_actions(host):
    return [c["arguments"].get("action") for c in host.calls if c["tool"] == "page"]


@pytest.mark.parametrize(
    "action,arguments",
    [
        ("archive", {"page_id": PAGE}),
        ("delete", {"page_id": PAGE}),
        ("unlink", {"page_id": PAGE, "task": ITEM}),
    ],
)
def test_page_removals_without_destructive_are_refused_before_any_hosted_call(
    tmp_path, action, arguments
):
    host, error = page_removal(tmp_path, action, arguments)
    assert "Destructive hosted action" in str(error)
    assert host.calls == []


def test_page_archive_archives_one_page_and_verifies(tmp_path):
    host, result = page_removal(tmp_path, "archive", {"page_id": PAGE, "destructive": True})
    assert result["status"] == "archived" and result["title"] == "Example"
    assert result["page_id"] == PAGE and result["archived_at"]
    assert hosted_actions(host).count("archive") == 1


def test_page_archive_of_an_archived_page_is_unchanged(tmp_path):
    host, result = page_removal(
        tmp_path,
        "archive",
        {"page_id": PAGE, "destructive": True},
        setup=lambda host: host.page.update(archived_at="2026-12-01T00:00:00Z"),
    )
    assert result["status"] == "already archived"
    assert "archive" not in hosted_actions(host)


def test_page_archive_of_a_page_in_another_project_is_refused(tmp_path):
    host, error = page_removal(
        tmp_path,
        "archive",
        {"page_id": PAGE, "destructive": True},
        setup=lambda host: host.page.update(project=OTHER),
    )
    assert "not in this project" in str(error)
    assert "archive" not in hosted_actions(host)


def test_page_archive_not_shown_by_the_follow_up_read_fails_verification(tmp_path):
    host, error = page_removal(
        tmp_path,
        "archive",
        {"page_id": PAGE, "destructive": True},
        setup=lambda host: setattr(host, "noop", True),
    )
    assert "not confirmed by readback" in str(error)


def test_page_delete_removes_an_archived_page_and_verifies(tmp_path):
    host, result = page_removal(
        tmp_path,
        "delete",
        {"page_id": PAGE, "destructive": True},
        setup=lambda host: host.page.update(archived_at="2026-12-01T00:00:00Z"),
    )
    assert result["status"] == "deleted" and result["title"] == "Example"
    assert hosted_actions(host).count("delete") == 1


def test_page_delete_of_an_absent_page_is_unchanged_and_sends_no_delete(tmp_path):
    host, result = page_removal(
        tmp_path,
        "delete",
        {"page_id": PAGE, "destructive": True},
        setup=lambda host: setattr(host, "page_deleted", True),
    )
    assert result["status"] == "already absent"
    assert "delete" not in hosted_actions(host)


def test_page_delete_requires_the_page_to_be_archived_first(tmp_path):
    host, error = page_removal(tmp_path, "delete", {"page_id": PAGE, "destructive": True})
    assert "Archive the Page first" in str(error)
    assert "delete" not in hosted_actions(host)


def test_page_delete_of_a_page_in_another_project_is_refused(tmp_path):
    host, error = page_removal(
        tmp_path,
        "delete",
        {"page_id": PAGE, "destructive": True},
        setup=lambda host: host.page.update(project=OTHER, archived_at="2026-12-01"),
    )
    assert "not in this project" in str(error)
    assert "delete" not in hosted_actions(host)


def test_page_delete_still_stored_after_the_delete_fails_verification(tmp_path):
    def setup(host):
        host.page.update(archived_at="2026-12-01T00:00:00Z")
        host.noop = True

    host, error = page_removal(
        tmp_path, "delete", {"page_id": PAGE, "destructive": True}, setup=setup
    )
    assert "not confirmed by readback" in str(error)


def test_page_delete_refused_by_the_hosted_service_says_nothing_changed(tmp_path):
    def setup(host):
        host.page.update(archived_at="2026-12-01T00:00:00Z")
        host.delete_refused = True

    host, error = page_removal(
        tmp_path, "delete", {"page_id": PAGE, "destructive": True}, setup=setup
    )
    assert isinstance(error, ToolError) and "nothing changed" in str(error)
    assert not host.page_deleted


def test_page_unlink_detaches_the_page_and_rereads_the_task_pages(tmp_path):
    host, result = page_removal(
        tmp_path,
        "unlink",
        {"page_id": PAGE, "task": ITEM, "destructive": True},
        setup=lambda host: setattr(
            host, "attached", [{"id": LINK, "page": {"id": PAGE, "name": "Example"}}]
        ),
    )
    assert result["status"] == "unlinked" and result["title"] == "Example"
    assert host.attached == []
    detach = [c for c in host.calls if c["arguments"].get("action") == "detach_from_workitem"]
    assert [c["arguments"]["workitem_page_id"] for c in detach] == [LINK]


def test_page_unlink_of_an_unattached_page_is_unchanged(tmp_path):
    host, result = page_removal(
        tmp_path, "unlink", {"page_id": PAGE, "task": ITEM, "destructive": True}
    )
    assert result["status"] == "already unlinked"
    assert "detach_from_workitem" not in hosted_actions(host)


def test_page_unlink_leaves_a_page_attached_to_another_task_untouched(tmp_path):
    host, result = page_removal(
        tmp_path,
        "unlink",
        {"page_id": OTHER, "task": ITEM, "destructive": True},
        setup=lambda host: setattr(
            host, "attached", [{"id": LINK, "page": {"id": PAGE, "name": "Example"}}]
        ),
    )
    assert result["status"] == "already unlinked"
    assert len(host.attached) == 1


def test_page_unlink_still_attached_after_the_detach_fails_verification(tmp_path):
    def setup(host):
        host.attached = [{"id": LINK, "page": {"id": PAGE, "name": "Example"}}]
        host.noop = True

    host, error = page_removal(
        tmp_path, "unlink", {"page_id": PAGE, "task": ITEM, "destructive": True}, setup=setup
    )
    assert "not confirmed by readback" in str(error)


def test_fields_as_a_list_and_as_a_string_make_the_same_hosted_request(tmp_path):
    async def go():
        sent = []
        for fields in ("name,priority", ["name", "priority"], ["name,priority"]):
            core, host, _ = unit_core(tmp_path)
            async with core:
                await core.execute("task", "list", {"fields": fields})
                await core.execute("module", "tasks", {"module_id": PROJECT, "fields": fields})
            sent.append(host.calls)
        assert sent[0] and sent[0] == sent[1] == sent[2]

    asyncio.run(go())


@pytest.mark.parametrize("fields", [[1], ["name", None], [["name"]], {"name": 1}, 3, True])
def test_fields_with_a_non_string_is_still_refused(tmp_path, fields):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(ToolError):
                await core.execute("task", "list", {"fields": fields})
        assert not host.calls

    asyncio.run(go())


@pytest.mark.parametrize("done", ["true", "TRUE", "False", True, False])
def test_finish_accepts_done_as_a_boolean_or_a_boolean_string(done):
    arguments = {"ref": ITEM, "done": done}
    validate_arguments("task", "finish", arguments)
    assert arguments["done"] is (str(done).lower() == "true")


@pytest.mark.parametrize("done", ["yes", "", " true", "1", 1, None, []])
def test_finish_refuses_any_other_done(done):
    with pytest.raises(UsageError, match="done must be true or false"):
        validate_arguments("task", "finish", {"ref": ITEM, "done": done})


def test_raw_accepts_fields_as_a_list(tmp_path):
    async def go():
        sent = []
        for fields in ("name,priority", ["name", "priority"]):
            core, host, _ = unit_core(tmp_path)
            async with core:
                await core.execute(
                    "raw",
                    "list_workitems",
                    {"tool": "cycle", "arguments": {"fields": fields}},
                )
            sent.append(host.calls)
        assert sent[0] and sent[0] == sent[1]

    asyncio.run(go())
