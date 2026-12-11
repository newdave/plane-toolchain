"""The Markdown read path parses each body once and keeps its output unchanged."""

import pytest

from plane_toolchain import markdown
from plane_toolchain.markdown import to_markdown

BODY = (
    "<h2>Context</h2>\n<p>Why <em>now</em>.</p>\n<ul>\n<li><p>one</p></li>\n<li></li>\n"
    "<li><p></p></li>\n</ul>\n<p></p>\n<h3>Sub</h3>\n"
    '<p>Deep <mention-component data-id="m">Al</mention-component></p>\n'
    "<h2>Scope</h2>\n<ul>\n<li>a</li>\n<li><p><br></p></li>\n</ul>\n"
    "<h2>Acceptance</h2>\n<p>done</p>\n"
)
NOTICES = (
    "\n\n[3 empty list items hidden; `task repair` removes them]"
    "\n\n[HTML preserved for unsupported elements: em, mention-component]"
)
WHOLE = (
    "## Context\n\nWhy <em>now</em>.\n\n* one\n\n### Sub\n\nDeep "
    '<mention-component data-id="m">Al</mention-component>\n\n## Scope\n\n* a\n\n'
    "## Acceptance\n\ndone" + NOTICES
)
CONTEXT = (
    "## Context\n\nWhy <em>now</em>.\n\n* one\n\n### Sub\n\nDeep "
    '<mention-component data-id="m">Al</mention-component>' + NOTICES
)
SCOPE = "## Scope\n\n* a\n\n[3 empty list items hidden; `task repair` removes them]"


@pytest.mark.parametrize(
    ("section", "expected"), [(None, WHOLE), ("Context", CONTEXT), ("Scope", SCOPE)]
)
def test_output_is_unchanged(section, expected):
    assert to_markdown(BODY, section) == expected


@pytest.mark.parametrize("section", [None, "Context", "Scope"])
def test_conversion_parses_the_body_once(monkeypatch, section):
    calls = []
    original = markdown.BeautifulSoup

    def counting(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(markdown, "BeautifulSoup", counting)
    to_markdown(BODY, section)
    assert calls == [BODY]
