"""Faults an outside review found in the read-back, refusal, retry and redaction code."""

import asyncio

import pytest
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, TextContent
from test_cli import OTHER, W1, Fake
from test_cli import run as cli_run
from test_write_commands import BODY

from plane_toolchain import github_evidence_cli as evidence_cli
from plane_toolchain.argument_names import apply_aliases
from plane_toolchain.connection import (
    AccessError,
    NameRefused,
    PageWriteError,
    ToolError,
    TransportError,
    decode,
)
from plane_toolchain.errors import UsageError
from plane_toolchain.lifecycle import LifecycleSession
from plane_toolchain.markdown import to_html
from plane_toolchain.remote_text import clean
from plane_toolchain.write_outcome import ReadbackError

NOT_TAKEN = "Error: action 'read' does not take: detail. It takes: nothing else."
WRONG = "99999999-2222-4333-8444-555555555555"


def answer(text, *, is_error=False, structured=None):
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        is_error=is_error,
        structured_content=structured,
    )


# Refusal detection


@pytest.mark.parametrize("structured", [None, {"result": NOT_TAKEN}])
def test_a_refusal_sent_as_a_plain_reply_is_still_a_refusal(structured):
    with pytest.raises(NameRefused):
        decode(answer(NOT_TAKEN, structured=structured), read=True, text=True)


def test_a_successful_object_is_not_read_as_a_refusal():
    stored = {"id": OTHER, "name": NOT_TAKEN}
    assert decode(answer(NOT_TAKEN, structured=stored)) == stored


def test_refused_names_are_redacted_one_by_one():
    text = "Unknown field(s) for x: hidden_key. Allowed: id, name."
    with pytest.raises(NameRefused) as error:
        decode(answer(text, is_error=True), secrets=("hidden_key",))
    assert "hidden_key" not in str(error.value)
    assert "Allowed fields: id, name." in str(error.value)


# HTTP 403


@pytest.mark.parametrize(
    "text", ["HTTP 503: proxy said HTTP 403 forbidden", "Task 'HTTP 403: Forbidden' failed"]
)
def test_403_wording_later_in_a_text_is_not_an_access_refusal(text):
    with pytest.raises(ToolError) as error:
        decode(answer(text, is_error=True), page_write=True)
    assert not isinstance(error.value, (AccessError, PageWriteError))


# Read-back identity


def test_create_refuses_a_readback_of_another_task(tmp_path):
    summary = {"id": OTHER, "name": "Task", "priority": "high"}
    other = dict(summary, id=WRONG, description_html=to_html(BODY))
    code, _, _ = cli_run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY],
        Fake([summary, other]),
        tmp_path,
    )
    assert code == 5


@pytest.mark.parametrize("stored_id, code", [(OTHER, 0), (WRONG, 5)])
def test_a_section_update_is_confirmed_only_by_the_same_task(tmp_path, stored_id, code):
    old = to_html(BODY)
    new = old.replace("<li>Works</li>", "<li>Better</li>")
    fake = Fake(
        [
            {"description_html": old},
            {"description_html": old},
            {},
            {"id": stored_id, "description_html": new},
        ]
    )
    result = cli_run(
        ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
    )
    assert result[0] == code, result[2]
    assert fake.calls[-1][1]["fields"] == "id,description_html"


# Lifecycle comment reuse


def posted_with(retrieved):
    row = {"id": "c1", "comment_html": "<p>Done</p>"}

    async def call(name, arguments):
        if arguments["action"] == "list":
            return {"results": [row], "next_page_results": False}
        return retrieved

    ids = {"project_id": OTHER, "workitem_id": W1}
    return asyncio.run(LifecycleSession(call).posted(ids, "source", "digest", "<p>Done</p>"))


STORED = {
    "id": "c1",
    "comment_html": "<p>Done</p>",
    "external_source": "source",
    "external_id": "digest",
}


def test_a_reused_comment_is_returned_when_the_read_confirms_it():
    assert posted_with(STORED) == STORED


@pytest.mark.parametrize(
    "retrieved",
    [None, dict(STORED, id="c2"), {k: v for k, v in STORED.items() if k != "comment_html"}],
)
def test_an_unproven_comment_read_stops_rather_than_posting_again(retrieved):
    with pytest.raises(ReadbackError):
        posted_with(retrieved)


def test_a_comment_whose_body_changed_is_not_reused():
    assert posted_with(dict(STORED, comment_html="<p>Other</p>")) is None


# The limit alias


def test_limit_with_complete_is_refused():
    with pytest.raises(UsageError, match="limit.*complete"):
        apply_aliases("task", "list", {"limit": 5, "complete": True})


@pytest.mark.parametrize("given", [{"limit": 5}, {"per_page": 5, "complete": True}])
def test_other_paging_arguments_are_kept(given):
    arguments = dict(given)
    apply_aliases("task", "list", arguments)
    assert arguments.get("per_page") == 5


# CI retries


def transport(cause):
    error = TransportError("Plane MCP request failed")
    error.__cause__ = cause
    return error


def sdk(text, http_status=None):
    error = MCPError(code=-32000, message=text)
    if http_status:
        error.http_status = http_status
    return error


def reads(error):
    """How many times a read is sent when every attempt fails with `error`."""
    sent = []

    async def call(name, arguments):
        sent.append(name)
        raise error

    async def sleep(seconds):
        pass

    with pytest.raises((evidence_cli.Failure, TransportError)):
        asyncio.run(
            evidence_cli.retrying(call, sleep=sleep, attempts=1)("workitem", {"action": "list"})
        )
    return len(sent)


def test_sdk_error_text_never_decides_a_retry():
    error = transport(sdk("upstream said HTTP 503 retry-after: 29"))
    assert evidence_cli._status(error) is None and evidence_cli._retry_after(error) is None
    assert reads(error) == 1


def test_the_recorded_endpoint_status_decides_a_retry():
    assert reads(transport(sdk("Server returned an error response", 503))) == 2
    assert reads(transport(sdk("HTTP 503", 400))) == 1


@pytest.mark.parametrize("kind", [AccessError, PageWriteError])
def test_an_access_refusal_carries_its_status(kind):
    assert evidence_cli._status(kind("refused")) == 403


# Redaction


@pytest.mark.parametrize(
    "text",
    [
        'password="correct horse battery"',
        "password='correct horse battery'",
        '{"password": "correct horse battery"}',
        '{\\"token\\": \\"correct horse battery\\"}',
        'api_key="correct \\"horse battery"',
        'secret="correct horse battery',
        "Cookie: a=correct; session=horse; theme=battery",
        "Authorization: Token correct horse battery",
        "see //correct.example/horse?battery=1",
    ],
)
def test_quoted_values_headers_and_bare_hosts_are_removed(text):
    shown = clean(text)
    for part in ("correct", "horse", "battery"):
        assert part not in shown, shown


def test_an_international_phone_number_is_removed():
    assert clean("call +61 400 000 000 now") == "call [phone] now"


@pytest.mark.parametrize(
    "text",
    [
        "task 11111111-2222-4333-8444-555555555555 due 2026-12-30",
        "PTC-460 failed with HTTP 403 at 2026-12-30T10:00:00+10:00",
        "available in 60 seconds",
        "a // b is not a link",
    ],
)
def test_ordinary_text_is_kept(text):
    assert clean(text) == text
