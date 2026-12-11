"""Read-only measurement of how many result bytes typical Plane reads move, wide versus lean.

Each scenario runs a wide read (what an agent or the toolchain does without server-side
filtering or field selection) and a lean read (PQL, ``fields``, ``count``,
``retrieve_by_identifier``), each through its own Meter. Output carries only fixed scenario
names and byte counts, never identifiers or names read from Plane.
"""

import json
import re
import time
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.connection import ToolError, paginated
from plane_toolchain.facade import INSTRUCTIONS, create_server
from plane_toolchain.github_evidence_cli import GATE_FIELDS
from plane_toolchain.lean_reads import ReadSession
from plane_toolchain.markdown import section_nodes, to_markdown

READ_ACTIONS = frozenset({"list", "retrieve", "retrieve_by_identifier", "count"})


def result_bytes(result: Any) -> int:
    """Size of a decoded tool result as compact UTF-8 JSON."""
    return len(json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode())


class Meter:
    """Call wrapper that refuses writes and totals the result bytes of every read."""

    def __init__(self, call):
        self.call = call
        self.total = 0
        self.requests = 0
        self.seconds = 0.0

    async def __call__(self, name: str, arguments: dict) -> Any:
        if (name, arguments) != ("tools/list", {}) and arguments.get("action") not in READ_ACTIONS:
            raise ToolError("Measurement is read-only")
        started = time.perf_counter()
        try:
            result = await self.call(name, arguments)
        finally:
            self.requests += 1
            self.seconds += time.perf_counter() - started
        self.total += result_bytes(result)
        return result


def row(
    scenario: str,
    wide: int,
    lean: int | None = None,
    wide_meter: "Meter | None" = None,
    lean_meter: "Meter | None" = None,
) -> dict:
    saved = round(100 * (wide - lean) / wide, 1) if wide and lean is not None else None
    result = {"scenario": scenario, "wide_bytes": wide, "lean_bytes": lean, "saved_percent": saved}
    if wide_meter and lean_meter:
        result |= {
            "wide_requests": wide_meter.requests,
            "lean_requests": lean_meter.requests,
            "wide_seconds": round(wide_meter.seconds, 6),
            "lean_seconds": round(lean_meter.seconds, 6),
        }
    return result


# A fixed identifier stands in for a state UUID when sizing a hosted update request.
STATE_PLACEHOLDER = "00000000-0000-4000-8000-000000000000"


def facade_call(tool: str, action: str, **arguments: Any) -> dict:
    """The facade tool-call payload for one verb, in the same shape as a hosted call."""
    return {"name": tool, "arguments": {"action": action, "arguments": arguments}}


async def facade_listing() -> dict:
    """The facade's own tools/list result, built offline from the registered tools."""
    tools = await create_server(None).list_tools()
    return {"tools": [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]}


def tool_bytes(listing: dict, names: tuple[str, ...]) -> int:
    return sum(result_bytes(t) for t in listing.get("tools", []) if t.get("name") in names)


def largest_section(html: str) -> tuple[str, str]:
    """Title and Markdown body of the Page's largest uniquely titled section."""
    best: tuple[int, str, str] | None = None
    for heading in BeautifulSoup(html, "html.parser").find_all(re.compile(r"h[1-6]")):
        title = heading.get_text(" ", strip=True)
        try:
            nodes = section_nodes(html, title)
        except ValueError:
            continue
        markdown = to_markdown("".join(str(node) for node in nodes[1:]))
        if best is None or len(markdown) > best[0]:
            best = (len(markdown), title, markdown)
    if best is None:
        raise ToolError("Page needs a heading for the section write measurement")
    return best[1], best[2]


