"""The project-local stdio adapter for the shared Plane verb core."""

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError

from plane_toolchain.cli import quiet_logging
from plane_toolchain.cli_commands import UsageError
from plane_toolchain.connection import PendingWriteError, ToolError
from plane_toolchain.facade_help import actions, help_text
from plane_toolchain.settings import Settings
from plane_toolchain.rate_budget import USAGE, Usage
from plane_toolchain.verbs import FacadeCore

INSTRUCTIONS = """Plane owns scope, acceptance and status. Read the task before writing. Start only active work. For a human decision, post the exact question and options, add awaiting-decision, and pause unless other work continues. Remove the label when answered. In Progress never marks related work or process to come. Finish with done once acceptance is met and the code change is committed, before any merge; hand delivery to the next release's task with release. Preserve unrelated work and planned dates under project policy. Use Markdown task sections Context, Scope and Acceptance, with lists for Scope and Acceptance. New tasks need urgent, high, medium or low priority. Put planning narratives in project Pages. Bodies are Markdown both ways: the facade converts to and from Plane's HTML, so never send HTML. Existing Page edits use patch with a heading or append_section. A stored write response verifies a write. Uncertain outcomes require a read before retry. Credentials remain in the environment. raw serves hosted actions without a verb and requires sparse fields where supported. Each tool lists its actions; call it with action help and arguments {"action":name} for that action's arguments and rules before first use. Archive, delete, unlink and raw removals need destructive true, only on the owner's request. Configuration writes and intake triage are refused unless the owner set PLANE_AGENT_CONFIG_WRITES=true. Read local AGENTS.md for the project's decisions and exact lifecycle conventions."""


SUMMARY = {
    "task": "Plane tasks: reads, writes, lifecycle and project configuration.",
    "page": "Project Pages.",
    "comment": "Task comments.",
    "relation": "Task relations.",
    "project": "Project settings and features.",
    "module": "Modules.",
    "intake": "Intake items.",
}
RAW_DESCRIPTION = (
    "One hosted Plane action that has no verb: tool, action and that action's arguments, with "
    "optional project, destructive and full. Call with action help for the rules."
)


def describe(tool):
    """A tool's listing description: its purpose and action names. help gives the rest."""
    return f"{SUMMARY[tool]} Actions: {', '.join(actions(tool))}, help."


async def warn_on_contract_drift(core):
    """Check the hosted contract once and log any drift to stderr; never raise.

    The check runs in the background after the session starts, so a slow or failing hosted call
    cannot delay or fail a request. A disabled project makes no hosted call."""
    try:
        if core.environment().get("PLANE_ENABLED") != "true":
            return
        result = await core.execute("contract", "check", {})
    except asyncio.CancelledError:
        raise
    except Exception as error:
        print(f"plane facade: hosted contract check: {error}", file=sys.stderr)
        return
    if result.get("fallback"):
        print(
            "plane facade: hosted contract checked tool-wide only for "
            + ", ".join(result["fallback"]),
            file=sys.stderr,
        )


def create_server(core):
    @asynccontextmanager
    async def lifespan(server):
        async with core:
            check = asyncio.create_task(warn_on_contract_drift(core))
            try:
                yield
            finally:
                check.cancel()
                await asyncio.gather(check, return_exceptions=True)

    server = MCPServer("plane", instructions=INSTRUCTIONS, lifespan=lifespan)

    async def invoke(group, action, arguments):
        # help is answered here: it needs no connection and makes no hosted call.
        arguments = {} if arguments is None else arguments
        if action == "help":
            name = arguments.get("action")
            try:
                return help_text(group, name)
            except UsageError as error:
                raise MCPToolError(str(error)) from None
        usage = Usage()
        USAGE.set(usage)
        try:
            result = await core.execute(group, action, arguments)
        except (ToolError, PendingWriteError) as error:
            raise MCPToolError(str(error)) from None
        # Only a dict result can carry the note without changing its shape.
        if isinstance(result, dict) and (note := usage.note()):
            result = {**result, "rate": note}
        # Compact JSON: the SDK would otherwise indent every result, and indentation costs tokens.
        return (
            result
            if isinstance(result, str)
            else json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        )

    @server.tool(structured_output=False, description=describe("task"))
    async def task(
        action: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        return await invoke("task", action, arguments)

    @server.tool(structured_output=False, description=describe("page"))
    async def page(action: str, arguments: dict[str, Any] | None = None) -> Any:
        return await invoke("page", action, arguments)

    @server.tool(structured_output=False, description=describe("comment"))
    async def comment(action: str, arguments: dict[str, Any] | None = None) -> Any:
        return await invoke("comment", action, arguments)

    @server.tool(structured_output=False, description=describe("relation"))
    async def relation(action: str, arguments: dict[str, Any] | None = None) -> Any:
        return await invoke("relation", action, arguments)

    @server.tool(structured_output=False, description=describe("project"))
    async def project(action: str, arguments: dict[str, Any] | None = None) -> Any:
        return await invoke("project", action, arguments)

    @server.tool(structured_output=False, description=describe("module"))
    async def module(action: str, arguments: dict[str, Any] | None = None) -> Any:
        return await invoke("module", action, arguments)

    @server.tool(structured_output=False, description=describe("intake"))
    async def intake(action: str, arguments: dict[str, Any] | None = None) -> Any:
        return await invoke("intake", action, arguments)

    @server.tool(structured_output=False, description=RAW_DESCRIPTION)
    async def raw(
        action: str,
        tool: str = "",
        arguments: dict[str, Any] | None = None,
        project: str | None = None,
        destructive: bool = False,
        full: bool = False,
    ) -> Any:
        return await invoke(
            "raw",
            action,
            {
                "tool": tool,
                "arguments": arguments or {},
                "project": project,
                "destructive": destructive,
                "full": full,
            },
        )

    return server


LAUNCHER_HINT = (
    "start the facade with templates/project/plane.sh mcp (or .plane/plane.sh mcp), "
    "which reads the project configuration and supplies PLANE_API_KEY"
)


def startup_problem(core):
    """Return why an enabled facade could not connect, or None; disabled starts stay allowed."""
    try:
        values = core.environment()
        if values.get("PLANE_ENABLED") == "true":
            Settings.from_env(values)
    except (ValueError, ToolError, UsageError) as error:
        return str(error)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-contract", action="store_true", help="read-only hosted schema check"
    )
    options = parser.parse_args(argv)
    core = FacadeCore(env=os.environ)
    with quiet_logging():
        if options.check_contract:

            async def check():
                async with core:
                    return await core.execute("contract", "check", {})

            try:
                print(json.dumps(asyncio.run(check()), sort_keys=True))
            except ToolError as error:
                print(str(error), file=sys.stderr)
                return 1
        else:
            problem = startup_problem(core)
            if problem:
                print(f"plane facade cannot start: {problem}; {LAUNCHER_HINT}", file=sys.stderr)
                return 1
            create_server(core).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
