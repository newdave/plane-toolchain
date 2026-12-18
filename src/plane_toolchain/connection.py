"""Bounded hosted MCP transport shared by task tooling and Actions."""

import asyncio
import json
import os
import re
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from plane_toolchain.rate_budget import RateBudget, budget_size, state_path
from plane_toolchain.settings import Settings

# Hosted `page retrieve` returns the body in several encodings; a long Page passes the SDK's
# 1 MiB default for one SSE event. Keep a bound so a runaway response cannot exhaust memory.
MAX_SSE_EVENT_SIZE = 16 * 1024 * 1024


async def paginated(call, name: str, arguments: dict) -> list[dict]:
    """Follow explicit MCP cursors, rejecting incomplete or repeated pagination.

    Raises ValueError on a repeated or missing cursor and after 100 pages.
    """
    rows = []
    seen = set()
    cursor = ""
    for _ in range(100):
        data = await call(name, dict(arguments, cursor=cursor, per_page=100))
        if isinstance(data, list):
            return rows + data
        rows.extend(data["results"])
        if not data.get("next_page_results"):
            return rows
        cursor = data.get("next_cursor")
        if not cursor or cursor in seen:
            raise ValueError("Invalid MCP pagination")
        seen.add(cursor)
    raise ValueError("MCP pagination limit reached")


PACING_SECONDS = 1.0
PACING_VARIABLE = "PLANE_MCP_PACING_SECONDS"


def pacing_interval(env: Mapping[str, str]) -> float:
    """The spacing between tool starts: one second unless a test lowers it.

    ``PLANE_MCP_PACING_SECONDS`` exists so the stdio tests do not wait out the real spacing. No
    launcher or configuration file sets it. It can only shorten the wait, within zero to one
    second; any other value, including one that is not a number, keeps the default.
    """
    try:
        value = float(env.get(PACING_VARIABLE, PACING_SECONDS))
    except ValueError:
        return PACING_SECONDS
    return value if 0.0 <= value <= PACING_SECONDS else PACING_SECONDS


def paced(call, *, clock=time.monotonic, sleep=asyncio.sleep, interval=PACING_SECONDS):
    """Space tool starts by ``interval`` seconds (one by default) without retrying uncertain writes.

    Tools may make multiple API requests. Leave capacity for their pagination and
    other clients sharing the key; do not change the server's rate limit.
    """
    lock = asyncio.Lock()
    next_start = 0.0

    async def wrapped(name, arguments):
        nonlocal next_start
        async with lock:
            delay = next_start - clock()
            if delay > 0:
                await sleep(delay)
            next_start = clock() + interval
            return await call(name, arguments)

    return wrapped


class ToolError(ValueError):
    """The code's own MCP tool failure; its message is fixed text, safe to print."""


class PendingWriteError(Exception):
    """A failed write that hands the caller's own unsent text back.

    This is deliberately not a ``ToolError``: that class promises a fixed message, while this one
    carries user-supplied Markdown so the caller can retry without retyping it.
    """

    def __init__(self, reason: str, pending: str):
        super().__init__(reason)
        self.reason = reason
        self.pending = pending

    def __str__(self) -> str:
        return self.reason + "\nPending Markdown:\n" + self.pending


PAGE_DOCUMENT_REFUSED = "HTTP 403: Forbidden: Failed to update page document"


class PageWriteError(ToolError):
    """A known Page refusal whose fixed message contains no remote values."""


FORBIDDEN = "HTTP 403: Forbidden"
ACCESS_REFUSED = (
    "Plane refused access (HTTP 403): check PLANE_PROJECT and that the API key can see that project"
)


UNREADABLE_BEFORE_DELETE = (
    "Plane delete not sent: the object could not be read first (HTTP 403 or 404), so a later "
    "refusal could not prove the delete; nothing was changed on the remote"
)


class AccessError(ToolError):
    """Plane refused access; the fixed message contains no remote values."""


class StatusError(ToolError):
    """A hosted tool error whose text began with an HTTP status; the message stays fixed.

    The status is kept as an attribute so retry logic can act on it without the remote text.
    """

    status: int

    def __init__(self, status: int):
        super().__init__(f"Plane MCP tool failed (HTTP {status}); remote outcome must be checked")
        self.status = status


