"""The references name every command, flag and action, and links between documents resolve."""

import argparse
import re
from pathlib import Path

import pytest

from plane_toolchain.cli import parser
from plane_toolchain.facade_help import HELP, actions

ROOT = Path(__file__).parents[1]
CLI = (ROOT / "docs/cli.md").read_text()
MEASURE = (ROOT / "docs/measure.md").read_text()
FACADE = (ROOT / "docs/facade.md").read_text()
DOCUMENTS = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").rglob("*.md"))]


def commands(node, path=()):
    """Each command path with the flags it accepts."""
    nested = [a for a in node._actions if isinstance(a, argparse._SubParsersAction)]
    if not nested:
        yield " ".join(path), {f for a in node._actions for f in a.option_strings}
    for group in nested:
        for name, child in group.choices.items():
            yield from commands(child, (*path, name))


def named(text, name):
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


def test_cli_reference_names_every_command_and_flag():
    found = dict(commands(parser()))
    assert len(found) > 40
    measure = found.pop("measure")  # docs/measure.md is its reference
    flags = set().union(*found.values()) - {"-h", "--help"}
    assert [name for name in sorted({*found, *flags}) if not named(CLI, name)] == []
    assert [name for name in sorted(measure - {"-h", "--help"}) if not named(MEASURE, name)] == []


def facade_section(tool):
    """The reference's text about one tool: every line that names it."""
    return "\n".join(line for line in FACADE.splitlines() if f"`{tool}" in line)


@pytest.mark.parametrize("tool", sorted({tool for tool, _ in HELP}))
def test_facade_reference_names_every_action(tool):
    text = facade_section(tool)
    assert [name for name in actions(tool) if not named(text, name)] == []


def prose(text):
    """The text without fenced code, whose headings are not anchors."""
    return re.sub(r"^ *```.*?^ *```[^\n]*$", "", text, flags=re.MULTILINE | re.DOTALL)


def anchors(path):
    seen, found = {}, set()
    for heading in re.findall(r"^#+ +(.+?) *$", prose(path.read_text()), re.MULTILINE):
        heading = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", heading)
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(f"{slug}-{count}" if count else slug)
    return found


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_links_between_documents_resolve(document):
    broken = []
    for target in re.findall(r"\]\(([^)\s]+)\)", prose(document.read_text())):
        if re.match(r"[a-z]+:", target):
            continue
        name, _, anchor = target.partition("#")
        path = (document.parent / name).resolve() if name else document
        if not path.exists() or (anchor and path.suffix == ".md" and anchor not in anchors(path)):
            broken.append(target)
    assert broken == []
