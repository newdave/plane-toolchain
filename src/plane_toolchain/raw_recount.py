"""Offline recount of hosted ``raw`` usage in Claude and Codex session transcripts.

The tool reads JSONL transcripts and counts calls to the facade's ``raw`` tool as (tool, action)
pairs, nothing else. It never prints or stores message text, tool arguments, identifiers, names
or file paths. A tool or action that is not a short lower-case word is counted under
``(other)`` instead of being printed, so no free text can reach the output.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

WORD = re.compile(r"[a-z][a-z0-9_]{0,39}")
OTHER = "(other)"
MISSING = "(none)"


def word(value: Any) -> str:
    """A tool or action name if it is a short lower-case word, otherwise a fixed placeholder."""
    if value is None or value == "":
        return MISSING
    return value if isinstance(value, str) and WORD.fullmatch(value) else OTHER


def is_raw(name: Any) -> bool:
    """True for the facade's raw tool under any server name, such as mcp__plane__raw."""
    return isinstance(name, str) and (name == "raw" or name.endswith("__raw"))


def pair(arguments: Any) -> tuple[str, str] | None:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return (MISSING, MISSING)
    if not isinstance(arguments, dict):
        return (MISSING, MISSING)
    return (word(arguments.get("tool")), word(arguments.get("action")))


def claude_pairs(record: dict) -> Iterator[tuple[str, tuple[str, str]]]:
    """(call id, pair) for each raw tool_use block of a Claude Code transcript line."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else []:
        if (
            isinstance(block, dict)
            and block.get("type") == "tool_use"
            and is_raw(block.get("name"))
        ):
            found = pair(block.get("input"))
            if found:
                yield str(block.get("id") or ""), found


def codex_pairs(record: dict) -> Iterator[tuple[str, str, tuple[str, str]]]:
    """(style, call id, pair) for the raw calls of a Codex rollout line.

    Codex writes the same call twice, as a response item and as an MCP call event, so the style
    lets the caller count one of them only."""
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return
    if payload.get("type") == "function_call" and is_raw(payload.get("name")):
        found = pair(payload.get("arguments"))
        if found:
            yield "function", str(payload.get("call_id") or ""), found
    invocation = payload.get("invocation")
    if (
        payload.get("type") == "mcp_tool_call_end"
        and isinstance(invocation, dict)
        and is_raw(invocation.get("tool"))
    ):
        found = pair(invocation.get("arguments"))
        if found:
            yield "event", str(payload.get("call_id") or ""), found


def count_file(path: Path) -> tuple[Counter, int]:
    """Count one transcript; returns the pair counts and the number of unreadable lines."""
    claude: dict[str, tuple[str, str]] = {}
    claude_anonymous: list[tuple[str, str]] = []
    codex: dict[str, dict[str, tuple[str, str]]] = {"function": {}, "event": {}}
    codex_anonymous: dict[str, list[tuple[str, str]]] = {"function": [], "event": []}
    unreadable = 0
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                unreadable += 1
                continue
            if not isinstance(record, dict):
                unreadable += 1
                continue
            for call_id, found in claude_pairs(record):
                if call_id:
                    claude[call_id] = found
                else:
                    claude_anonymous.append(found)
            for style, call_id, found in codex_pairs(record):
                if call_id:
                    codex[style][call_id] = found
                else:
                    codex_anonymous[style].append(found)
    counts: Counter = Counter([*claude.values(), *claude_anonymous])
    style = "function" if codex["function"] or codex_anonymous["function"] else "event"
    counts.update([*codex[style].values(), *codex_anonymous[style]])
    return counts, unreadable


def transcripts(paths: Iterable[Path]) -> Iterator[Path]:
    for path in paths:
        if path.is_dir():
            yield from sorted(path.rglob("*.jsonl"))
        elif path.is_file():
            yield path


def recount(paths: Iterable[Path]) -> dict:
    """Totals over every transcript; only counts, never any transcript content."""
    pairs: Counter = Counter()
    files = unreadable = 0
    for path in transcripts(paths):
        try:
            counts, bad = count_file(path)
        except OSError:
            continue
        files += 1
        unreadable += bad
        pairs.update(counts)
    return {"files": files, "unreadable_lines": unreadable, "pairs": pairs}


def render(result: dict) -> str:
    pairs: Counter = result["pairs"]
    lines = [
        f"Transcripts read: {result['files']}",
        f"Lines that were not JSON: {result['unreadable_lines']}",
        f"Hosted raw calls: {sum(pairs.values())}",
        "",
        "| tool | action | calls |",
        "|---|---|---|",
    ]
    for (tool, action), calls in sorted(pairs.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"| {tool} | {action} | {calls} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None, out=None) -> int:
    parser = argparse.ArgumentParser(
        prog="raw_recount",
        description="Count hosted raw calls by (tool, action) in Claude and Codex JSONL transcripts.",
    )
    parser.add_argument("paths", nargs="+", type=Path, help="JSONL files or folders to search")
    namespace = parser.parse_args(argv)
    (out or sys.stdout).write(render(recount(namespace.paths)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