async def session_rows(call, project, task, page_facts, schemas, lean_schemas, skill_bytes):
    """Totals for one fixed script: start a task, read its acceptance, patch a Page section,
    finish the task. Built from payload sizes; no write is sent. An update response is taken
    to be the size of the retrieve result it replaces."""
    meter = Meter(call)
    page_retrieve = {"action": "retrieve", "project_id": project, "page_id": "x" * 36}
    by_identifier = {"action": "retrieve_by_identifier", "workitem_identifier": task}
    wide_task = await meter("workitem", by_identifier)
    reader = ReadSession(meter)
    lean_task = result_bytes(await reader.task_show(project, task))
    try:
        acceptance = await reader.task_show(project, task, section="Acceptance")
    except UsageError:
        acceptance = await reader.task_show(project, task)
    wide_read = result_bytes({"name": "workitem", "arguments": by_identifier}) + result_bytes(
        wide_task
    )
    state = {
        "action": "update",
        "project_id": project,
        "workitem_id": wide_task["id"],
        "state": STATE_PLACEHOLDER,
    }
    wide_state = result_bytes({"name": "workitem", "arguments": state}) + result_bytes(wide_task)
    wide_page = (
        result_bytes({"name": "page", "arguments": page_retrieve})
        + result_bytes(page_facts["retrieved"])
        + page_facts["wide_update"]
        + result_bytes(page_facts["retrieved"])
    )
    wide_steps = [wide_read + wide_state, wide_read, wide_page, wide_read + wide_state]
    ref = {"ref": task}
    lean_start = result_bytes(facade_call("task", "start", **ref)) + lean_task
    lean_finish = result_bytes(facade_call("task", "finish", done=True, **ref)) + lean_task
    lean_read = result_bytes(facade_call("task", "show", section="Acceptance", **ref))
    lean_read += result_bytes(acceptance)
    lean_page = page_facts["lean_update"] + page_facts["shown"]
    lean_steps = [lean_start, lean_read, lean_page, lean_finish]
    wide_fixed, lean_fixed = skill_bytes, len(INSTRUCTIONS.encode())
    wide_demand = tool_bytes(schemas, ("workitem", "page"))
    lean_demand = tool_bytes(lean_schemas, ("task", "page"))
    return [
        row(
            "session total, schemas loaded at start",
            wide_fixed + result_bytes(schemas) + sum(wide_steps),
            lean_fixed + result_bytes(lean_schemas) + sum(lean_steps),
        ),
        row(
            "session total, schemas loaded on demand",
            wide_fixed + wide_demand + sum(wide_steps),
            lean_fixed + lean_demand + sum(lean_steps),
        ),
    ]


