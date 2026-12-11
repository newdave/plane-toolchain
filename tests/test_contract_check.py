"""Per-action hosted contract checks against real hosted tool descriptions."""

import asyncio
import json
from pathlib import Path

import pytest

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.contract_text import action_arguments
from plane_toolchain.facade import warn_on_contract_drift
from plane_toolchain.verbs import CONTRACT, check_contract

DESCRIPTIONS = json.loads(
    (Path(__file__).parent / "fixtures" / "hosted_descriptions.json").read_text()
)


def listing(**changes):
    """A hosted listing whose descriptions are real and whose schemas accept every argument."""
    tools = []
    for name, actions in CONTRACT.items():
        properties = {"action": {"enum": sorted(actions)}}
        properties.update({arg: {} for args in actions.values() for arg in args})
        tools.append(
            {
                "name": name,
                "description": DESCRIPTIONS.get(name, "Tool without an action list."),
                "inputSchema": {"properties": properties},
            }
        )
    for tool in tools:
        if tool["name"] in changes:
            tool["description"] = changes[tool["name"]]
    return {"tools": tools}


def test_parser_reads_required_optional_and_wrapped_entries():
    documented = action_arguments(DESCRIPTIONS["workitem"])
    assert documented["search"] == {
        "query",
        "expand",
        "fields",
        "external_id",
        "external_source",
        "order_by",
    }
    assert "project_id" not in documented["search"]
    assert documented["list"] >= {"project_id", "pql", "fields"}
    assert "no" not in documented["count"]
    assert documented["read_description_image"] == {"project_id", "workitem_id", "asset_id"}
    wrapped = "Actions:\n  update (project_id,\n    page_id; optional name,\n    description_html) -- note; with semicolon;\n  delete (page_id).\n\nProse (not, an, action)."
    assert action_arguments(wrapped) == {
        "update": {"project_id", "page_id", "name", "description_html"},
        "delete": {"page_id"},
    }
    assert action_arguments("No block here (a, b).") == {}


def test_real_descriptions_satisfy_the_contract_without_fallback():
    result = check_contract(listing())
    assert result["status"] == "ok"
    fallback = result.get("fallback", [])
    assert not [entry for entry in fallback if entry.split(".")[0] in DESCRIPTIONS]


def test_argument_an_action_no_longer_documents_is_reported():
    # The tool still has `project_id` for other actions, so only the per-action list can catch this.
    trimmed = DESCRIPTIONS["workitem"].replace(
        "retrieve (project_id, workitem_id; optional expand, fields,",
        "retrieve (workitem_id; optional expand, fields,",
    )
    assert trimmed != DESCRIPTIONS["workitem"]
    with pytest.raises(UsageError, match=r"workitem\.retrieve\.project_id"):
        check_contract(listing(workitem=trimmed))


def test_action_without_a_documented_list_falls_back_and_is_reported():
    result = check_contract(listing(workitem="Work items with no action list."))
    assert "workitem.retrieve" in result["fallback"]
    assert not any(entry.startswith("page.") for entry in result["fallback"])


def test_startup_check_logs_drift_and_never_raises(capsys):
    class Core:
        def __init__(self, outcome, enabled="true"):
            self.outcome, self.enabled, self.calls = outcome, enabled, 0

        def environment(self):
            return {"PLANE_ENABLED": self.enabled}

        async def execute(self, group, action, arguments):
            self.calls += 1
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    asyncio.run(
        warn_on_contract_drift(
            Core(UsageError("Hosted contract missing workitem.retrieve.project_id"))
        )
    )
    assert "workitem.retrieve.project_id" in capsys.readouterr().err
    asyncio.run(warn_on_contract_drift(Core({"status": "ok", "fallback": ["page.list"]})))
    assert "page.list" in capsys.readouterr().err
    asyncio.run(warn_on_contract_drift(Core({"status": "ok"})))
    assert capsys.readouterr().err == ""
    disabled = Core(UsageError("x"), enabled="false")
    asyncio.run(warn_on_contract_drift(disabled))
    assert disabled.calls == 0
