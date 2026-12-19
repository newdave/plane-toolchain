"""A single task owns the hosted transport across concurrent facade requests."""

import asyncio
import sys
from contextlib import AsyncExitStack, suppress

from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import ReadbackError
from plane_toolchain.connection import (
    AccessError,
    ClientRefused,
    EndpointRefused,
    RateLimited,
    ToolError,
    connection,
    write_sent,
)
from plane_toolchain.lifecycle import ConflictError
from plane_toolchain.rate_budget import USAGE
from plane_toolchain.settings import Settings

DISABLED = "Plane integration disabled"
FAILED = "Plane MCP request failed; remote outcome must be checked"
NOT_SENT = "Plane MCP session ended before this request was sent; nothing changed, so repeat it"
# Refusals that come from the code's own checks or from a settled answer, not from the transport,
# leave the connection healthy, so the next request reuses it and skips initialize and pacing.
# A rate limit is kept too: reconnecting would spend more requests against the same limit.
# An access refusal is Plane's answer about one object, and every call is checked again, so a new
# connection would not pick up changed permissions any sooner. The exception is an HTTP 403 from
# the endpoint itself (EndpointRefused), which ends the connection like any transport failure.
KEEP_OPEN = (UsageError, ConflictError, ReadbackError, RateLimited, ClientRefused, AccessError)


def cause_names(error):
    """Name the exception classes behind a cancelled worker; never include their messages."""
    if error is None:
        return ""
    if isinstance(error, BaseExceptionGroup):
        names = [cause_names(inner) for inner in error.exceptions]
        return ", ".join(dict.fromkeys(name for name in names if name))
    return type(error).__name__


class PersistentSession:
    """Serialize operations, reconnect on the next request, and never replay an operation.

    The MCP transport uses AnyIO cancellation scopes. Its context must be opened and
    closed by the same task, including after a request fails or its caller cancels.
    """

    def __init__(self, environment, *, connect=connection):
        self.environment = environment
        self.connect = connect
        self.queue = asyncio.Queue()
        self.worker = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        if self.worker is not None:
            self.worker.cancel()
            with suppress(asyncio.CancelledError):
                await self.worker

    async def run(self, operation, env=None):
        """Queue an operation; pass ``env`` to reuse a configuration the caller already read."""
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self._work())
        future = asyncio.get_running_loop().create_future()
        await self.queue.put((operation, future, env, USAGE.get()))
        return await future

    async def _work(self):
        current = None
        sent = False
        settings = None
        call = None
        try:
            async with AsyncExitStack() as stack:
                while True:
                    operation, future, given, usage = await self.queue.get()
                    USAGE.set(usage)
                    current = future
                    sent = False
                    write_sent.set(False)
                    if future.cancelled():
                        continue
                    try:
                        env = given if given is not None else self.environment()
                        if env.get("PLANE_ENABLED") != "true":
                            raise ToolError(DISABLED)
                        configured = Settings.from_env(env)
                        if configured != settings:
                            await stack.aclose()
                            # A refused handshake must not leave the closed call looking current.
                            settings = None
                            call = await stack.enter_async_context(self.connect(env))
                            settings = configured
                        sent = True
                        result = await operation(call, configured.project)
                    except Exception as error:
                        # Close after a transport failure or an uncertain outcome, so a broken
                        # connection is never reused. A settled refusal keeps it; a changed
                        # configuration still reconnects through the settings comparison.
                        if isinstance(error, EndpointRefused) or not isinstance(error, KEEP_OPEN):
                            with suppress(Exception):
                                await stack.aclose()
                            settings = None
                        if not future.done():
                            future.set_exception(error)
                    else:
                        if not future.done():
                            future.set_result(result)
        finally:
            # A transport task group can cancel its owner. Report an uncertain outcome
            # without retrying the active operation or stranding queued callers.
            if current is not None and not current.done():
                # Only class names are added, never message text, which may echo remote content.
                names = cause_names(sys.exc_info()[1])
                suffix = f" (cause: {names})" if names else ""
                current.set_exception(ToolError((FAILED if sent else NOT_SENT) + suffix))
            while not self.queue.empty():
                _, future, *_ = self.queue.get_nowait()
                if not future.done():
                    future.set_exception(ToolError(NOT_SENT))
