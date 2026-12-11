"""The Markdown subset shared by read and write converters."""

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
        "a",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
    }
)


class _Converter(MarkdownConverter):
    def __init__(self):
        super().__init__(heading_style="ATX", bullets="*", escape_underscores=False)
        self.preserved = set()

    def process_tag(self, node, parent_tags=None):
        if node.name != "[document]" and node.name not in SUPPORTED_TAGS:
            self.preserved.add(node.name)
            return str(node)
        return super().process_tag(node, parent_tags)


def to_markdown(html: str, section: str | None = None) -> str:
    """Convert supported markup and retain unknown elements as HTML with a notice."""
    empty = empty_items(html)
    html = clean(html)
    soup = BeautifulSoup(html, "html.parser")
    if section is not None:
        selected = section_nodes(html, section)
        soup = BeautifulSoup("".join(str(node) for node in selected), "html.parser")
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


# Ordered once for validation and the plane-tasks skill's layout section (a test compares them).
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
    """Text of the skill's "Task description layout" section, derived from LAYOUT."""
    lines = [
        "## Task description layout",
        "",
        "Use these `##` headings in this order; unmarked ones are required. Scope and Acceptance are lists.",
        "",
    ]
    lines += [f"- `## {title}`" + ("" if needed else " (optional)") for title, needed in LAYOUT]
    return "\n".join(lines) + "\n"


def to_html(markdown: str) -> str:
    """Render the shared subset, escaping raw HTML and refusing unsupported constructs."""
    from markdown_it import MarkdownIt

    html = MarkdownIt("commonmark", {"html": False}).enable("table").render(markdown)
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
    for text in list(soup.find_all(string=True)):
        if not text.strip() and not text.find_parent(["pre", "code"]) and _between_blocks(text):
            text.extract()
    return str(soup)


def _empty(node) -> bool:
    # Mentions, images and other elements carry no text but are content, so only
    # paragraphs and line breaks may be left in an empty block.
    return not node.get_text().strip() and not node.find(lambda tag: tag.name not in {"p", "br"})


def clean(html: str) -> str:
    """Compact the HTML and remove the empty list items and paragraphs it caused."""
    soup = BeautifulSoup(compact(html), "html.parser")
    for item in soup.find_all("li"):
        if _empty(item):
            item.decompose()
    for paragraph in soup.find_all("p"):
        if paragraph.parent is not None and _empty(paragraph):
            paragraph.decompose()
    return compact(str(soup))


def empty_items(html: str) -> int:
    """Count list items with no content."""
    return sum(_empty(item) for item in BeautifulSoup(html or "", "html.parser").find_all("li"))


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
    soup = BeautifulSoup(html, "html.parser")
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


def structure(html: str) -> tuple:
    """Compare elements and text while accepting Plane's editor metadata/wrappers."""
    from bs4 import NavigableString, Tag

    ignored = {"class", "data-id", "data-spacing-group", "data-tight", "spellcheck"}

    def nodes(parent):
        result = []
        for node in parent.children:
            if isinstance(node, NavigableString):
                text = (
                    str(node) if node.find_parent(["pre", "code"]) else " ".join(str(node).split())
                )
                if text:
                    result.append(text)
            elif isinstance(node, Tag):
                attrs = tuple(
                    sorted((k, str(v)) for k, v in node.attrs.items() if k not in ignored)
                )
                children = nodes(node)
                if (node.name == "p" and node.parent.name == "li") or (
                    node.name == "div" and not attrs
                ):
                    result.extend(children)
                elif node.name == "tbody":
                    result.extend(children)
                else:
                    name = "strong" if node.name == "b" else node.name
                    result.append((name, attrs, children))
        return tuple(result)

    return nodes(BeautifulSoup(html, "html.parser"))