async def measure(
    call,
    project: str,
    task: str,
    page: str | None = None,
    child_page: str | None = None,
    *,
    baseline_only: bool = False,
) -> list[dict]:
    """Run every scenario against one project; task is an identifier such as PTC-12."""
    schemas = await Meter(call)("tools/list", {})
    skill = Path(__file__).resolve().parents[2] / "templates/project/skills/plane-tasks/SKILL.md"
    skill_bytes = len(skill.read_bytes())
    lean_schemas = await facade_listing()
    create_markdown = (
        "## Context\n\nMeasure a task creation.\n\n## Scope\n\n- Example scope.\n\n"
        "## Acceptance\n\n- Example acceptance."
    )
    rows = [
        row("hosted tool schemas", result_bytes(schemas), result_bytes(lean_schemas)),
        row("plane-tasks skill", skill_bytes),
        row("facade instructions", len(INSTRUCTIONS.encode())),
        row(
            "task create request",
            result_bytes(
                {
                    "name": "workitem",
                    "arguments": {
                        "action": "create",
                        "project_id": project,
                        "name": "Measurement example",
                        "priority": "medium",
                        "description_html": (
                            "<h2>Context</h2><p>Measure a task creation.</p>"
                            "<h2>Scope</h2><ul><li>Example scope.</li></ul>"
                            "<h2>Acceptance</h2><ul><li>Example acceptance.</li></ul>"
                        ),
                    },
                }
            ),
            result_bytes(
                facade_call(
                    "task",
                    "create",
                    name="Measurement example",
                    priority="medium",
                    markdown=create_markdown,
                )
            ),
        ),
    ]
    page_facts: dict = {}
    listing = {"action": "list", "project_id": project}
    sequence = int(task.rsplit("-", 1)[1])
    found: dict = {}

    async def high_wide(meter):
        return [r for r in await paginated(meter, "workitem", listing) if r["priority"] == "high"]

    async def high_lean(meter):
        pql = {"pql": 'priority = "high"', "fields": "id,sequence_id,name,state"}
        return await paginated(meter, "workitem", dict(listing, **pql))

    async def totals_wide(meter):
        return await paginated(meter, "workitem", listing)

    async def totals_lean(meter):
        return await meter(
            "workitem", {"action": "count", "project_id": project, "group_by": "state_id"}
        )

    async def resolve_wide(meter):
        matches = [
            r for r in await paginated(meter, "workitem", listing) if r["sequence_id"] == sequence
        ]
        if not matches:
            raise ToolError("Task not found in project list")
        return matches[0]

    async def resolve_lean(meter):
        arguments = {
            "action": "retrieve_by_identifier",
            "workitem_identifier": task,
            "fields": "id,sequence_id,name",
        }
        found.update(await meter("workitem", arguments))

    async def read_wide(meter):
        retrieve = {"action": "retrieve", "project_id": project, "workitem_id": found["id"]}
        return await meter("workitem", retrieve)

    async def read_lean(meter):
        retrieve = {"action": "retrieve", "project_id": project, "workitem_id": found["id"]}
        return await meter("workitem", dict(retrieve, fields="name,state"))

    async def gate_wide(meter):
        # The earlier gate resolution: list the whole project to index it by identifier.
        return await paginated(meter, "workitem", dict(listing, fields="id,sequence_id"))

    async def gate_lean(meter):
        # The targeted gate resolution: one retrieve by identifier per distinct reference.
        arguments = {
            "action": "retrieve_by_identifier",
            "workitem_identifier": task,
            "fields": ",".join(GATE_FIELDS),
        }
        return await meter("workitem", arguments)

    scenarios = [
        ("high-priority tasks", high_wide, high_lean),
        ("totals by state", totals_wide, totals_lean),
        ("resolve identifier", resolve_wide, resolve_lean),
        ("read state and name", read_wide, read_lean),
        ("gate resolution", gate_wide, gate_lean),
    ]
    if page:
        arguments = {"action": "retrieve", "project_id": project, "page_id": page}
        result = await Meter(call)("page", arguments)
        html = result.get("description_html")
        if not isinstance(html, str):
            raise ToolError("Page has no HTML body to measure")
        shown = await ReadSession(Meter(call)).page_show(project, page)
        rows.append(row("Page read", result_bytes(result), result_bytes(shown)))
        page_facts.update(retrieved=result, shown=result_bytes(shown))
        # Change one paragraph in the first section, retaining surrounding HTML.
        heading = re.search(r"<h([1-6])\b[^>]*>.*?</h\1>", html, re.IGNORECASE | re.DOTALL)
        if heading is None:
            raise ToolError("Page needs a heading for the section write measurement")
        following = re.search(r"<h[1-6]\b", html[heading.end() :], re.IGNORECASE)
        end = heading.end() + following.start() if following else len(html)
        paragraph = re.search(
            r"<p\b[^>]*>.*?</p>", html[heading.end() : end], re.IGNORECASE | re.DOTALL
        )
        start = heading.end() + paragraph.start() if paragraph else heading.end()
        stop = heading.end() + paragraph.end() if paragraph else heading.end()
        updated = html[:start] + "<p>Updated measurement section.</p>" + html[stop:]
        title, body = largest_section(html)
        wide_update = {
            "name": "page",
            "arguments": dict(arguments, action="update", description_html=updated),
        }
        lean_update = facade_call("page", "patch", page_id=page, section=title, markdown=body)
        page_facts.update(
            wide_update=result_bytes(wide_update), lean_update=result_bytes(lean_update)
        )
        rows.append(
            row(
                "Page section update request",
                page_facts["wide_update"],
                page_facts["lean_update"],
            )
        )
    if baseline_only:
        return rows
    if page and child_page:

        async def section_wide(meter):
            return await meter(
                "page", {"action": "retrieve", "project_id": project, "page_id": page}
            )

        async def section_lean(meter):
            arguments = {"action": "retrieve", "project_id": project, "page_id": child_page}
            return await meter("page", arguments)

        scenarios.append(("plan section", section_wide, section_lean))
    for name, wide, lean in scenarios:
        wide_meter, lean_meter = Meter(call), Meter(call)
        await wide(wide_meter)
        await lean(lean_meter)
        rows.append(row(name, wide_meter.total, lean_meter.total, wide_meter, lean_meter))
    if page:
        rows.extend(
            await session_rows(call, project, task, page_facts, schemas, lean_schemas, skill_bytes)
        )
    return rows
