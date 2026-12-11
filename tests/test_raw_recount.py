"""Tests for the offline raw-usage recount, using only synthetic transcripts."""

import io
import json

from plane_toolchain import raw_recount

MARKER = "MARKER-PROMPT-TEXT"
IDENTITY = "11111111-1111-4111-8111-111111111111"
NAME = "Quarterly Roadmap Alpha"


def write(path, records):
    path.write_text("\n".join(json.dumps(r) if not isinstance(r, str) else r for r in records))
    return path


def claude_call(call_id, name, arguments):
    return {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "content": [
                {"type": "text", "text": MARKER},
                {"type": "tool_use", "id": call_id, "name": name, "input": arguments},
            ],
        },
    }


def codex_function(call_id, name, arguments):
    return {
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": name,
            "call_id": call_id,
            "arguments": json.dumps(arguments),
        },
    }


def codex_event(call_id, tool, arguments):
    return {
        "type": "event_msg",
        "payload": {
            "type": "mcp_tool_call_end",
            "call_id": call_id,
            "invocation": {"server": "plane", "tool": tool, "arguments": arguments},
        },
    }


ARGS = {"tool": "state", "action": "list", "arguments": {"project_id": IDENTITY, "q": NAME}}


def run(paths):
    out = io.StringIO()
    assert raw_recount.main([str(p) for p in paths], out) == 0
    return out.getvalue()


def test_claude_transcript_counts_raw_pairs_and_ignores_other_tools(tmp_path):
    path = write(
        tmp_path / "a.jsonl",
        [
            claude_call("t1", "mcp__plane__raw", ARGS),
            claude_call("t1", "mcp__plane__raw", ARGS),  # the same call repeated by streaming
            claude_call("t2", "mcp__plane__raw", {**ARGS, "action": "retrieve"}),
            claude_call("t3", "mcp__plane__task", {"action": "show", "arguments": {"ref": NAME}}),
            {"type": "user", "message": {"content": MARKER}},
            "not json at all " + MARKER,
        ],
    )
    result = raw_recount.recount([path])
    assert result["pairs"] == {("state", "list"): 1, ("state", "retrieve"): 1}
    assert result["files"] == 1 and result["unreadable_lines"] == 1


def test_codex_counts_one_of_the_two_records_for_each_call(tmp_path):
    path = write(
        tmp_path / "rollout.jsonl",
        [
            codex_function("c1", "mcp__plane__raw", ARGS),
            codex_event("c1", "raw", ARGS),
            codex_function("c2", "mcp__plane__raw", {**ARGS, "action": "create"}),
            codex_event("c2", "raw", {**ARGS, "action": "create"}),
        ],
    )
    assert raw_recount.recount([path])["pairs"] == {("state", "list"): 1, ("state", "create"): 1}


def test_codex_events_alone_are_counted(tmp_path):
    path = write(tmp_path / "e.jsonl", [codex_event("c1", "raw", ARGS)])
    assert raw_recount.recount([path])["pairs"] == {("state", "list"): 1}


def test_output_has_counts_only_and_no_content_arguments_identifiers_names_or_paths(tmp_path):
    folder = tmp_path / NAME.replace(" ", "-")
    folder.mkdir()
    write(
        folder / f"{IDENTITY}.jsonl",
        [
            claude_call("t1", "mcp__plane__raw", ARGS),
            claude_call(
                "t2",
                "mcp__plane__raw",
                {"tool": f"Free Text {MARKER}", "action": IDENTITY, "arguments": {"name": NAME}},
            ),
            claude_call("t3", "mcp__plane__raw", {"arguments": {}}),
            claude_call("t4", "mcp__plane__raw", "not an object"),
        ],
    )
    text = run([folder])
    for forbidden in (MARKER, IDENTITY, NAME, NAME.replace(" ", "-"), "project_id", "Free Text"):
        assert forbidden not in text
    assert "| state | list | 1 |" in text
    assert "| (other) | (other) | 1 |" in text
    assert "| (none) | (none) | 2 |" in text
    assert "Hosted raw calls: 4" in text and "Transcripts read: 1" in text


def test_folders_are_searched_and_missing_paths_are_ignored(tmp_path):
    (tmp_path / "deep").mkdir()
    write(tmp_path / "deep" / "x.jsonl", [claude_call("t1", "raw", ARGS)])
    write(tmp_path / "skip.txt", [claude_call("t9", "raw", ARGS)])
    result = raw_recount.recount([tmp_path, tmp_path / "missing"])
    assert result["files"] == 1 and sum(result["pairs"].values()) == 1