class ClientRefused(StatusError):
    """The hosted server definitely refused the request with an HTTP 4xx status.

    A 4xx answer means the request was rejected before it changed anything, so unlike an
    unclassified failure its message says that nothing changed. It stays fixed text.
    """

    def __init__(self, status: int, *, feature_disabled: bool = False):
        reason = ": this feature is not enabled for the project" if feature_disabled else ""
        ToolError.__init__(
            self,
            f"Plane refused the request (HTTP {status}){reason}; nothing was changed on the remote",
        )
        self.status = status


RATE_LIMITED = (
    "Plane rate limit exceeded (HTTP 429): {wait} before retrying; a read can be repeated, "
    "but check the remote state before repeating a write"
)
RETRY_AFTER_LIMIT = 3600


def retry_seconds(value: str | None) -> int | None:
    """A delay in whole seconds, capped at an hour; an HTTP-date or other text gives None."""
    if value is None or not re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return None
    return min(int(value), RETRY_AFTER_LIMIT)


class RateLimited(StatusError):
    """Plane reported HTTP 429, in a tool result or as the endpoint's own response.

    The message is fixed text with at most the parsed number of seconds, never remote text.
    ``retry_after`` keeps that number, or None when Plane did not give one.
    """

    def __init__(self, retry_after: int | None = None):
        wait = "wait" if retry_after is None else f"wait {retry_after} seconds"
        ToolError.__init__(self, RATE_LIMITED.format(wait=wait))
        self.status = 429
        self.retry_after = retry_after


class ServerError(StatusError):
    """The hosted server reported an HTTP 5xx status inside a tool result."""


_TOOL_STATUS = re.compile(r"\s*(?:Error calling tool '[\w.-]{1,64}':\s*)?HTTP (\d{3})\b")


def _tool_status(result) -> int | None:
    """The status a hosted tool error starts with, in its ``HTTP 403: Forbidden`` form."""
    for block in getattr(result, "content", None) or []:
        if block.type == "text":
            found = _TOOL_STATUS.match(block.text)
            if found:
                return int(found[1])
    return None


_FEATURE_DISABLED = re.compile(r"is not enabled for this project", re.I)


def _feature_disabled(result) -> bool:
    """Whether the hosted text names a project feature that is switched off."""
    return any(
        block.type == "text" and _FEATURE_DISABLED.search(block.text)
        for block in getattr(result, "content", None) or []
    )


_TEXT_RETRY = re.compile(r"retry-after\W+([0-9]+)|available in ([0-9]+) seconds?", re.I)


def _text_retry_after(result) -> int | None:
    """The wait a hosted 429 text names, as Retry-After or Plane's throttle wording."""
    for block in getattr(result, "content", None) or []:
        if block.type == "text" and (found := _TEXT_RETRY.search(block.text)):
            return retry_seconds(found[1] or found[2])
    return None


# A timeout (408) or too early (425) answer does not prove the request was not processed.
AMBIGUOUS_CLIENT_STATUSES = frozenset({408, 425})


def decode(result, *, page_write=False, delete=False) -> Any:
    """Unwrap FastMCP union results without mistaking an API error for data.

    ``delete`` marks a delete action: Plane answers a successful delete with an empty body,
    which is then a success carrying no data (None) rather than an unexpected result.
    """
    if result.is_error:
        if page_write and any(
            block.type == "text" and PAGE_DOCUMENT_REFUSED in block.text for block in result.content
        ):
            raise PageWriteError(PAGE_DOCUMENT_REFUSED)
        if any(
            block.type == "text" and FORBIDDEN in block.text
            for block in getattr(result, "content", None) or []
        ):
            raise AccessError(ACCESS_REFUSED)
        status = _tool_status(result)
        if status == 429:
            raise RateLimited(_text_retry_after(result))
        if status is not None and 500 <= status <= 599:
            raise ServerError(status)
        if status is not None and 400 <= status <= 499 and status not in AMBIGUOUS_CLIENT_STATUSES:
            raise ClientRefused(status, feature_disabled=_feature_disabled(result))
        raise ToolError("Plane MCP tool failed; remote outcome must be checked")
    data = result.structured_content
    if data is None:
        if delete and not result.content:
            return None
        blocks = [block.text for block in result.content if block.type == "text"]
        if len(blocks) != 1:
            raise ToolError("Unexpected MCP result")
        data = json.loads(blocks[0])
    elif isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    if not isinstance(data, (dict, list)) and data is not None:
        raise ToolError("Unexpected MCP result")
    return data


