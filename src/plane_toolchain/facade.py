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
from plane_toolchain.settings import Settings
from plane_toolchain.rate_budget import USAGE
from plane_toolchain.verbs import FacadeCore

INSTRUCTIONS = """Plane owns scope, acceptance and status. Read the task before writing. Start only active work. For a human decision, post the exact question and options, add awaiting-decision, and pause unless other work continues. Remove the label when answered. Finish with done once acceptance is met and the change is merged; hand delivery to the next release's task with release, never by keeping the task open. Preserve unrelated work and planned dates under project policy. Use Markdown task sections Context, Scope and Acceptance, with lists for Scope and Acceptance. New tasks need urgent, high, medium or low priority. Put planning narratives in project Pages. Bodies are Markdown both ways: the facade converts to and from Plane's HTML, so never send or expect HTML. Existing Page edits use patch with a heading or append_section. A stored write response verifies a write. Uncertain outcomes require a read before retry. Credentials remain in the environment. raw serves hosted actions without a verb and requires sparse fields where supported. Read local AGENTS.md for the project's decisions and exact lifecycle conventions."""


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
        USAGE.reset()
        try:
            result = await core.execute(group, action, arguments)
        except (ToolError, PendingWriteError) as error:
            raise MCPToolError(str(error)) from None
        # Only a dict result can carry the note without changing its shape.
        if isinstance(result, dict) and (note := USAGE.note()):
            result = {**result, "rate": note}
        # Compact JSON: the SDK would otherwise indent every result, and indentation costs tokens.
        return (
            result
            if isinstance(result, str)
            else json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        )

    @server.tool(structured_output=False)
    async def task(
        action: str,
        arguments: dict[str, Any],
    ) -> Any:
        """Task verbs. Optional project UUID. show(ref or up to 10 refs,fields?,section?); a list returns {"tasks":[{"ref",...fields or "error"}]}. fields may name description for the Markdown body. list(fields?,pql?,per_page?,cursor?,complete?). count(pql?,group_by?). search(query) finds task names in the project. projects() lists the workspace's projects; states(), labels() and members() list the project's. create(name,priority,markdown,module?,dependencies?,parent?,state?,labels?,assignees?,start?:true). Labels and assignees are lists of names; state is a name; start applies the start rules and excludes state; awaiting-decision is refused as a label. update(ref, any of name/state/priority/add_label/remove_label/assign/unassign/parent/clear_parent:true in one call, or section,markdown). repair(ref) removes empty list items and whitespace between blocks; repair(all or every_project, apply?) finds them in the project or workspace and repairs only with apply. archive/delete(ref,destructive:true) on the owner's request. start/unblock(ref,comment?). pause(ref,done,remaining,next_step). block(ref,question,options,keep_active?). finish(ref,done?,release?,comment?) links the next release's task, which it never starts. start, unblock and finish take an optional Markdown comment, posted once after the change is verified; the result adds comment_id, or comment_error when only the comment failed (do not repeat the change). Lifecycle accepts if_unchanged_since and returns the confirmed fields; no read is needed after it. state_create(name,color,group,description?), state_update(state,name?/color?/group?/description?), label_create(name,color?,description?,parent?) and label_update(label,name?/color?/description?/parent?) change shared configuration; state_delete(state,destructive:true) and label_delete(label,destructive:true) delete one on the owner's request. color is #RRGGBB, group is backlog, unstarted, started, completed or cancelled. Refused unless the owner set PLANE_AGENT_CONFIG_WRITES=true in config/local.env."""
        return await invoke("task", action, arguments)

    @server.tool(structured_output=False)
    async def page(action: str, arguments: dict[str, Any]) -> Any:
        """Page verbs. Optional project UUID. list(). show(page_id,section?). create(name,body,parent_id?,access?,task?) attaches the new Page to a task in the same call. patch(page_id,markdown,section? or append_section?). link(page_id,task). attached(task) lists the Pages attached to a task. archive, delete(page_id,destructive:true) and unlink(page_id,task,destructive:true) on the owner's request. Bodies are Markdown both ways; never send or expect HTML."""
        return await invoke("page", action, arguments)

    @server.tool(structured_output=False)
    async def comment(action: str, arguments: dict[str, Any]) -> Any:
        """Comment verbs. Optional project UUID. list(ref,per_page?,cursor?,complete?). add(ref,body). delete(ref,comment_id,destructive:true) on the owner's request. Bodies are Markdown both ways; never send or expect HTML."""
        return await invoke("comment", action, arguments)

    @server.tool(structured_output=False)
    async def relation(action: str, arguments: dict[str, Any]) -> Any:
        """Relation verbs. Optional project UUID. list(ref). add(ref,others,type?). delete(ref,others,type?,destructive:true) on the owner's request. plan(pairs,apply?). Pairs contain blocked/blocker task identifiers. Default type is blocked_by."""
        return await invoke("relation", action, arguments)

    @server.tool(structured_output=False)
    async def module(action: str, arguments: dict[str, Any]) -> Any:
        """Module verbs. Optional project UUID. list(). show(module_id). tasks(module_id,fields?,per_page?,cursor?,complete?). create(name,description?,status?,start_date?,target_date?,lead?,members?). update(module_id, any create field). add/remove(module_id,tasks). archive/delete(module_id,destructive:true) on the owner's request. Status: backlog, planned, in-progress, paused, completed or cancelled. Dates YYYY-MM-DD; lead and members are member UUIDs."""
        return await invoke("module", action, arguments)

    @server.tool(structured_output=False)
    async def intake(action: str, arguments: dict[str, Any]) -> Any:
        """Intake verbs. Optional project UUID. list(status?,per_page?,cursor?,complete?) gives lean rows with status words. show(ref) gives the Markdown body. add(name,priority,markdown,force?) checks tasks and pending items for duplicates first. accept/decline(ref), snooze(ref,until YYYY-MM-DD) and duplicate(ref,of) triage, and are refused unless the owner set PLANE_AGENT_CONFIG_WRITES=true in config/local.env. delete(ref,destructive:true) also needs that switch and the owner's request. ref and of are task identifiers or UUIDs of this project."""
        return await invoke("intake", action, arguments)

    @server.tool(structured_output=False)
    async def raw(
        action: str,
        tool: str,
        arguments: dict[str, Any],
        project: str | None = None,
        destructive: bool = False,
        full: bool = False,
    ) -> Any:
        """One hosted action without a verb. Use read for a hosted tool without action. Pass only that action's supported arguments. Sparse read fields are required where supported. project_id defaults to the configured project (or the one project names) when the hosted action documents it, and an explicit project_id must be that same project. Bodies are Markdown both ways: write Markdown in any `*_html` argument, which the facade converts and refuses when it already is HTML, and read `description` and `comment` in place of `description_html` and `comment_html`, with the stripped, binary and JSON body copies left out. Archive, delete and remove actions need destructive true and only on the owner's request. Page create and update results are trimmed to id, name, access, updated_at, body_length and body_sha256, and a failed PQL query returns its error with a short hint; pass full true to keep every other hosted field, including the body copies and a Page write's body check, unchanged; bodies are still Markdown."""
        return await invoke(
            "raw",
            action,
            {
                "tool": tool,
                "arguments": arguments,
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
