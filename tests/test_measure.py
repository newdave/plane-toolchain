"""Read-only wide-versus-lean measurement of Plane reads."""

import asyncio
import json
import re

import pytest
from plane_toolchain import measure
from plane_toolchain.connection import ToolError
from plane_toolchain.facade import INSTRUCTIONS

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
    trimmed = [{"id": r["id"], "sequence_id": r["sequence_id"]} for r in fake.rows]
    pages = [
        measure.result_bytes(
            {"results": trimmed[:4], "next_page_results": True, "next_cursor": "c2"}
        ),
        measure.result_bytes(
            {"results": trimmed[4:], "next_page_results": False, "next_cursor": None}
        ),
    ]
    assert gate["wide_bytes"] == sum(pages)


def test_measure_records_request_counts_and_latency_for_gate_resolution():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7"))
    gate = next(r for r in rows if r["scenario"] == "gate resolution")
    assert (gate["wide_requests"], gate["lean_requests"]) == (2, 1)
    assert gate["wide_seconds"] >= 0 and gate["lean_seconds"] >= 0
    lookups = [a for _, a in fake.calls if a.get("action") == "retrieve_by_identifier"]
    assert {
        "action": "retrieve_by_identifier",
        "workitem_identifier": "PTC-7",
        "fields": "id,sequence_id,project",
    } in lookups


def test_measure_skips_plan_section_without_pages():
    names = [r["scenario"] for r in run(measure.measure(Fake().call, PROJECT, "PTC-7"))]
    assert names == [
        "hosted tool schemas",
        "plane-tasks skill",
        "facade instructions",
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
    assert rows[-3]["scenario"] == "plan section"
    pages = [a for name, a in fake.calls if name == "page"]
    assert pages == [
        {"action": "retrieve", "project_id": PROJECT, "page_id": PAGE},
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
                "fields": "id,sequence_id",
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
    shown = {"name": None, "description": "## Context\n\nbody"}
    assert indexed["Page read"]["lean_bytes"] == measure.result_bytes(shown)
    assert indexed["Page section update request"]["wide_bytes"] > 100
    assert indexed["task create request"]["wide_bytes"] > 100
    assert indexed["plane-tasks skill"]["wide_bytes"] > 0
    assert all(
        args.get("action") in measure.READ_ACTIONS or name == "tools/list"
        for name, args in fake.calls
    )
    assert indexed["plane-tasks skill"]["lean_bytes"] is None
    assert indexed["plane-tasks skill"]["saved_percent"] is None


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
    payload = next(
        value
        for value in measured
        if value.get("name") == "page" and "description_html" in value["arguments"]
    )
    assert payload["arguments"]["description_html"] == (
        "<div><h2>First</h2><p>Updated measurement section.</p><h2>Second</h2><p>Keep</p></div>"
    )


def test_baseline_only_without_page_performs_only_schema_read():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7", baseline_only=True))
    assert len(rows) == 4
    assert fake.calls == [("tools/list", {})]


def test_facade_rows_carry_a_lean_side_and_baselines_have_none():
    rows = run(measure.measure(Fake().call, PROJECT, "PTC-7", page=PAGE))
    indexed = {r["scenario"]: r for r in rows}
    listing = run(measure.facade_listing())
    assert indexed["hosted tool schemas"]["lean_bytes"] == measure.result_bytes(listing)
    assert {t["name"] for t in listing["tools"]} >= {"task", "page", "comment", "relation", "raw"}
    for name in ("task create request", "Page section update request", "Page read"):
        assert indexed[name]["lean_bytes"] > 0
        assert indexed[name]["saved_percent"] is not None
    for name in ("plane-tasks skill", "facade instructions"):
        assert indexed[name]["wide_bytes"] > 0
        assert indexed[name]["lean_bytes"] is None
        assert indexed[name]["saved_percent"] is None
    assert indexed["facade instructions"]["wide_bytes"] == len(INSTRUCTIONS.encode())


def test_task_create_lean_side_is_the_facade_call_payload():
    rows = run(measure.measure(Fake().call, PROJECT, "PTC-7"))
    lean = next(r for r in rows if r["scenario"] == "task create request")["lean_bytes"]
    payload = measure.facade_call(
        "task",
        "create",
        name="Measurement example",
        priority="medium",
        markdown=(
            "## Context\n\nMeasure a task creation.\n\n## Scope\n\n- Example scope.\n\n"
            "## Acceptance\n\n- Example acceptance."
        ),
    )
    assert lean == measure.result_bytes(payload)


def test_session_totals_report_both_schema_loading_modes_without_writes():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7", page=PAGE))
    indexed = {r["scenario"]: r for r in rows}
    start = indexed["session total, schemas loaded at start"]
    demand = indexed["session total, schemas loaded on demand"]
    for total in (start, demand):
        assert total["wide_bytes"] > 0 and total["lean_bytes"] > 0
        assert (
            total["saved_percent"]
            == measure.row("x", total["wide_bytes"], total["lean_bytes"])["saved_percent"]
        )
    assert demand["lean_bytes"] < start["lean_bytes"]
    assert demand["wide_bytes"] <= start["wide_bytes"]
    assert all(
        args.get("action") in measure.READ_ACTIONS or name == "tools/list"
        for name, args in fake.calls
    )
    assert not UUID.search(json.dumps(rows))


def test_baseline_only_prints_no_session_totals_and_makes_no_task_calls():
    fake = Fake()
    rows = run(measure.measure(fake.call, PROJECT, "PTC-7", page=PAGE, baseline_only=True))
    assert not any(r["scenario"].startswith("session total") for r in rows)
    assert not any(name == "workitem" for name, _ in fake.calls)


def test_session_reads_the_acceptance_section_with_a_sparse_task_read():
    fake = Fake()
    run(measure.measure(fake.call, PROJECT, "PTC-7", page=PAGE))
    sections = [a for name, a in fake.calls if a.get("fields", "").startswith("description_html")]
    assert sections


def test_meter_refuses_every_facade_verb_write():
    fake = Fake()
    meter = measure.Meter(fake.call)
    for action in ("patch", "start", "finish", "add"):
        with pytest.raises(ToolError, match="Measurement is read-only"):
            run(meter("page", {"action": action}))
    assert fake.calls == []


def test_largest_section_picks_the_biggest_uniquely_titled_section():
    html = "<h2>A</h2><p>x</p><h2>B</h2><p>longer body here</p><h2>A</h2><p>dup</p>"
    assert measure.largest_section(html) == ("B", "longer body here")
    with pytest.raises(ToolError, match="needs a heading"):
        measure.largest_section("<p>none</p>")
