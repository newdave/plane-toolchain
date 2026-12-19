"""What the command handlers of several verb groups share: references, bodies and deletions."""

import argparse
import re
import sys
from html.parser import HTMLParser
from typing import Any

from plane_toolchain.ids import IDENTIFIER, canonical, is_uuid
from plane_toolchain.write_outcome import Call, ReadbackError
from plane_toolchain.errors import UsageError


PAGE_SIZE = 100


def task_reference(ref: str) -> None:
    """Raise UsageError unless ref is a UUID or an identifier such as PTC-12."""
    if not (is_uuid(ref) or IDENTIFIER.fullmatch(ref)):
        raise UsageError("Task must be a UUID or an identifier such as PTC-12")


async def resolve_task(
    call: Call, project: str, ref: str, explicit: str | None = None
) -> tuple[str, str]:
    """Return (project_id, workitem_id) for a UUID or identifier reference.

    An identifier carries its own project. If --project was given (explicit) and
    names a different project, refuse instead of silently picking one.
    """
    task_reference(ref)
    if is_uuid(ref):
        return canonical(project), canonical(ref)
    found = await call(
        "workitem",
        {"action": "retrieve_by_identifier", "workitem_identifier": ref.upper()},
    )
    found_project = canonical(found["project"])
    if explicit and canonical(explicit) != found_project:
        raise UsageError("Task is not in the --project given")
    return found_project, canonical(found["id"])


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def body_text(html: Any) -> str:
    """Return the text nodes of an HTML fragment with whitespace collapsed.

    A stray "<" that does not start a tag (as in "a < b") is escaped first so it
    stays text, matching how Plane stores it (&lt;).
    """
    source = re.sub(r"<(?![A-Za-z/!?])", "&lt;", str(html or ""))
    parser = _Text()
    parser.feed(source)
    parser.close()
    # Tags separate words: join nodes with a space, then collapse.
    return " ".join(" ".join(parser.parts).split())


def html_body(namespace: argparse.Namespace) -> str:
    """Return --html or --file text compacted, so Plane's editor adds no empty blocks."""
    from plane_toolchain.markdown import compact

    return compact(read_body(namespace, "--html or --file"))


def read_body(namespace: argparse.Namespace, option: str) -> str:
    """Return text from --html or --file (- is stdin); exactly one is required."""
    html, path = namespace.html, namespace.file
    if html is None and path is None:
        raise UsageError(f"{option} is required")
    if html is not None and path is not None:
        raise UsageError(f"Cannot read {option}")
    if html is not None:
        text = html
    else:
        try:
            if path == "-":
                text = sys.stdin.buffer.read().decode("utf-8")
            else:
                with open(path, "rb") as handle:
                    text = handle.read().decode("utf-8")
        except (OSError, UnicodeDecodeError, AttributeError):
            raise UsageError(f"Cannot read {option}") from None
    if not text.strip():
        raise UsageError("--html or --file must not be empty")
    return text


def markdown_body(namespace: argparse.Namespace) -> str | None:
    md, path = getattr(namespace, "md", None), getattr(namespace, "md_file", None)
    if md is None and path is None:
        return None
    return read_body(argparse.Namespace(html=md, file=path), "--md or --md-file")


def reader(call: Call, namespace: argparse.Namespace):
    from plane_toolchain.lean_reads import ReadSession

    if not hasattr(namespace, "reader"):
        namespace.reader = ReadSession(call, getattr(namespace, "names", None))
    return namespace.reader


def member_view(value: Any) -> Any:
    """Reduce a stored assignee to its id and display name, dropping the email address."""
    if not isinstance(value, dict):
        return value
    return {"id": value.get("id"), "display_name": value.get("display_name")}


async def current_member(call: Call) -> dict:
    """Return the authenticated member's id and display name, never the email address."""
    me = await call("member", {"action": "me"})
    if not isinstance(me, dict) or not me.get("id"):
        raise ReadbackError
    return {"id": me["id"], "display_name": me.get("display_name") or me.get("first_name")}


def require_destructive(destructive: Any) -> None:
    """Refuse a delete verb that was not given destructive true, before any hosted request.

    The wording matches the refusal raw gives, so every delete verb refuses the same way."""
    if destructive is not True:
        raise UsageError("Destructive hosted action; pass destructive true only when asked")


def deletion_status(present_before: bool, present_after: bool) -> str:
    """Name a verified delete as deleted or already absent; a stored object is a failed delete."""
    if present_after:
        raise ReadbackError
    return "deleted" if present_before else "already absent"


ARCHIVABLE = ("completed", "cancelled")
