"""The Markdown subset shared by read and write converters."""

import re
from typing import Any

from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

# Structural paragraph/line-break tags support the listed Markdown constructs.
SUPPORTED_TAGS = frozenset(
    {
        "p",
        "br",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "code",
        "pre",
        "strong",
        "b",
        "em",
        "i",
        "a",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
    }
)


# Literal text that Markdown would read as a block marker when it starts a line: a heading, a
# bullet, an ordered item, a quote, a rule, a heading underline or a code fence. Asterisks are
# already escaped everywhere.
_MARKER = re.compile(
    r"^([ \t]*)(?:(\d{1,9})(?=[.)](?:\s|$))"
    r"|(?=#{1,6}(?:\s|$)|[-+](?:\s|$)|>|(?:-{2,}|_{3,}|=+)[ \t]*$|`{3}|~{3}))",
    re.MULTILINE,
)


def _code_language(pre) -> str | None:
    """The language of a fenced block, which to_html stores as a class on its code element."""
    code = pre.find("code")
    classes = (code.get("class") or []) if code else []
    return next((c.removeprefix("language-") for c in classes if c.startswith("language-")), None)


class _Converter(MarkdownConverter):
    def __init__(self):
        super().__init__(
            heading_style="ATX",
            bullets="*",
            escape_underscores=False,
            code_language_callback=_code_language,
        )
        self.preserved = set()

    def process_tag(self, node, parent_tags=None):
        if node.name != "[document]" and node.name not in SUPPORTED_TAGS:
            self.preserved.add(node.name)
            return str(node)
        return super().process_tag(node, parent_tags)

    def process_text(self, el, parent_tags=None):
        """Escape a literal block marker where the text starts a line of a paragraph or item."""
        text = super().process_text(el, parent_tags)
        if el.parent.name not in {"p", "li", "div", "[document]"}:
            return text
        before = el.previous_sibling
        if before is None or before.name in BLOCKS | {"br"}:
            return _MARKER.sub(r"\g<0>\\", text)
        # Text after an inline element continues that line, so only its later lines can start one.
        first, newline, rest = text.partition("\n")
        return first + newline + _MARKER.sub(r"\g<0>\\", rest)

    def convert_td(self, el, text, parent_tags):
        return super().convert_td(el, text.replace("|", "\\|"), parent_tags)

    def convert_th(self, el, text, parent_tags):
        return super().convert_th(el, text.replace("|", "\\|"), parent_tags)


def to_markdown(html: str, section: str | None = None) -> str:
    """Convert supported markup and retain unknown elements as HTML with a notice."""
    soup = BeautifulSoup(html or "", "html.parser")
    _unwrap_outer_div(soup)
    empty = _count_empty(soup)
    _clean_soup(soup)
    if section is not None:
        selected = _section_nodes(soup, section)
        for node in selected:
            node.extract()
        soup.clear()
        for node in selected:
            soup.append(node)
    converter = _Converter()
    text = converter.convert_soup(soup).strip()
    if empty:
        text += f"\n\n[{empty} empty list items hidden; `task repair` removes them]"
    if converter.preserved:
        text += (
            "\n\n[HTML preserved for unsupported elements: "
            + ", ".join(sorted(converter.preserved))
            + "]"
        )
    return text


def _unwrap_outer_div(soup) -> None:
    """Drop a lone attribute-free outer div so its children convert normally."""
    content = [node for node in soup.contents if str(node).strip()]
    if len(content) == 1 and content[0].name == "div" and not content[0].attrs:
        content[0].unwrap()


# Ordered once for validation and the plane-tasks skill's layout.md file (a test compares them).
LAYOUT = (
    ("Context", True),
    ("Files", False),
    ("Scope", True),
    ("Preconditions", False),
    ("Acceptance", True),
    ("Dependencies", False),
    ("Notes", False),
)


def layout_reference() -> str:
    """Text of the plane-tasks skill's layout.md file, derived from LAYOUT."""
    lines = [
        "# Task description layout",
        "",
        "Use these `##` headings in this order; unmarked ones are required. Scope and Acceptance are lists.",
        "",
    ]
    lines += [f"- `## {title}`" + ("" if needed else " (optional)") for title, needed in LAYOUT]
    return "\n".join(lines) + "\n"


