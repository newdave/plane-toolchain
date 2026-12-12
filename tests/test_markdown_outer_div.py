"""A body wrapped in one plain outer div converts as if the wrapper were absent."""

from plane_toolchain.markdown import to_markdown

INNER = "<h2>Context</h2><p>x</p><h2>Scope</h2><ul><li>a</li></ul>"
CONVERTED = "## Context\n\nx\n\n## Scope\n\n* a"


def test_wrapped_body_converts_without_html_or_notice():
    assert to_markdown(f"\n <div>{INNER}</div>\n") == CONVERTED


def test_unwrapped_body_converts_as_before():
    assert to_markdown(INNER) == CONVERTED


def test_nested_div_is_still_preserved():
    text = to_markdown("<div><p>a</p><div><p>b</p></div></div>")
    assert "<div><p>b</p></div>" in text
    assert text.endswith("[HTML preserved for unsupported elements: div]")


def test_two_top_level_divs_are_preserved():
    text = to_markdown("<div><p>a</p></div><div><p>b</p></div>")
    assert "<div><p>a</p></div>" in text
    assert text.endswith("[HTML preserved for unsupported elements: div]")


def test_div_with_attributes_is_preserved():
    text = to_markdown('<div class="x"><p>a</p></div>')
    assert text.endswith("[HTML preserved for unsupported elements: div]")


def test_div_next_to_other_content_is_preserved():
    text = to_markdown("<p>a</p><div><p>b</p></div>")
    assert text.endswith("[HTML preserved for unsupported elements: div]")