# The hosted server pages in two styles and names some row fields differently from the facade.
# These helpers translate at the one transport seam, so every reader keeps the shapes it was
# written for: `results` rows, `next_page_results`, `next_cursor`, and the `state`, `labels`,
# `assignees` and `project` field names. Both the older and the newer hosted shapes are accepted.
FIELD_NAMES = {
    "state": "state_id",
    "labels": "label_ids",
    "assignees": "assignee_ids",
    "project": "project_id",
}
OFFSET_PREFIX = "offset:"


def hosted_field_names(fields: str) -> str:
    """Name each requested field the way the hosted server does."""
    return ",".join(FIELD_NAMES.get(name, name) for name in (p.strip() for p in fields.split(",")))


def hosted_arguments(arguments: dict) -> dict:
    """Translate one request: hosted field names, and a paging cursor into its offset form.

    An empty cursor is a first page, and some tools take no cursor at all, so it is left out.
    A cursor written as `offset:N` is the offset style: it goes to the server as `offset`.
    """
    sent = dict(arguments)
    if isinstance(sent.get("fields"), str):
        sent["fields"] = hosted_field_names(sent["fields"])
    cursor = sent.get("cursor")
    if cursor == "":
        del sent["cursor"]
    elif isinstance(cursor, str) and cursor.startswith(OFFSET_PREFIX):
        offset = cursor[len(OFFSET_PREFIX) :]
        if not offset.isdigit():
            raise ToolError("Invalid MCP pagination")
        del sent["cursor"]
        sent["offset"] = int(offset)
    return sent


def legacy_envelope(data: Any) -> Any:
    """Give a hosted `data` page the `results` envelope the readers expect; pass anything else on.

    The offset style carries `next` (the next offset, or null on the last page). The cursor style
    carries `has_more` and `next_cursor`. Both become `next_page_results` and `next_cursor`.
    """
    if not (isinstance(data, dict) and isinstance(data.get("data"), list) and "pagination" in data):
        return data
    page: dict = {"results": data["data"]}
    if "total_count" in data:
        page["total_count"] = data["total_count"]
    if "has_more" in data:
        page["next_page_results"] = bool(data["has_more"])
        page["next_cursor"] = data.get("next_cursor")
    else:
        following = data.get("next")
        page["next_page_results"] = following is not None
        page["next_cursor"] = None if following is None else f"{OFFSET_PREFIX}{following}"
    return page


def legacy_row(row: Any) -> Any:
    """Give a work item row the field names the facade reads, beside the hosted ones.

    The hosted `project_id`, `state_id`, `label_ids` and `assignee_ids` also appear as `project`,
    `state`, `labels` and `assignees`. A key the row already holds, such as an expanded state, is
    never overwritten.
    """
    if not isinstance(row, dict):
        return row
    aliases = {
        old: hosted for old, hosted in FIELD_NAMES.items() if hosted in row and old not in row
    }
    return {**row, **{old: row[hosted] for old, hosted in aliases.items()}} if aliases else row


def legacy_result(tool: str, data: Any) -> Any:
    """Translate one decoded hosted answer to the shapes the readers expect."""
    data = legacy_envelope(data)
    if tool != "workitem":
        return data
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return {**data, "results": [legacy_row(row) for row in data["results"]]}
    return legacy_row(data)


async def refuse_redirect(response: httpx2.Response) -> None:
    """Fail a redirect instead of returning it: the request carried the bearer key, and a
    redirect could only send the next one somewhere the configured URL does not name."""
    if response.is_redirect:
        raise ToolError("Plane MCP endpoint answered with a redirect; check PLANE_MCP_URL")


