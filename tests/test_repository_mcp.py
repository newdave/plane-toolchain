"""This repository registers and pre-approves its own MCP servers."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODEGRAPH = {"command": "codegraph", "args": ["serve", "--mcp"]}


def test_codegraph_is_registered_for_claude_and_codex():
    claude = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["codegraph"]
    codex = tomllib.loads((ROOT / ".codex/config.toml").read_text())["mcp_servers"]["codegraph"]
    assert claude == {"type": "stdio", **CODEGRAPH}
    assert codex == CODEGRAPH


def test_claude_settings_approve_every_registered_server():
    servers = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]
    settings = json.loads((ROOT / ".claude/settings.json").read_text())
    assert sorted(settings["enabledMcpjsonServers"]) == sorted(servers)
