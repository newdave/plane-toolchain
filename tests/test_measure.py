"""Read-only wide-versus-lean measurement of Plane reads."""

import asyncio
import json
import re

import pytest
from plane_toolchain import measure
from plane_toolchain.connection import ToolError

PROJECT = "11111111-1111-4111-8111-111111111111"
TASK_ID = "22222222-2222-4222-8222-222222222222"
PAGE = "33333333-3333-4333-8333-333333333333"
CHILD = "44444444-4444-4444-8444-444444444444"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def wide_row(n, priority="high"):
    return {
        "id": TASK_ID if n == 7 else f"row-{n}",
        "sequence_id": n,
        "name": f"Task {n}",
        "priority": priority,
        "state": "s",
        "external_source": None,
        "external_id": None,
        "description_html": "<p>" + "x" * 200 + "</p>",
    }


class Fake:
    """Plane tools the measurement reads; two list pages of wide rows."""

    def __init__(self, rows=None):
        self.calls = []
        self.rows = [wide_row(n, "high" if n % 2 else "low") for n in range(1, 9)]
        if rows is not None:
            self.rows = rows

    async def call(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        if name == "tools/list":
            return {"tools": [{"name": "workitem", "inputSchema": {"type": "object"}}]}
        action = arguments["action"]
        fields = arguments.get("fields")

        def trim(row):
            return {k: row[k] for k in fields.split(",") if k in row} if fields else row

        if name == "page":
            return {"id": arguments["page_id"], "description_html": "<h2>Context</h2><p>body</p>"}
        if action == "list":
            half = len(self.rows) // 2
            first = not arguments.get("cursor")
            rows = self.rows[:half] if first else self.rows[half:]
            return {
                "results": [trim(r) for r in rows],
                "next_page_results": first and bool(self.rows[half:]),
                "next_cursor": "c2" if first else None,
            }
        if action == "count":
            return {"grouped_counts": {"s": {"count": len(self.rows)}}}
        row = self.rows[6] if self.rows else {"id": TASK_ID}
        return trim(row)


def run(coroutine):
    return asyncio.run(coroutine)


def test_result_bytes_is_compact_utf8_json():
    assert measure.result_bytes({"a": [1, 2], "b": "é"}) == len('{"a":[1,2],"b":"é"}'.encode())


def test_meter_refuses_write_actions():
    fake = Fake()
    meter = measure.Meter(fake.call)
    for action in ("create", "update", "delete", "archive"):
        with pytest.raises(ToolError, match="Measurement is read-only"):
            run(meter("workitem", {"action": action}))
    assert fake.calls == []


def test_meter_adds_result_bytes():
    fake = Fake()
    meter = measure.Meter(fake.call)
    result = run(meter("workitem", {"action": "count", "project_id": PROJECT}))
    assert meter.total == measure.result_bytes(result)


def test_measure_sums_every_page_of_a_paginated_read():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7"))
    gate = next(r for r in rows if r["scenario"] == "gate resolution")
    pages = [
        measure.result_bytes(
            {"results": fake.rows[:4], "next_page_results": True, "next_cursor": "c2"}
        ),
        measure.result_bytes(
            {"results": fake.rows[4:], "next_page_results": False, "next_cursor": None}
        ),
    ]
    assert gate["wide_bytes"] == sum(pages)


def test_measure_skips_plan_section_without_pages():
    names = [r["scenario"] for r in run(measure.measure(Fake().call, PROJECT, "PTC-7"))]
    assert names == [
        "hosted tool schemas",
        "plane-tasks skill",
        "task create request",
        "high-priority tasks",
        "totals by state",
        "resolve identifier",
        "read state and name",
        "gate resolution",
    ]


def test_measure_plan_section_with_pages():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7", page=PAGE, child_page=CHILD))
    assert rows[-1]["scenario"] == "plan section"
    pages = [a for name, a in fake.calls if name == "page"]
    assert pages == [
        {"action": "retrieve", "project_id": PROJECT, "page_id": PAGE},
        {"action": "retrieve", "project_id": PROJECT, "page_id": PAGE},
        {"action": "retrieve", "project_id": PROJECT, "page_id": CHILD},
    ]


def test_measure_saved_percent_null_when_wide_is_zero():
    assert measure.row("x", 0, 0) == {
        "scenario": "x",
        "wide_bytes": 0,
        "lean_bytes": 0,
        "saved_percent": None,
    }
    assert measure.row("x", 200, 50)["saved_percent"] == 75.0


def test_measure_lean_calls_use_pql_fields_and_count():
    fake = Fake()
    run(measure.measure(fake.call, PROJECT, "PTC-7"))
    calls = [(name, {k: v for k, v in a.items() if k != "cursor"}) for name, a in fake.calls]
    lean = [
        (
            "workitem",
            {
                "action": "list",
                "project_id": PROJECT,
                "pql": 'priority = "high"',
                "fields": "id,sequence_id,name,state",
                "per_page": 100,
            },
        ),
        ("workitem", {"action": "count", "project_id": PROJECT, "group_by": "state_id"}),
        (
            "workitem",
            {
                "action": "retrieve_by_identifier",
                "workitem_identifier": "PTC-7",
                "fields": "id,sequence_id,name",
            },
        ),
        (
            "workitem",
            {
                "action": "retrieve",
                "project_id": PROJECT,
                "workitem_id": TASK_ID,
                "fields": "name,state",
            },
        ),
        (
            "workitem",
            {
                "action": "list",
                "project_id": PROJECT,
                "fields": "id,external_source,external_id",
                "per_page": 100,
            },
        ),
    ]
    for call in lean:
        assert call in calls, call


def test_measure_wide_reads_return_what_the_lean_read_finds():
    fake = Fake()
    run(measure.measure(fake.call, PROJECT, "PTC-7"))
    wide = [a for name, a in fake.calls if a.get("action") == "retrieve" and "fields" not in a]
    assert wide == [{"action": "retrieve", "project_id": PROJECT, "workitem_id": TASK_ID}]


def test_measure_identifier_missing_from_list_is_an_error():
    fake = Fake([wide_row(n) for n in range(1, 4)])
    with pytest.raises(ToolError, match="Task not found in project list"):
        run(measure.measure(fake.call, PROJECT, "PTC-99"))


def test_measure_output_has_no_identifiers():
    rows = run(measure.measure(Fake().call, PROJECT, "PTC-7", page=PAGE, child_page=CHILD))
    text = json.dumps(rows)
    assert "PTC-7" not in text
    assert not UUID.search(text)
    assert "Task 7" not in text


def test_baseline_scenarios_count_payloads_without_sending_writes():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7", page=PAGE))
    indexed = {r["scenario"]: r for r in rows}
    assert indexed["hosted tool schemas"]["wide_bytes"] == measure.result_bytes(
        {"tools": [{"name": "workitem", "inputSchema": {"type": "object"}}]}
    )
    assert indexed["Page read"]["lean_bytes"] == len("<h2>Context</h2><p>body</p>".encode())
    assert indexed["Page section update request"]["wide_bytes"] > 100
    assert indexed["task create request"]["wide_bytes"] > 100
    assert indexed["plane-tasks skill"]["wide_bytes"] > 0
    assert all(
        args.get("action") in measure.READ_ACTIONS or name == "tools/list"
        for name, args in fake.calls
    )
    assert indexed["hosted tool schemas"]["lean_bytes"] is None
    assert indexed["task create request"]["saved_percent"] is None


def test_meter_refuses_tools_list_with_arguments():
    fake = Fake()
    with pytest.raises(ToolError, match="Measurement is read-only"):
        run(measure.Meter(fake.call)("tools/list", {"action": "create"}))
    assert not fake.calls


def test_page_baseline_requires_html_with_a_heading():
    async def call(name, arguments):
        if name == "page":
            return {"description_html": "<p>No heading</p>"}
        return await Fake().call(name, arguments)

    with pytest.raises(ToolError, match="Page needs a heading"):
        run(measure.measure(call, PROJECT, "PTC-7", page=PAGE))


def test_section_write_estimate_preserves_sibling_sections_and_wrappers(monkeypatch):
    html = "<div><h2>First</h2><p>Old</p><h2>Second</h2><p>Keep</p></div>"
    measured = []
    original = measure.result_bytes

    def capture(value):
        measured.append(value)
        return original(value)

    async def call(name, arguments):
        if name == "page":
            return {"description_html": html}
        return await Fake().call(name, arguments)

    monkeypatch.setattr(measure, "result_bytes", capture)
    run(measure.measure(call, PROJECT, "PTC-7", page=PAGE))
    payload = next(value for value in measured if value.get("name") == "page")
    assert payload["arguments"]["description_html"] == (
        "<div><h2>First</h2><p>Updated measurement section.</p><h2>Second</h2><p>Keep</p></div>"
    )


def test_baseline_only_without_page_performs_only_schema_read():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7", baseline_only=True))
    assert len(rows) == 3
    assert fake.calls == [("tools/list", {})]
