import pytest
from plane_toolchain.markdown import (
    to_html,
    to_markdown,
    check_layout,
    headings,
    replace_section,
    structure,
)


@pytest.mark.parametrize(
    "sample",
    [
        "## Heading",
        "* Outer\n  * Inner",
        "1. One\n2. Two",
        "`x < y`",
        "```\nx < y\n```",
        "**bold**",
        "*italic*",
        "***bold italic***",
        "Mixed **bold** and *italic* text",
        "[link](https://example.com)",
        "| A |\n| --- |\n| B |",
    ],
)
def test_subset_round_trip(sample):
    assert to_markdown(to_html(sample)) == sample


@pytest.mark.parametrize(
    "html, markdown",
    [
        ("<p># x</p>", "\\# x"),
        ("<p>1. x</p>", "1\\. x"),
        ("<p>2) x</p>", "2\\) x"),
        ("<p>- x</p>", "\\- x"),
        ("<p>+ x</p>", "\\+ x"),
        ("<p>&gt; x</p>", "\\> x"),
        ("<p>---</p>", "\\---"),
        ("<p>a\n===</p>", "a\n\\==="),
        ("<p>~~~</p>", "\\~~~"),
        ("<p>a<br/>- b</p>", "a  \n\\- b"),
        ("<p>a\n- b</p>", "a\n\\- b"),
        ("<ul><li># x</li><li><p>1. y</p></li></ul>", "* \\# x\n* 1\\. y"),
        ("<ul><li>a<ul><li>- b</li></ul></li></ul>", "* a\n  * \\- b"),
        (
            "<table><thead><tr><th>a|b</th><th>c</th></tr></thead>"
            "<tbody><tr><td>x | y</td><td><code>p|q</code></td></tr></tbody></table>",
            "| a\\|b | c |\n| --- | --- |\n| x \\| y | `p\\|q` |",
        ),
    ],
)
def test_literal_markers_survive_a_round_trip(html, markdown):
    assert to_markdown(html) == markdown
    assert structure(to_html(markdown)) == structure(html)


@pytest.mark.parametrize("language", ["py", "c++", "shell-session"])
def test_code_language_survives_a_round_trip(language):
    """structure() ignores classes, so the stored HTML itself is compared."""
    html = f'<pre><code class="language-{language}"># x\n- y | z\n</code></pre>'
    assert to_markdown(html) == f"```{language}\n# x\n- y | z\n```"
    assert to_html(to_markdown(html)) == html


@pytest.mark.parametrize(
    "html, markdown",
    [
        ("<p>#tag, -5, 1.5, C# and a - b | c</p>", "#tag, -5, 1.5, C# and a - b | c"),
        ("<p>a <em>b</em> - c</p>", "a *b* - c"),
        ("<p><strong>1. x</strong></p>", "**1. x**"),
        ("<h2>1. Intro</h2>", "## 1. Intro"),
        ("<p><code># x</code></p>", "`# x`"),
        ("<pre><code>x\n</code></pre>", "```\nx\n```"),
    ],
)
def test_text_that_is_not_a_marker_gains_no_escape(html, markdown):
    assert to_markdown(html) == markdown


@pytest.mark.parametrize(
    ("sample", "construct"),
    [
        ("> quote", "blockquote"),
        ("![alt](https://example.com/a.png)", "img"),
        ("---", "hr"),
    ],
)
def test_unsupported_construct_names_tag(sample, construct):
    with pytest.raises(ValueError, match=construct):
        to_html(sample)


