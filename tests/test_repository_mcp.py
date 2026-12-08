"""This repository registers and pre-approves its own MCP servers."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODEGRAPH = {"command": "codegraph", "args": ["serve", "--mcp"]}
PLANE_STDIO = {
    "command": "mise",
    "args": [
        "exec",
        "--",
        "bash",
        "-c",
        'exec bash "$PLANE_TOOLCHAIN/templates/project/plane.sh" mcp',
    ],
}


def test_codegraph_is_registered_for_claude_and_codex():
    claude = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["codegraph"]
    codex = tomllib.loads((ROOT / ".codex/config.toml").read_text())["mcp_servers"]["codegraph"]
    assert claude == {"type": "stdio", **CODEGRAPH}
    assert codex == CODEGRAPH


def test_plane_is_registered_for_claude_codex_and_antigravity():
    claude = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["plane"]
    codex = tomllib.loads((ROOT / ".codex/config.toml").read_text())["mcp_servers"]["plane"]
    plugin = json.loads((ROOT / ".agents/plugins/plane/plugin.json").read_text())
    antigravity = json.loads((ROOT / ".agents/plugins/plane/mcp_config.json").read_text())[
        "mcpServers"
    ]["plane"]
    assert claude == {"type": "stdio", **PLANE_STDIO}
    assert codex["command"] == PLANE_STDIO["command"]
    assert codex["args"] == PLANE_STDIO["args"]
    assert plugin == {"name": "plane"}
    assert antigravity == PLANE_STDIO


def test_claude_settings_approve_every_registered_server():
    servers = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]
    settings = json.loads((ROOT / ".claude/settings.json").read_text())
    assert sorted(settings["enabledMcpjsonServers"]) == sorted(servers)
