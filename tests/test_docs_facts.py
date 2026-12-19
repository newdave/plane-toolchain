"""Versions and counts written in the documentation must match the files they come from."""

import re
import tomllib
from pathlib import Path

from plane_toolchain.verbs import CONTRACT

ROOT = Path(__file__).parents[1]
STACK = (ROOT / "docs/technology-stack.md").read_text()


def rows(heading):
    """The first two cells of each table row under a level-2 heading, without backticks."""
    body = STACK.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    cells = [line.strip("|").split("|") for line in body.splitlines() if line.startswith("|")]
    return {c[0].replace("`", "").strip(): c[1].replace("`", "").strip() for c in cells[2:]}


def requirements(entries):
    return dict(re.match(r"([\w-]+)(.*)", entry).groups() for entry in entries)


def test_dependency_tables_match_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert rows("Runtime dependencies") == requirements(project["project"]["dependencies"])
    assert rows("Development dependencies") == requirements(project["dependency-groups"]["dev"])


def test_tool_table_matches_mise():
    tools = tomllib.loads((ROOT / "mise.toml").read_text())["tools"]
    documented = {
        re.sub(r".*\((.*)\)", r"\1", k): v for k, v in rows("mise and the pinned tools").items()
    }
    assert documented == tools


def test_contract_counts_match_the_code():
    text = (ROOT / "docs/tool-coverage.md").read_text()
    actions = sum(len(entry) for entry in CONTRACT.values())
    assert f"names {len(CONTRACT)} hosted tools and {actions} actions" in text
    assert f'{{"actions": {actions}, "status": "ok", "tools": {len(CONTRACT)}}}' in text
