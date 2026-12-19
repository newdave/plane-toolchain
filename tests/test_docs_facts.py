"""Versions and counts written in the documentation must match the files they come from."""

import re
import tomllib
from pathlib import Path

from plane_toolchain.facade_help import HELP, actions
from plane_toolchain.verbs import CONTRACT, COVERED

ROOT = Path(__file__).parents[1]
STACK = (ROOT / "docs/technology-stack.md").read_text()
REFERENCE = (ROOT / "docs/reference.md").read_text()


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


def test_every_uv_pin_matches_mise():
    uv = tomllib.loads((ROOT / "mise.toml").read_text())["tools"]["uv"]
    example = (ROOT / "examples/github/uv-requirements.txt").read_text()
    assert re.findall(r"^uv==(\S+)", example, re.MULTILINE) == [uv]
    assert f"pins `uv=={uv}`" in STACK
    for action in ("plane-evidence", "plane-pr-gate"):
        text = (ROOT / f".github/actions/{action}/action.yml").read_text()
        assert re.findall(r"^\s+version: ([\d.]+)$", text, re.MULTILINE) == [uv], action


def test_contract_counts_match_the_code():
    text = (ROOT / "docs/tool-coverage.md").read_text()
    actions = sum(len(entry) for entry in CONTRACT.values())
    assert f"names {len(CONTRACT)} hosted tools and {actions} actions" in text
    assert f'{{"actions": {actions}, "status": "ok", "tools": {len(CONTRACT)}}}' in text


def hosted_pairs(text):
    """Each (tool, action) named in text, where a tool is followed by its actions."""
    pairs, tool = set(), None
    for name in re.findall(r"`(\w+)`", text):
        if name in CONTRACT and not (tool and name in CONTRACT[tool]):
            tool = name
        elif tool:
            pairs.add((tool, name))
    return pairs


def test_hosted_action_lists_match_the_code():
    text = (ROOT / "docs/tool-coverage.md").read_text()
    covered = {(tool, action) for tool, entry in COVERED.items() for action in entry}
    rows = [line.strip("|").split("|") for line in text.splitlines() if line.startswith("| ")]
    documented = {pair for row in rows if len(row) == 2 for pair in hosted_pairs(row[1])}
    assert covered <= documented
    (listed,) = re.findall(r"no entry in `COVERED`, so `raw` accepts them: (.*?)\. ", text)
    hosted = {(tool, action) for tool, entry in CONTRACT.items() for action in entry}
    assert hosted_pairs(listed) == hosted - covered


def test_facade_action_table_matches_the_code():
    table = REFERENCE.split("\n## Facade tools\n", 1)[1]
    documented = {
        tool: re.findall(r"`(\w+)`", cell)
        for tool, cell in re.findall(r"^\| `(\w+)` \| (.*) \|$", table, re.MULTILINE)
    }
    del documented["raw"]  # raw has no fixed actions
    assert {tool: sorted(names) for tool, names in documented.items()} == {
        tool: sorted(actions(tool)) for tool in {tool for tool, _ in HELP}
    }


def test_mise_task_table_matches_mise():
    table = REFERENCE.split("\n### mise tasks\n", 1)[1].split("\n## ", 1)[0]
    names = [
        name
        for cell in re.findall(r"^\| (`.*?) \|", table, re.MULTILINE)
        for name in re.findall(r"`([^`]+)`", cell)
    ]
    assert sorted(names) == sorted(tomllib.loads((ROOT / "mise.toml").read_text())["tasks"])
