"""A single task owns the hosted transport across concurrent facade requests."""

import asyncio
from contextlib import AsyncExitStack, suppress

from plane_toolchain.connection import ToolError, connection
from plane_toolchain.settings import Settings

DISABLED = "Plane integration disabled"
FAILED = "Plane MCP request failed; remote outcome must be checked"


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

    async def run(self, operation):
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self._work())
        future = asyncio.get_running_loop().create_future()
        await self.queue.put((operation, future))
        return await future

    async def _work(self):
        current = None
        settings = None
        call = None
        try:
            async with AsyncExitStack() as stack:
                while True:
                    operation, future = await self.queue.get()
                    current = future
                    if future.cancelled():
                        continue
                    try:
                        env = self.environment()
                        if env.get("PLANE_ENABLED") != "true":
                            raise ToolError(DISABLED)
                        configured = Settings.from_env(env)
                        if configured != settings:
                            await stack.aclose()
                            call = await stack.enter_async_context(self.connect(env))
                            settings = configured
                        result = await operation(call, configured.project)
                    except Exception as error:
                        # Close even on a semantic refusal, so a changed configuration or
                        # broken connection can never be reused by the next operation.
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
            waiting = [current] if current is not None else []
            while not self.queue.empty():
                _, future = self.queue.get_nowait()
                waiting.append(future)
            for future in waiting:
                if not future.done():
                    future.set_exception(ToolError(FAILED))
