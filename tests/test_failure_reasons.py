"""Every failure says why, and Plane's text never carries a secret into the message."""

import asyncio

import httpx2
import pytest
from mcp.types import CallToolResult, TextContent

from plane_toolchain.cli import classify
from plane_toolchain.connection import NameRefused, ToolError, decode, transported
from plane_toolchain.errors import PartialUpdateError, PartialWriteError
from plane_toolchain.remote_text import LIMIT, clean
from plane_toolchain.write_outcome import Outcome, ReadbackError, settles
from plane_toolchain.write_outcome import failed as failed_outcome

ID = "11111111-2222-4333-8444-555555555555"
KEY = "not-a-pattern-key"


def failed(text):
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


@pytest.mark.parametrize(
    "text, said",
    [
        (
            "HTTP 409: Conflict: identity already exists",
            "HTTP 409: Conflict: identity already exists",
        ),
        (
            "Error calling tool 'workitem': HTTP 503: upstream timed out",
            "HTTP 503: upstream timed out",
        ),
        ("Failed to move the task: parent is a descendant", "parent is a descendant"),
    ],
)
def test_a_hosted_failure_carries_what_plane_said(text, said):
    with pytest.raises(ToolError) as error:
        decode(failed(text))
    assert 'Plane said: "' in str(error.value) and said in str(error.value)


def test_a_hosted_failure_without_text_adds_nothing():
    with pytest.raises(ToolError) as error:
        decode(CallToolResult(content=[], is_error=True))
    assert str(error.value) == "Plane MCP tool failed; remote outcome must be checked"


def test_an_unexpected_result_says_what_came_back():
    answer = CallToolResult(content=[TextContent(type="text", text="Error: no such action")])
    with pytest.raises(
        ToolError, match='Unexpected MCP result. Plane said: "Error: no such action"'
    ):
        decode(answer)


@pytest.mark.parametrize(
    "secret",
    [
        KEY,
        "plane_api_0123456789abcdef0123456789abcdef",
        "https://user:pw@example.test/path?key=abc",
        "ada@example.test",
        "Bearer abc.def.ghi",
        "api_key=hunter2",
        '"password": "hunter2"',
        "Zm9vYmFyMTIzNDU2Nzg5MGFiY2RlZmdoaWprbA==",
    ],
)
def test_secrets_are_removed(secret):
    shown = clean(f"refused {secret} by server", secrets=(KEY,))
    assert shown.startswith("refused") and shown.endswith("by server")
    for part in (KEY, "0123456789abcdef", "example.test", "abc.def", "hunter2", "Zm9vYmFy"):
        assert part not in shown


def test_plain_reasons_and_ids_are_kept():
    text = f"Work item {ID} has external_source github and retrieve_by_identifier failed"
    assert clean(text) == text


def test_markup_and_length_are_bounded():
    assert clean("<html><body>\n  Bad\tgateway </body></html>") == "Bad gateway"
    assert len(clean("no " * 500)) == LIMIT


@pytest.mark.parametrize(
    "error, cause",
    [
        (httpx2.ReadTimeout("timed out reading https://example.test/x"), "ReadTimeout"),
        (TimeoutError(), "TimeoutError"),
    ],
)
def test_a_lost_request_names_its_cause_without_the_url(error, cause):
    async def lost():
        raise error

    with pytest.raises(ToolError) as caught:
        asyncio.run(transported(lost(), "Plane MCP request failed", read=True))
    assert f"Cause: {cause}" in str(caught.value) and "example.test" not in str(caught.value)


def test_an_unconfirmed_write_always_has_a_message():
    assert str(ReadbackError()) == "write not confirmed by readback; check the remote state"
    named = ReadbackError(fields=["description_html"])
    assert "description_html" in str(named) and "check the remote state" in str(named)


def test_a_partial_create_and_update_carry_the_cause():
    cause = ToolError("Plane refused the request (HTTP 400)")
    created = PartialWriteError(ID, ["start"], cause=cause)
    updated = PartialUpdateError([], ["state"], "refused", cause=cause)
    for error in (created, updated):
        assert "cause: plane refused the request (http 400)" in str(error).lower()


def test_an_unexpected_error_is_named():
    code, message = classify(KeyError("state"))
    assert code == 4 and message.endswith("Cause: KeyError")


def test_a_refused_name_means_nothing_changed():
    assert failed_outcome(NameRefused("Unknown fields: x")) is Outcome.REFUSED
    assert not settles(NameRefused("Unknown fields: x"))
