"""One set of rules for what became of a hosted write (PTC-441).

The CLI verbs, the facade verbs and ``raw`` all ask the same three questions here: was the write
confirmed, was it refused, or is its outcome uncertain. Decision 0007 makes a response that holds
every sent field the verification of a write. When it does not, one read limited to those fields
decides. Decision 0009 settles a failed write whose outcome is uncertain by reading the field
back, and allows a second attempt only when that read still shows the old value.
"""

from collections.abc import Awaitable, Callable, Mapping
from enum import StrEnum
from typing import Any

from bs4 import BeautifulSoup, NavigableString

from plane_toolchain.connection import (
    AccessError,
    ClientRefused,
    NameRefused,
    RateLimited,
    ToolError,
)
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.markdown import structure

Call = Callable[[str, dict], Awaitable[Any]]
# A rate limit that asks for a longer wait than this is returned to the caller.
SETTLE_WAIT_LIMIT = 60
INLINE = {"a", "b", "br", "code", "em", "i", "s", "span", "strong", "u"}


class Outcome(StrEnum):
    CONFIRMED = "confirmed"
    REFUSED = "refused"
    UNCERTAIN = "uncertain"


class ReadbackError(Exception):
    """A write was not confirmed by rereading; exit code 5."""

    def __init__(self, message: str | None = None, *, fields=()):
        if message is None:
            differs = f" (stored {', '.join(fields)} differs from what was sent)" if fields else ""
            message = f"write not confirmed by readback{differs}; check the remote state"
        super().__init__(message)


def failed(error: Exception) -> Outcome:
    """Classify a failed write: refused when Plane definitely stored nothing, else uncertain."""
    refused = isinstance(error, (AccessError, ClientRefused, NameRefused))
    return Outcome.REFUSED if refused else Outcome.UNCERTAIN


def settles(error: Exception) -> bool:
    """Say whether a failed write is worth settling by a read.

    An error that did not come from a hosted call says nothing about the write, and a rate limit
    that asks for more than a minute is not worth waiting for, so both go back to the caller.
    """
    if not isinstance(error, ToolError) or failed(error) is Outcome.REFUSED:
        return False
    return not (isinstance(error, RateLimited) and (error.retry_after or 0) > SETTLE_WAIT_LIMIT)


def identity(value: Any) -> Any:
    """The id of a nested object, or the value itself."""
    return value.get("id") if isinstance(value, dict) else value


def subset(stored: Any, sent: Any) -> bool:
    """Say whether a stored object holds every key of a sent object, ids compared as ids."""
    if isinstance(sent, dict):
        if not isinstance(stored, dict):
            return False
        return all(key in stored and subset(stored[key], value) for key, value in sent.items())
    if isinstance(sent, list):
        return (
            isinstance(stored, list)
            and len(stored) == len(sent)
            and all(subset(a, b) for a, b in zip(stored, sent, strict=True))
        )
    if isinstance(sent, str) and is_uuid(sent):
        return isinstance(stored, str) and is_uuid(stored) and canonical(stored) == canonical(sent)
    return stored == sent


def same_html(stored: Any, sent: str) -> bool:
    """Compare two bodies by structure, or by words when the sent one has text outside a block.

    Plane's editor wraps such loose text in paragraphs of its own choice, so its elements differ
    from the sent ones even though the write was stored.
    """
    if not isinstance(stored, str):
        return False
    if structure(stored) == structure(sent):
        return True
    old, new = (BeautifulSoup(html, "html.parser") for html in (stored, sent))
    loose = any(
        bool(node.strip()) if isinstance(node, NavigableString) else node.name in INLINE
        for node in new.children
    )
    return loose and old.get_text(" ").split() == new.get_text(" ").split()


def same(field: str, stored: Any, sent: Any) -> bool:
    """Compare one stored field with the value that was sent."""
    if field.endswith("_html"):
        return same_html(stored, sent)
    if (
        sent is None
        or (isinstance(sent, (list, set)) and not sent)
        or (field == "priority" and sent == "none")
    ):
        # Plane stores "nothing" as null, an empty list or the word none.
        return stored in (None, [], "none", "")
    if isinstance(sent, dict):
        return subset(stored, sent)
    if isinstance(stored, list):
        wanted = sent.split(",") if isinstance(sent, str) else sent
        return {str(identity(item)).lower() for item in stored} == {
            str(item).lower() for item in wanted
        }
    stored = identity(stored)
    if stored is None:
        return False
    if field.endswith("_date") and isinstance(sent, str):
        # Plane may store a date as a date-time, so only the day is compared.
        return str(stored)[:10] == sent[:10]
    if isinstance(sent, str) and is_uuid(sent):
        return is_uuid(str(stored)) and canonical(str(stored)) == canonical(sent)
    if isinstance(sent, str):
        return str(stored).strip() == sent.strip()
    return stored == sent


def unconfirmed(stored: Any, sent: Mapping[str, Any], target: str | None = None) -> list[str]:
    """Name the sent fields a stored object does not prove; an absent field proves nothing.

    With ``target`` the object must also carry that id, otherwise nothing in it counts.
    """
    if not isinstance(stored, dict):
        return ["id", *sent] if target else list(sent)
    if target:
        found = str(stored.get("id"))
        if not is_uuid(found) or canonical(found) != canonical(target):
            return ["id", *sent]
    return [f for f, value in sent.items() if f not in stored or not same(f, stored[f], value)]


async def read_back(
    call: Call,
    tool: str,
    retrieve: dict,
    response: Any,
    sent: Mapping[str, Any],
    target: str | None = None,
) -> tuple[Any, list[str]]:
    """Return the object that decides a write, and the sent fields it does not confirm.

    The response decides when it holds every sent field. Otherwise one retrieve does, and the
    object it returned is handed back so that the caller has no reason to read it again.
    """
    if isinstance(response, dict) and not unconfirmed(response, sent, target):
        return response, []
    stored = await call(tool, {"action": "retrieve", **retrieve})
    return stored, unconfirmed(stored, sent, target)


async def with_identity(call: Call, ids: dict, comment: dict) -> dict:
    """Return a comment with its external identity, reading it when the object leaves it out.

    Hosted create responses and list rows carry no ``external_source`` or ``external_id``; only
    a retrieve of one comment does.
    """
    if "external_source" in comment:
        return comment
    return await call(
        "workitem_comment", {"action": "retrieve", **ids, "comment_id": comment["id"]}
    )


async def settled_write(
    call: Call, write: dict, ids: dict, old: dict[str, Any], new: dict[str, Any]
) -> Any:
    """Send one state, label, assignee or parent write and settle an uncertain outcome itself.

    After an uncertain failure the field is read again through the shared rate budget. A stored
    new value counts as success and the object that was read is returned, so it serves as the
    read-back. Only a stored old value allows the write to be sent once more. Any other result,
    or a failed read, raises the original uncertain error.
    """
    try:
        return await call("workitem", write)
    except Exception as error:
        if not settles(error):
            raise
        try:
            stored = await call(
                "workitem", {"action": "retrieve", **ids, "fields": ",".join(["id", *new])}
            )
        except Exception:
            raise error from None
        if not unconfirmed(stored, new):
            return stored
        if unconfirmed(stored, old):
            raise error from None
    return await call("workitem", write)
