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
    soup = BeautifulSoup(html or "", "html.parser")
    if section is not None:
        headings = [
            h
            for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
            if h.get_text(" ", strip=True).casefold() == section.strip().casefold()
        ]
        if len(headings) != 1:
            raise ValueError("Section must match exactly one heading")
        heading = headings[0]
        nodes = [heading]
        for sibling in heading.next_siblings:
            if getattr(sibling, "name", None) in {"h1", "h2", "h3", "h4", "h5", "h6"} and int(
                sibling.name[1]
            ) <= int(heading.name[1]):
                break
            nodes.append(sibling)
        soup = BeautifulSoup("".join(str(node) for node in nodes), "html.parser")
    converter = _Converter()
    text = converter.convert_soup(soup).strip()
    if converter.preserved:
        text += (
            "\n\n[HTML preserved for unsupported elements: "
            + ", ".join(sorted(converter.preserved))
            + "]"
        )
    return text
