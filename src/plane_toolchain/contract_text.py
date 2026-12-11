"""Read the per-action argument lists that hosted tool descriptions document."""

import re

ENTRY = re.compile(r"(?:^|[;.])\s*([A-Za-z_]\w*)\s*\(([^()]*)\)")
NAME = re.compile(r"[A-Za-z_]\w*")


def action_arguments(description):
    """Return {action: set of documented argument names} from an "Actions:" block.

    Each entry reads `name (required, names; optional more, names) -- comment;`. Line wraps,
    comments and trailing prose after the block are tolerated. A description without a block, or an
    action the block does not list, yields no entry, so the caller can fall back to tool-wide
    properties."""
    marker = re.search(r"^\s*Actions:[ \t]*$", description or "", re.MULTILINE)
    if marker is None:
        return {}
    block = re.split(r"\n\s*\n", description[marker.end() :].strip(), maxsplit=1)[0]
    block = re.sub(r"\s+", " ", block)
    listed = {}
    for action, text in ENTRY.findall(block):
        arguments = set()
        for part in text.split(";"):
            part = part.strip()
            if part.startswith("no required"):
                continue
            part = part.removeprefix("optional").strip()
            arguments.update(
                found.group() for piece in part.split(",") if (found := NAME.match(piece.strip()))
            )
        listed.setdefault(action, arguments)
    return listed