def test_html_is_escaped():
    html = to_html("<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_layout_required_optional_duplicate_unknown_order():
    assert not check_layout(
        ["Context", "Files", "Scope", "Preconditions", "Acceptance", "Dependencies", "Notes"]
    )
    assert "Acceptance" in " ".join(check_layout(["Context", "Scope"]))
    assert "Duplicate" in " ".join(check_layout(["Context", "Scope", "Scope", "Acceptance"]))
    assert "Other" in " ".join(check_layout(["Context", "Scope", "Acceptance", "Other"]))
    assert "order" in " ".join(check_layout(["Scope", "Context", "Acceptance"]))


def test_headings_parse_html():
    assert headings("<h2>Context</h2><h3>nested</h3><h2>Scope</h2>") == ["Context", "Scope"]


def test_replace_preserves_other_sections_structure():
    old = '<h2 class="x">Context</h2><p>A <strong>B</strong></p><h2>Scope</h2><ul><li>C</li></ul><h2>Acceptance</h2><p>Old</p><h2>Notes</h2><custom>x</custom>'
    new = replace_section(old, "Acceptance", "<ul><li>New</li></ul>")
    assert "<p>Old</p>" not in new
    assert "<ul><li>New</li></ul>" in new
    assert structure(new[: new.index("<h2>Acceptance")]) == structure(
        old[: old.index("<h2>Acceptance")]
    )
    assert "<custom>x</custom>" in new


@pytest.mark.parametrize("html", ["<h2>Other</h2>", "<h2>Scope</h2><h3>Scope</h3>"])
def test_replace_refuses_missing_duplicate(html):
    with pytest.raises(ValueError):
        replace_section(html, "Scope", "<p>x</p>")


def test_structure_accepts_editor_attributes_and_list_paragraphs():
    assert structure("<ul><li>Text</li></ul>") == structure(
        '<ul data-id="x"><li><p class="editor">Text</p></li></ul>'
    )
    assert structure("<ul><li>Text</li></ul>") != structure("<ol><li>Text</li></ol>")


def test_structure_normalizes_equivalent_bold_and_table_containers():
    assert structure("<b>x</b>") == structure("<strong>x</strong>")
    assert structure("<table><tr><td>x</td></tr></table>") == structure(
        "<table><tbody><tr><td>x</td></tr></tbody></table>"
    )
    assert structure('<image-component src="one"></image-component>') != structure(
        '<image-component src="two"></image-component>'
    )


EDITOR_TABLE = (
    '<table data-id="t"><tbody><tr data-id="r" style="">'
    '<th data-id="h" colspan="1" rowspan="1" colwidth="150" background="none"'
    ' style="background-color: none;"><p class="editor-paragraph-block">Verb</p></th></tr>'
    '<tr data-id="r2" style=""><td data-id="c" colspan="1" rowspan="1" colwidth="150" style="">'
    '<p class="editor-paragraph-block"><code>list</code> now</p></td></tr></tbody></table>'
)


def test_structure_accepts_the_stored_form_of_a_markdown_table():
    rendered = to_html("| Verb |\n| --- |\n| `list` now |\n")
    assert structure(rendered) == structure(EDITOR_TABLE)


def test_structure_still_detects_table_content_changes():
    rendered = to_html("| Verb |\n| --- |\n| `list` now |\n")
    assert structure(rendered) != structure(EDITOR_TABLE.replace("Verb", "Other"))
    assert structure(rendered) != structure(
        EDITOR_TABLE.replace("<th ", "<td ").replace("</th>", "</td>")
    )
    assert structure(rendered) != structure(EDITOR_TABLE.replace("now", "later"))


def test_structure_accepts_bold_split_around_code_but_not_lost_bold():
    rendered = to_html("- **Sub-tasks (`workitem`).** Text\n")
    stored = (
        "<ul><li><p><strong>Sub-tasks (</strong><code>workitem</code>"
        "<strong>).</strong> Text</p></li></ul>"
    )
    assert structure(rendered) == structure(stored)
    assert structure(rendered) != structure(stored.replace("<strong>).</strong>", ")."))
    assert structure(rendered) != structure(stored.replace("<code>workitem</code>", "workitem"))
    assert structure("<p><em>x</em></p>") != structure("<p><strong>x</strong></p>")
    assert structure('<p><a href="a">x</a></p>') != structure('<p><a href="b">x</a></p>')


def test_structure_treats_absent_and_default_spans_as_equal():
    plain = "<table><tbody><tr><td>x</td></tr></tbody></table>"
    explicit = '<table><tbody><tr><td colspan="1" rowspan="1">x</td></tr></tbody></table>'
    assert structure(plain) == structure(explicit)


def test_structure_detects_meaningful_span_changes():
    plain = "<table><tbody><tr><td>x</td></tr></tbody></table>"
    for attrs in ('colspan="2"', 'rowspan="2"', 'colspan="2" rowspan="3"'):
        spanned = f"<table><tbody><tr><td {attrs}>x</td></tr></tbody></table>"
        assert structure(plain) != structure(spanned)
    two = '<table><tbody><tr><th colspan="2">x</th></tr></tbody></table>'
    three = '<table><tbody><tr><th colspan="3">x</th></tr></tbody></table>'
    assert structure(two) != structure(three)
    assert structure(EDITOR_TABLE) != structure(
        EDITOR_TABLE.replace('colspan="1"', 'colspan="2"', 1)
    )


@pytest.mark.parametrize(
    ("sample", "anchor"),
    [
        ("See https://example.com/a_b now", '<a href="https://example.com/a_b">'),
        ("- item https://example.com/y", '<a href="https://example.com/y">'),
        ("| A |\n| --- |\n| https://example.com |", '<a href="https://example.com">'),
        ("Mail mailto:a@example.com", '<a href="mailto:a@example.com">'),
    ],
)
def test_bare_url_becomes_link(sample, anchor):
    assert anchor in to_html(sample)


@pytest.mark.parametrize(
    "sample", ["Use `https://example.com` here", "```\nhttps://example.com\n```"]
)
def test_url_in_code_stays_text(sample):
    assert "<a " not in to_html(sample)


EDITOR_LINK = 'target="_blank" rel="noopener noreferrer nofollow" class="underline"'


@pytest.mark.parametrize(
    ("sample", "stored"),
    [
        (
            "**[b](https://x.com)**",
            f'<p><strong><a {EDITOR_LINK} href="https://x.com">b</a></strong></p>',
        ),
        ("*[i](https://x.com)*", f'<p><a {EDITOR_LINK} href="https://x.com"><em>i</em></a></p>'),
        (
            "[**b**](https://x.com)",
            f'<p><a {EDITOR_LINK} href="https://x.com"><strong>b</strong></a></p>',
        ),
    ],
)
def test_structure_accepts_editor_link_inside_marks(sample, stored):
    assert structure(to_html(sample)) == structure(stored)


def test_structure_sees_changed_link_inside_marks():
    assert structure(to_html("**[b](https://x.com)**")) != structure(
        to_html("**[b](https://y.com)**")
    )


def test_italic_reads_back_as_markdown():
    assert to_markdown("<p><em>a</em> and <i>b</i> and <strong>c</strong></p>") == (
        "*a* and *b* and **c**"
    )


@pytest.mark.parametrize(
    "sample", ["Update README.md and plane.sh", "www.example.com", "git@github.com:org/repo"]
)
def test_text_without_scheme_stays_text(sample):
    assert "<a " not in to_html(sample)