def to_html(markdown: str) -> str:
    """Render the shared subset, escaping raw HTML and refusing unsupported constructs."""
    from markdown_it import MarkdownIt

    # Linkify turns an address with a scheme, such as https://, into a link. Fuzzy matching
    # stays off: it would link file names such as README.md and plane.sh as hosts, and an
    # SSH remote such as git@github.com as an email address.
    parser = MarkdownIt("commonmark", {"html": False, "linkify": True})
    parser.linkify.set({"fuzzy_link": False, "fuzzy_email": False})
    html = parser.enable(["table", "linkify"]).render(markdown)
    soup = BeautifulSoup(html, "html.parser")
    unsupported = sorted({tag.name for tag in soup.find_all(True)} - SUPPORTED_TAGS)
    if unsupported:
        raise ValueError("Unsupported Markdown construct: " + ", ".join(unsupported))
    return compact(html)


# Elements Plane's editor treats as blocks: a text node between two of them becomes a block.
BLOCKS = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "pre", "blockquote", "hr"}
    | {"table", "thead", "tbody", "tr", "th", "td", "div"}
)


def _between_blocks(node) -> bool:
    from bs4 import Tag

    return all(
        sibling is None or (isinstance(sibling, Tag) and sibling.name in BLOCKS)
        for sibling in (node.previous_sibling, node.next_sibling)
    )


def compact(html: str) -> str:
    """Drop whitespace-only text between block elements.

    Plane's editor turns each such text node into an empty paragraph, or an empty bullet
    inside a list, and saves that back when the task is opened. Text in pre and code, and
    whitespace between inline elements, is kept.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    _compact_soup(soup)
    return str(soup)


def _compact_soup(soup) -> None:
    for text in list(soup.find_all(string=True)):
        if not text.strip() and not text.find_parent(["pre", "code"]) and _between_blocks(text):
            text.extract()


def _empty(node) -> bool:
    # Mentions, images and other elements carry no text but are content, so only
    # paragraphs and line breaks may be left in an empty block.
    return not node.get_text().strip() and not node.find(lambda tag: tag.name not in {"p", "br"})


def clean(html: str) -> str:
    """Compact the HTML and remove the empty list items and paragraphs it caused."""
    soup = BeautifulSoup(html or "", "html.parser")
    _clean_soup(soup)
    return str(soup)


def _clean_soup(soup) -> None:
    """Apply clean() to an already parsed tree in place."""
    _compact_soup(soup)
    for item in soup.find_all("li"):
        if _empty(item):
            item.decompose()
    for paragraph in soup.find_all("p"):
        if paragraph.parent is not None and _empty(paragraph):
            paragraph.decompose()
    _compact_soup(soup)


def needs_repair(html: str) -> bool:
    """Report whether clean() would change the stored HTML.

    structure() ignores whitespace, so it cannot see the newlines between blocks that Plane's
    editor later turns into empty bullets. This compares serialised HTML instead. The stored
    HTML is re-serialised by the same parser first, so attribute order and tag spelling do not
    count as damage.
    """
    return bool(html) and clean(html) != str(BeautifulSoup(html, "html.parser"))


def has_block_whitespace(html: str) -> bool:
    """Report whether whitespace text sits between block elements."""
    return bool(html) and compact(html) != str(BeautifulSoup(html, "html.parser"))


def empty_items(html: str) -> int:
    """Count list items with no content."""
    return _count_empty(BeautifulSoup(html or "", "html.parser"))


def _count_empty(soup) -> int:
    return sum(_empty(item) for item in soup.find_all("li"))


def headings(html: str) -> list[str]:
    return [h.get_text(" ", strip=True) for h in BeautifulSoup(html, "html.parser").find_all("h2")]


def check_layout(titles: list[str], *, required=True) -> list[str]:
    """Report missing, unknown, duplicate or out-of-order task sections."""
    positions = {title: index for index, (title, _) in enumerate(LAYOUT)}
    problems = []
    for title, needed in LAYOUT:
        if required and needed and title not in titles:
            problems.append("Missing heading: " + title)
    for title in dict.fromkeys(titles):
        if title not in positions:
            problems.append("Unknown heading: " + title)
        if titles.count(title) > 1:
            problems.append("Duplicate heading: " + title)
    ordered = [positions[title] for title in titles if title in positions]
    if ordered != sorted(ordered):
        problems.append("Headings are out of layout order")
    return problems


def section_nodes(html: str, title: str) -> list:
    """Return the unique heading and siblings through the next same/higher heading."""
    return _section_nodes(BeautifulSoup(html, "html.parser"), title)


def _section_nodes(soup, title: str) -> list:
    matches = [
        h
        for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
        if h.get_text(" ", strip=True).casefold() == title.strip().casefold()
    ]
    if len(matches) != 1:
        raise ValueError("Section must match exactly one heading: " + title)
    heading = matches[0]
    nodes = [heading]
    for sibling in heading.next_siblings:
        if getattr(sibling, "name", None) in {"h1", "h2", "h3", "h4", "h5", "h6"} and int(
            sibling.name[1]
        ) <= int(heading.name[1]):
            break
        nodes.append(sibling)
    return nodes


def replace_section(html: str, title: str, new_html: str) -> str:
    """Replace only a section's content, retaining its existing heading."""
    nodes = section_nodes(html, title)
    heading = nodes[0]
    soup = heading
    while soup.parent is not None:
        soup = soup.parent
    for node in nodes[1:]:
        node.extract()
    for node in reversed(list(BeautifulSoup(new_html, "html.parser").contents)):
        heading.insert_after(node)
    return str(soup)


