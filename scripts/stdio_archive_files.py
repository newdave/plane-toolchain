#!/usr/bin/env python3
"""Reduce one of this repository's configuration files to what the stdio release archive needs.

Reads the file on stdin and writes the reduced copy to stdout. The repository's own files also
serve contributors: they register a code navigation server, install linters and define tasks that
run scripts the archive does not hold. Deriving the packaged copies keeps the tool versions and
the server command in one place. Standard library only; run by scripts/build-release-archives.sh.
"""

import json
import re
import sys
import tomllib

# The facade runs under Python and starts through uv.
TOOLS = ("python", "uv")
HEADER = re.compile(r"^\[([^\[\]]+)\]\s*$")


def sections(text):
    """Split TOML text into (table name, text), keeping comments with the table they precede."""
    found, name, lines = [], "", []
    for line in text.splitlines():
        if match := HEADER.match(line):
            above = len(lines)
            while above and lines[above - 1].startswith("#"):
                above -= 1
            found.append((name, "\n".join(lines[:above])))
            name, lines = match[1], lines[above:]
        lines.append(line)
    found.append((name, "\n".join(lines)))
    return [(name, body.strip("\n")) for name, body in found if body.strip()]


def ships(name, body):
    """Whether a mise task runs from the archive: set-up, or a command of the package itself."""
    task = name.removeprefix("tasks.").strip('"')
    return task == "setup" or ("plane:" in task and not re.search(r"\b(scripts|examples)/", body))


def mise(text):
    kept = []
    for name, body in sections(text):
        if name == "tools":
            lines = body.splitlines()
            body = "\n".join(
                line for line in lines if line == "[tools]" or line.split(" =")[0] in TOOLS
            )
        elif name == "env":
            body += '\n# Leave out the development tools, such as the linters and the test runner.\nUV_NO_DEV = "1"'
        elif name.startswith("tasks.") and not ships(name, body):
            continue
        kept.append(body)
    result = "\n\n".join(kept) + "\n"
    if set(tomllib.loads(result)["tools"]) != set(TOOLS):
        raise ValueError(f"mise.toml must pin {' and '.join(TOOLS)}, one per line")
    return result


def claude(text):
    servers = json.loads(text)["mcpServers"]
    return json.dumps({"mcpServers": {"plane": servers["plane"]}}, indent=2) + "\n"


def codex(text):
    kept = [
        body
        for name, body in sections(text)
        if not name.startswith("mcp_servers.") or re.match(r"mcp_servers\.plane(\.|$)", name)
    ]
    result = "\n\n".join(kept) + "\n"
    if set(tomllib.loads(result)["mcp_servers"]) != {"plane"}:
        raise ValueError(".codex/config.toml must register plane in a table of its own")
    return result


if __name__ == "__main__":
    reduce = {"mise.toml": mise, ".mcp.json": claude, ".codex/config.toml": codex}[sys.argv[1]]
    sys.stdout.write(reduce(sys.stdin.read()))
