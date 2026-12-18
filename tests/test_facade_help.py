import asyncio
import re

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from plane_toolchain import measure
from plane_toolchain.facade import INSTRUCTIONS, create_server
from plane_toolchain.facade_help import HELP, RAW
from plane_toolchain.cli_commands import UsageError
from plane_toolchain.verbs import ARGUMENTS, validate_arguments

# The listing every client may load at the start of a session. It was 7,048 bytes before the
# argument detail moved behind each tool's help action.
LISTING_BUDGET = 4000


def run(coroutine):
    return asyncio.run(coroutine)


def call(tool, arguments):
    result = run(create_server(None).call_tool(tool, arguments))
    return result.is_error, result.content[0].text


def test_help_covers_every_verb_and_names_every_argument():
    assert set(HELP) == set(ARGUMENTS)
    for verb, allowed in ARGUMENTS.items():
        for name in allowed:
            assert re.search(rf"\b{name}\b", HELP[verb]), (verb, name)


def test_listing_names_every_action_and_stays_within_budget():
    listing = run(measure.facade_listing())
    assert measure.result_bytes(listing) <= LISTING_BUDGET
    descriptions = {tool["name"]: tool["description"] for tool in listing["tools"]}
    for tool, action in [*ARGUMENTS, *((tool, "help") for tool, _ in ARGUMENTS)]:
        assert re.search(rf"\b{action}\b", descriptions[tool]), (tool, action)
    assert "help" in descriptions["raw"]


def test_always_loaded_instructions_keep_the_safety_rules():
    assert len(INSTRUCTIONS.encode()) < 1500
    for needed in ("action help", "destructive true", "PLANE_AGENT_CONFIG_WRITES"):
        assert needed in INSTRUCTIONS, needed


def test_help_is_local_and_answers_one_action_or_the_whole_tool():
    # The server has no core, so any hosted call would fail: help never makes one.
    error, text = call("relation", {"action": "help", "arguments": {"action": "plan"}})
    assert not error
    assert HELP[("relation", "plan")] in text
    assert HELP[("relation", "add")] not in text
    error, text = call("page", {"action": "help", "arguments": {}})
    assert not error
    assert all(HELP[verb] in text for verb in HELP if verb[0] == "page")


def test_help_for_an_unknown_action_lists_the_actions():
    with pytest.raises(ToolError, match="actions are list, show, add, update, delete"):
        call("comment", {"action": "help", "arguments": {"action": "edit"}})


def test_raw_help_returns_the_raw_rules_without_a_hosted_call():
    error, text = call("raw", {"action": "help"})
    assert not error
    assert text == RAW


def test_help_needs_no_arguments_and_refuses_a_non_string_action():
    error, text = call("comment", {"action": "help"})
    assert not error
    assert HELP[("comment", "add")] in text
    with pytest.raises(ToolError, match="action as a string"):
        call("comment", {"action": "help", "arguments": {"action": ["add"]}})


def unknown(tool, action):
    with pytest.raises(UsageError) as raised:
        validate_arguments(tool, action, {})
    return str(raised.value)


@pytest.mark.parametrize(
    ("tool", "guess", "verb"),
    [("task", "get", "show"), ("task", "retrieve", "show"), ("module", "get", "show")],
)
def test_a_guessed_action_names_the_verb_and_lists_the_actions(tool, guess, verb):
    text = unknown(tool, guess)
    assert f"Use {verb}." in text and "Actions are:" in text and f" {verb}," in text


def test_an_unknown_action_with_no_close_verb_still_lists_the_actions():
    text = unknown("task", "frobnicate")
    assert "Use " not in text and "Actions are:" in text


def test_an_unknown_action_name_is_cut_short_in_the_error():
    assert "x" * 41 not in unknown("task", "x" * 500)