class Throttle:
    """Notice an HTTP 429 answer to a request the client posted.

    The MCP client turns that status into a generic "Server returned an error response" error,
    so this response hook keeps the status and ``Retry-After`` for ``guard`` to report. The
    standalone event stream uses GET; a 429 there belongs to no request, so it is ignored.
    """

    def __init__(self):
        self.seen = False
        self.retry_after: int | None = None

    async def __call__(self, response: httpx2.Response) -> None:
        if response.status_code == 429 and response.request.method == "POST":
            self.seen = True
            self.retry_after = retry_seconds(response.headers.get("Retry-After"))

    async def guard(self, request):
        """Await one MCP request and raise ``RateLimited`` if Plane throttled it."""
        self.seen = False
        self.retry_after = None
        try:
            return await request
        except MCPError:
            if self.seen:
                raise RateLimited(self.retry_after) from None
            raise


@asynccontextmanager
async def connection(env: Mapping[str, str] | None = None):
    """Yield an MCP tool caller; never log transport bodies or authentication."""
    env = os.environ if env is None else env
    # Use the validated settings: an unset PLANE_MCP_URL means the Plane Cloud endpoint.
    settings = Settings.from_env(env)
    throttle = Throttle()
    budget = RateBudget(state_path(env, settings.workspace), budget_size(env))

    async def counted(request_factory):
        """Wait for the local budget, send one hosted request, and share any 429 with other processes."""
        await budget.acquire()
        try:
            return await throttle.guard(request_factory())
        except RateLimited as limited:
            budget.exhaust(limited.retry_after)
            raise

    headers = {
        "Authorization": "Bearer " + settings.key,
        "x-workspace-slug": settings.workspace,
    }
    async with (
        httpx2.AsyncClient(
            headers=headers,
            timeout=60,
            follow_redirects=False,
            event_hooks={"response": [refuse_redirect, throttle]},
        ) as http,
        streamable_http_client(
            settings.url, http_client=http, max_sse_event_size=MAX_SSE_EVENT_SIZE
        ) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await counted(session.initialize)
        listing = await counted(session.list_tools)
        names = {tool.name for tool in listing.tools}

        async def call(name: str, arguments: dict) -> Any:
            if name == "tools/list" and not arguments:
                return listing.model_dump(mode="json", by_alias=True, exclude_none=True)
            if name not in names:
                raise ToolError("Required MCP tool unavailable")
            sent = hosted_arguments(arguments)
            result = await counted(lambda: session.call_tool(name, sent))
            try:
                return legacy_result(
                    name,
                    decode(
                        result,
                        page_write=name == "page"
                        and arguments.get("action") in {"create", "update"},
                        delete=arguments.get("action") == "delete",
                    ),
                )
            except RateLimited as limited:
                budget.exhaust(limited.retry_after)
                raise

        def retrievable(name: str) -> bool:
            for tool in listing.model_dump(mode="json", by_alias=True, exclude_none=True)["tools"]:
                if tool["name"] == name:
                    action = ((tool.get("inputSchema") or {}).get("properties") or {}).get("action")
                    return "retrieve" in ((action or {}).get("enum") or [])
            return False

        limited = paced(call, interval=pacing_interval(env))

        async def confirming(name: str, arguments: dict) -> Any:
            if arguments.get("action") != "delete" or not retrievable(name):
                result = await limited(name, arguments)
                if arguments.get("action") == "delete" and result is None:
                    return {"deleted": True, "confirmed": False}
                return result
            lookup = {key: value for key, value in arguments.items() if key != "action"}
            # Plane answers 403 for a deleted object, and also for one this key may not read. Only
            # an object read successfully just before the delete lets a later 403 count as proof.
            try:
                await limited(name, {**lookup, "action": "retrieve"})
            except (AccessError, ClientRefused) as refused:
                if isinstance(refused, AccessError) or refused.status in {403, 404}:
                    raise ToolError(UNREADABLE_BEFORE_DELETE) from None
                raise
            result = await limited(name, arguments)
            if result is not None:
                return result
            try:
                await limited(name, {**lookup, "action": "retrieve"})
            except AccessError:
                return {"deleted": True}
            except ClientRefused as refused:
                if refused.status in {403, 404}:
                    return {"deleted": True}
                raise
            raise ToolError(
                "Plane delete not confirmed: the object still exists; check the remote state"
            )

        yield confirming
