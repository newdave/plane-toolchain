"""Read-only measurement of how many result bytes typical Plane reads move, wide versus lean.

Each scenario runs a wide read (what an agent or the toolchain does without server-side
filtering or field selection) and a lean read (PQL, ``fields``, ``count``,
``retrieve_by_identifier``), each through its own Meter. Output carries only fixed scenario
names and byte counts, never identifiers or names read from Plane.
"""

import json
import re
from pathlib import Path
from typing import Any

from plane_toolchain.connection import ToolError, paginated
from plane_toolchain.github_evidence_cli import GATE_FIELDS

READ_ACTIONS = frozenset({"list", "retrieve", "retrieve_by_identifier", "count"})


def result_bytes(result: Any) -> int:
    """Size of a decoded tool result as compact UTF-8 JSON."""
    return len(json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode())


class Meter:
    """Call wrapper that refuses writes and totals the result bytes of every read."""

    def __init__(self, call):
        self.call = call
        self.total = 0

    async def __call__(self, name: str, arguments: dict) -> Any:
        if (name, arguments) != ("tools/list", {}) and arguments.get("action") not in READ_ACTIONS:
            raise ToolError("Measurement is read-only")
        result = await self.call(name, arguments)
        self.total += result_bytes(result)
        return result


def row(scenario: str, wide: int, lean: int | None = None) -> dict:
    saved = round(100 * (wide - lean) / wide, 1) if wide and lean is not None else None
    return {"scenario": scenario, "wide_bytes": wide, "lean_bytes": lean, "saved_percent": saved}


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
    rows = [
        row("hosted tool schemas", result_bytes(schemas)),
        row("plane-tasks skill", len(skill.read_bytes())),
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
        ),
    ]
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
        return await paginated(meter, "workitem", listing)

    async def gate_lean(meter):
        return await paginated(meter, "workitem", dict(listing, fields=",".join(GATE_FIELDS)))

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
        rows.append(row("Page read", result_bytes(result), len(html.encode())))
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
        rows.append(
            row(
                "Page section update request",
                result_bytes(
                    {
                        "name": "page",
                        "arguments": dict(arguments, action="update", description_html=updated),
                    }
                ),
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
        rows.append(row(name, wide_meter.total, lean_meter.total))
    return rows
