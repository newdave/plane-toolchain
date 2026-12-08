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


class RateLimited(StatusError):
    """The hosted server reported HTTP 429 inside a tool result."""


class ServerError(StatusError):
    """The hosted server reported an HTTP 5xx status inside a tool result."""


_TOOL_STATUS = re.compile(r"\s*HTTP (\d{3})\b")


def _tool_status(result) -> int | None:
    """The status a hosted tool error starts with, in its ``HTTP 403: Forbidden`` form."""
    for block in getattr(result, "content", None) or []:
        if block.type == "text":
            found = _TOOL_STATUS.match(block.text)
            if found:
                return int(found[1])
    return None


def decode(result, *, page_write=False) -> Any:
    """Unwrap FastMCP union results without mistaking an API error for data."""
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
            raise RateLimited(status)
        if status is not None and 500 <= status <= 599:
            raise ServerError(status)
        raise ToolError("Plane MCP tool failed; remote outcome must be checked")
    data = result.structured_content
    if data is None:
        blocks = [block.text for block in result.content if block.type == "text"]
        if len(blocks) != 1:
            raise ToolError("Unexpected MCP result")
        data = json.loads(blocks[0])
    elif isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    if not isinstance(data, (dict, list)) and data is not None:
        raise ToolError("Unexpected MCP result")
    return data


def configuration(env: Mapping[str, str] | None = None) -> Settings:
    """Validate connection values without exposing credentials."""
    settings = Settings.from_env(os.environ if env is None else env)
    return settings


async def refuse_redirect(response: httpx2.Response) -> None:
    """Fail a redirect instead of returning it: the request carried the bearer key, and a
    redirect could only send the next one somewhere the configured URL does not name."""
    if response.is_redirect:
        raise ToolError("Plane MCP endpoint answered with a redirect; check PLANE_MCP_URL")


@asynccontextmanager
async def connection(env: Mapping[str, str] | None = None):
    """Yield an MCP tool caller; never log transport bodies or authentication."""
    env = os.environ if env is None else env
    # Use the validated settings: an unset PLANE_MCP_URL means the Plane Cloud endpoint.
    settings = configuration(env)
    headers = {
        "Authorization": "Bearer " + settings.key,
        "x-workspace-slug": settings.workspace,
    }
    async with (
        httpx2.AsyncClient(
            headers=headers,
            timeout=60,
            follow_redirects=False,
            event_hooks={"response": [refuse_redirect]},
        ) as http,
        streamable_http_client(
            settings.url, http_client=http, max_sse_event_size=MAX_SSE_EVENT_SIZE
        ) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        listing = await session.list_tools()
        names = {tool.name for tool in listing.tools}

        async def call(name: str, arguments: dict) -> Any:
            if name == "tools/list" and not arguments:
                return listing.model_dump(mode="json", by_alias=True, exclude_none=True)
            if name not in names:
                raise ToolError("Required MCP tool unavailable")
            result = await session.call_tool(name, arguments)
            return decode(
                result,
                page_write=name == "page" and arguments.get("action") in {"create", "update"},
            )

        yield paced(call, interval=pacing_interval(env))