MARKS = {
    "strong": "strong",
    "b": "strong",
    "em": "em",
    "i": "em",
    "code": "code",
    "s": "s",
    "del": "s",
}
# Attributes Plane's editor adds to table rows and cells; the Markdown renderer sets none of them.
TABLE_ATTRS = {"colspan", "rowspan", "colwidth", "background", "style"}
# Of those, spans change the layout, so only their default value of one counts as absent.
SPAN_ATTRS = {"colspan", "rowspan"}


def structure(html: str) -> tuple:
    """Compare elements and text while accepting Plane's editor metadata and wrappers.

    The editor adds classes and ids, wraps list item and table cell text in paragraphs, turns
    a table head and body into one body, adds default cell attributes, and stores inline
    formatting as marks on text, so bold around code becomes separate bold and code runs.
    Inline marks are therefore compared as runs of text with a mark set, and code carries no
    other mark, as it does in the editor.
    """
    from bs4 import NavigableString, Tag

    ignored = {"class", "data-id", "data-spacing-group", "data-tight", "spellcheck"}

    def mark_set(marks, node):
        marks = marks | {MARKS[node.name]} if node.name in MARKS else marks
        if node.name == "a":
            marks = marks | {("a", str(node.get("href") or ""))}
        if "code" in marks:
            marks = {mark for mark in marks if mark == "code" or isinstance(mark, tuple)}
        return frozenset(marks)

    def merge(items):
        merged = []
        for item in items:
            if (
                merged
                and isinstance(item, list)
                and isinstance(merged[-1], list)
                and item[:2] == merged[-1][:2]
            ):
                merged[-1][2] += item[2]
            else:
                merged.append(item if not isinstance(item, list) else list(item))
        result = []
        for item in merged:
            if not isinstance(item, list):
                result.append(item)
                continue
            marks, raw, text = item
            text = text if raw else " ".join(text.split())
            if text:
                result.append(
                    text if not marks else (("marks", tuple(sorted(map(str, marks)))), text)
                )
        return result

    def nodes(parent, marks=frozenset()):
        result = []
        for node in parent.children:
            if isinstance(node, NavigableString):
                raw = bool(node.find_parent(["pre", "code"]))
                result.append([marks, raw, str(node)])
            elif isinstance(node, Tag):
                if node.name == "a":
                    result.append(link(node, marks))
                elif node.name in MARKS:
                    result.extend(nodes_raw(node, mark_set(marks, node)))
                else:
                    result.append(element(node))
        return merge(result)

    def link(node, marks):
        # Only the target counts: the editor adds target, rel and class to every link.
        return ("a", (("href", str(node.get("href") or "")),), nodes(node, mark_set(marks, node)))

    def nodes_raw(parent, marks):
        # Inline children are kept unmerged so runs merge across the removed wrapper.
        result = []
        for node in parent.children:
            if isinstance(node, NavigableString):
                result.append([marks, bool(node.find_parent(["pre", "code"])), str(node)])
            elif isinstance(node, Tag):
                if node.name == "a":
                    result.append(link(node, marks))
                elif node.name in MARKS:
                    result.extend(nodes_raw(node, mark_set(marks, node)))
                else:
                    result.append(element(node))
        return result

    def element(node):
        table = node.name in {"tr", "td", "th"}
        drop = ignored | (TABLE_ATTRS if table else set())
        attrs = [(k, str(v)) for k, v in node.attrs.items() if k not in drop]
        if table:
            attrs += [
                (k, str(node.attrs[k]).strip())
                for k in SPAN_ATTRS
                if k in node.attrs and str(node.attrs[k]).strip() not in {"", "1"}
            ]
        attrs = tuple(sorted(attrs))
        children = nodes(node)
        if (
            (node.name == "p" and node.parent.name in {"li", "td", "th"})
            or (node.name == "div" and not attrs)
            or node.name in {"tbody", "thead"}
        ):
            return ("flatten", children)
        name = "strong" if node.name == "b" else node.name
        return (name, attrs, children)

    def unflatten(items):
        result = []
        for item in items:
            if isinstance(item, tuple) and item and item[0] == "flatten":
                result.extend(unflatten(item[1]))
            elif isinstance(item, tuple) and len(item) == 3 and isinstance(item[2], list):
                result.append((item[0], item[1], tuple(unflatten(item[2]))))
            else:
                result.append(item)
        return result

    return tuple(unflatten(nodes(BeautifulSoup(html, "html.parser"))))


