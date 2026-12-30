"""Hosted answers whose cause the facade used to hide."""

import asyncio

import pytest
from mcp.types import CallToolResult, TextContent

from plane_toolchain.connection import NameRefused, ToolError, decode, legacy_result
from plane_toolchain.lean_reads import ReadSession

# The hosted texts as recorded on 2026-12-30.
UNKNOWN = (
    "Unknown field(s) for work_items_list: state_name. Allowed: all, assignee_ids, id, "
    "identifier, label_ids, name, project_id, sequence_id, state_id."
)
NOT_TAKEN = (
    "Error: action 'list' does not take: fields. It takes: archived, cursor, per_page, project_id."
)


def answer(text, *, is_error=False, structured=None):
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        is_error=is_error,
        structured_content=structured,
    )


@pytest.mark.parametrize("prefix", ["", "Error calling tool 'workitem': "])
def test_an_unknown_field_is_named_with_the_fields_the_facade_takes(prefix):
    with pytest.raises(NameRefused) as error:
        decode(answer(prefix + UNKNOWN, is_error=True), read=True)
    assert str(error.value) == (
        "Unknown fields: state_name. Allowed fields: all, assignees, id, identifier, labels, "
        "name, project, sequence_id, state. Nothing was changed"
    )


def test_an_argument_the_hosted_action_does_not_take_is_named():
    with pytest.raises(NameRefused) as error:
        decode(answer(NOT_TAKEN), read=True)
    assert str(error.value) == (
        "Plane does not take fields for list; it takes archived, cursor, per_page, project_id. "
        "Nothing was changed"
    )


@pytest.mark.parametrize(
    "text",
    [
        "Unknown field(s) for x: secret token <b>. Allowed: id.",
        "Unknown field(s) for x: " + "a" * 200 + ". Allowed: id.",
        "Something else went wrong",
    ],
)
def test_other_hosted_text_is_never_repeated(text):
    with pytest.raises(ToolError) as error:
        decode(answer(text, is_error=True), read=True)
    assert str(error.value) == "Plane MCP tool failed on a read; it can be repeated"


def test_the_pql_reference_is_text():
    reference = "# PQL\nA filter for work item lists."
    result = answer(reference, structured={"result": reference})
    data = legacy_result("get_pql_reference", decode(result, read=True, text=True))
    assert data == reference


def test_text_is_still_unexpected_from_other_tools():
    with pytest.raises(ToolError, match="Unexpected MCP result"):
        decode(answer("done", structured={"result": "done"}))


@pytest.mark.parametrize(
    "hosted", ["# PQL", {"detail": "full", "reference": "# PQL"}], ids=["text", "object"]
)
def test_task_pql_returns_the_documented_shape(hosted):
    async def call(tool, arguments):
        return hosted

    result = asyncio.run(ReadSession(call).pql_reference(detail="full"))
    assert result == {"detail": "full", "reference": "# PQL"}
