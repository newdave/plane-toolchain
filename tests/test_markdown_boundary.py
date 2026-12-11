"""Agents read and write Markdown only; the facade converts to and from Plane's HTML."""

import asyncio
import json

import pytest

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.lean_reads import ReadSession
from plane_toolchain.markdown import request_html, result_markdown
from plane_toolchain.verbs import VerbSession

PROJECT = "00000000-0000-0000-0000-000000000001"
HTML = "<h2>Scope</h2><ul><li>One</li></ul><p>Plain <strong>bold</strong></p>"
MARKDOWN = "## Scope\n\n* One\n\nPlain **bold**"
LISTING = {
    "tools": [
        {
            "name": "intake_workitem",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"enum": ["create"]},
                    "project_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description_html": {"type": "string"},
                },
            },
        }
    ]
}


def session(result):
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        return LISTING if name == "tools/list" else result

    return VerbSession(call), calls


def intake(verbs, text, **options):
    arguments = {"project_id": PROJECT, "name": "N", "description_html": text}
    return asyncio.run(verbs.raw("intake_workitem", "create", arguments, **options))


def test_raw_sends_markdown_as_compact_html():
    verbs, calls = session({"id": "i"})
    intake(verbs, MARKDOWN)
    assert calls[-1][1]["description_html"] == (
        "<h2>Scope</h2><ul><li>One</li></ul><p>Plain <strong>bold</strong></p>"
    )


@pytest.mark.parametrize("text", ["<p>Hello</p>", "Text <br> more", "<H2>Scope</H2>"])
def test_raw_refuses_html_before_any_hosted_call(text):
    verbs, calls = session({"id": "i"})
    with pytest.raises(UsageError, match="must be Markdown, not HTML"):
        intake(verbs, text)
    assert [name for name, _ in calls] == ["tools/list"]


def test_html_inside_code_is_markdown():
    assert (
        "&lt;p&gt;"
        in request_html({"body_html": "Use `<p>` or\n```\n<div>x</div>\n```"})["body_html"]
    )


def test_raw_refuses_unsupported_markdown():
    verbs, _ = session({})
    with pytest.raises(UsageError, match="Unsupported Markdown construct"):
        intake(verbs, "> quote")


def test_nested_html_arguments_are_converted():
    sent = request_html({"items": [{"comment_html": "Hi **there**"}], "name": "**kept**"})
    assert sent == {
        "items": [{"comment_html": "<p>Hi <strong>there</strong></p>"}],
        "name": "**kept**",
    }


def test_result_markdown_replaces_html_and_drops_copies():
    row = {
        "id": "a",
        "description_html": HTML,
        "description_stripped": "Scope One",
        "description_binary": "AAAA",
        "description_json": {"type": "doc"},
        "description": {"type": "doc"},
        "sequence_id": 3,
        "other_json": {"kept": True},
    }
    nested = {"results": [row, {"comment_html": "<p>Hi</p>", "comment_stripped": "Hi"}]}
    result = result_markdown(nested)
    assert result["results"][0] == {
        "id": "a",
        "description": MARKDOWN,
        "sequence_id": 3,
        "other_json": {"kept": True},
    }
    assert result["results"][1] == {"comment": "Hi"}
    full = result_markdown(row, drop_copies=False)
    assert full["description"] == MARKDOWN and "description_html" not in full
    assert full["description_stripped"] == "Scope One" and full["description_json"] == {
        "type": "doc"
    }


def test_raw_results_carry_no_html_with_or_without_full():
    page = {
        "id": "p",
        "name": "Plan",
        "description_html": HTML,
        "description_binary": "AAAA",
        "history": [{"comment_html": "<p>Old</p>"}],
    }
    for full in (False, True):
        verbs, _ = session(page)
        result = intake(verbs, "Body", full=full)
        text = json.dumps(result)
        assert "_html" not in text and "<" not in text
        assert result["description"] == MARKDOWN and result["history"] == [{"comment": "Old"}]


def test_facade_read_verbs_return_no_html():
    task = {"id": "t", "name": "T", "description_html": HTML}
    comment = {"results": [{"id": "c", "comment_html": "<p>Hi</p>"}], "next_page_results": False}

    async def call(name, arguments):
        if name == "workitem_comment":
            return comment
        return {"results": [task]} if arguments["action"] == "list" else task

    reads = ReadSession(call)

    async def go():
        shown = await reads.task_show(PROJECT, "PTC-1", fields="id,name,description")
        listed = await reads.task_list(PROJECT, fields="id,description_html")
        comments = await reads.comment_list(PROJECT, "w")
        return shown, listed, comments

    for result in asyncio.run(go()):
        assert "<" not in json.dumps(result) and "_html" not in json.dumps(result)


def test_description_is_the_field_name_and_description_html_an_alias():
    sent = []

    async def call(name, arguments):
        sent.append(arguments["fields"])
        return {"id": "t", "description_html": "<p>Hi</p>", "project": PROJECT}

    async def go(fields):
        return await ReadSession(call).task_show(PROJECT, "PTC-1", fields=fields)

    for fields in ("id,description", "id,description_html", "id,description,description_html"):
        assert asyncio.run(go(fields)) == {"id": "t", "description": "Hi"}
        assert sent[-1] == "id,description_html,project"
