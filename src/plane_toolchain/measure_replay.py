"""Replay recorded hosted responses so tokenade can be measured without new hosted calls.

``cat FILE`` prints one recorded response (the command ``tokenade wrap`` is given). ``serve FILE``
is a stdio MCP server whose ``replay`` tool returns the recorded responses by index (the server
``tokenade mcp-wrap`` is given). FILE is a JSON list of response texts for ``serve``.
"""

import json
import sys
from pathlib import Path

from mcp.server import MCPServer


def serve(path: str) -> None:
    texts = json.loads(Path(path).read_text(encoding="utf-8"))
    server = MCPServer("replay")

    @server.tool(structured_output=False)
    def replay(index: int) -> str:
        """Return the recorded response at this index."""
        return texts[index]

    server.run()


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in {"cat", "serve"}:
        print("usage: measure_replay cat|serve FILE", file=sys.stderr)
        return 2
    if argv[0] == "cat":
        with open(argv[1], encoding="utf-8") as handle:
            sys.stdout.write(handle.read())
    else:
        serve(argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