HTML_COPY_SUFFIXES = ("_stripped", "_binary", "_json")
HTML_MESSAGE = "A *_html argument must be Markdown, not HTML; the facade converts it for Plane"
_CODE = re.compile(r"```.*?```|~~~.*?~~~|`[^`\n]*`", re.DOTALL)
_TAG = re.compile(
    r"</?(?:p|div|span|br|hr|h[1-6]|ul|ol|li|strong|b|em|i|a|table|thead|tbody|tr|th|td|pre"
    r"|code|blockquote|img)(?:\s[^<>]*)?/?>",
    re.IGNORECASE,
)


def looks_like_html(text: str) -> bool:
    """Report whether Markdown text, outside code, contains a known HTML tag."""
    return bool(_TAG.search(_CODE.sub("", text)))


def request_html(value: Any) -> Any:
    """Convert every `*_html` string argument from Markdown to compact HTML, refusing HTML."""
    if isinstance(value, list):
        return [request_html(item) for item in value]
    if not isinstance(value, dict):
        return value
    converted = {}
    for key, item in value.items():
        if key.endswith("_html") and isinstance(item, str):
            if looks_like_html(item):
                raise ValueError(HTML_MESSAGE)
            converted[key] = to_html(item)
        else:
            converted[key] = request_html(item)
    return converted


def result_markdown(value: Any, *, drop_copies: bool = True) -> Any:
    """Replace every `*_html` field of a hosted result with Markdown under the base name.

    A hosted field that already has the base name (the legacy document copy) is replaced.

    `description_html` becomes `description` and `comment_html` becomes `comment`. The copies of
    the same body (`*_stripped`, `*_binary`, `*_json`) are dropped unless `drop_copies` is false.
    """
    if isinstance(value, list):
        return [result_markdown(item, drop_copies=drop_copies) for item in value]
    if not isinstance(value, dict):
        return value
    bases = {key[:-5] for key in value if key.endswith("_html")}
    result = {}
    for key, item in value.items():
        if key.endswith("_html"):
            result[key[:-5]] = to_markdown(item) if isinstance(item, str) else item
        elif key in bases:
            continue
        elif drop_copies and any(key == base + s for base in bases for s in HTML_COPY_SUFFIXES):
            continue
        else:
            result[key] = result_markdown(item, drop_copies=drop_copies)
    return result
