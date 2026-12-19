"""A local sliding-window budget for hosted calls, shared by processes on one machine.

Plane Cloud allows 60 requests a minute per API key and sends no rate information on success.
This module counts every hosted call in a one-minute window and waits before a call that would
exceed the budget, so Plane has no reason to refuse it. The counter is local: calls from other
machines or clients that share the key are only handled by the existing HTTP 429 reporting.
"""

import asyncio
import hashlib
import json
import os
import sys
import time
from collections.abc import Mapping
from contextvars import ContextVar
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows has no fcntl
    fcntl = None

BUDGET_VARIABLE = "PLANE_RATE_BUDGET"
DEFAULT_BUDGET = 45
MAX_BUDGET = 60
WINDOW_SECONDS = 60.0
LOW_REMAINING = 10


def budget_size(env: Mapping[str, str]) -> int:
    """Calls allowed per minute: 45 unless ``PLANE_RATE_BUDGET`` holds a whole number of 1 to 60."""
    text = env.get(BUDGET_VARIABLE, "").strip()
    if text.isascii() and text.isdigit() and 1 <= int(text) <= MAX_BUDGET:
        return int(text)
    return DEFAULT_BUDGET


def state_path(env: Mapping[str, str], workspace: str) -> Path:
    """The shared state file, keyed by a one-way hash of the workspace and holding no secrets."""
    base = (
        env.get("XDG_CACHE_HOME") or os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    )
    digest = hashlib.sha256(workspace.encode()).hexdigest()[:16]
    return Path(base) / "plane-toolchain" / f"rate-{digest}.json"


class Usage:
    """What one facade request spent, read back by the facade for its ``rate`` note."""

    def __init__(self):
        self.waited = 0.0
        self.used = 0
        self.budget = 0

    def note(self) -> dict | None:
        """The compact note, or None unless a call was delayed or the budget is nearly spent."""
        if not self.budget:
            return None
        if self.waited <= 0 and self.budget - self.used >= LOW_REMAINING:
            return None
        return {"used": self.used, "budget": self.budget, "waited": round(self.waited)}


# The usage of the request being served. Each request has its own object, so that requests which
# overlap never share counters; the connection worker makes the right one current.
USAGE: ContextVar[Usage | None] = ContextVar("plane_rate_usage", default=None)
_warned = False


def _warn(message: str) -> None:
    global _warned
    if not _warned:
        _warned = True
        print(f"plane: {message}", file=sys.stderr)


class RateBudget:
    """Admit hosted calls one at a time, waiting when the window is full or marked exhausted."""

    def __init__(
        self,
        path: Path | None,
        budget: int,
        *,
        clock=time.time,
        sleep=asyncio.sleep,
        usage: Usage | None = None,
        window: float = WINDOW_SECONDS,
    ):
        self.path, self.budget, self.window = path, budget, window
        self.clock, self.sleep, self.usage = clock, sleep, usage
        self.local: dict = {"calls": [], "blocked_until": 0.0}
        if path is not None and fcntl is None:
            _warn("file locking is unavailable here; the rate budget counts this process only")
            self.path = None

    def _locked(self, change):
        """Run ``change(state)`` on the shared state under an exclusive file lock."""
        if self.path is None:
            return change(self.local)
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            _warn("the rate budget file is unusable; the rate budget counts this process only")
            self.path = None
            return change(self.local)
        with os.fdopen(fd, "r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                state = json.loads(handle.read() or "{}")
                calls = [float(t) for t in state["calls"]]
                blocked = float(state["blocked_until"])
            except (ValueError, KeyError, TypeError):
                calls, blocked = [], 0.0
            state = {"calls": calls, "blocked_until": blocked}
            result = change(state)
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(state))
            return result

    def _admit(self, state: dict):
        """Record one call if allowed now; otherwise return the seconds to wait."""
        now = self.clock()
        state["calls"] = [t for t in state["calls"] if t > now - self.window and t <= now]
        if state["blocked_until"] > now:
            return state["blocked_until"] - now
        if len(state["calls"]) >= self.budget:
            return state["calls"][0] + self.window - now
        state["calls"].append(now)
        return len(state["calls"]), now

    async def acquire(self) -> float:
        """Wait until the window allows one more call, count it and return its start time."""
        waited = 0.0
        while True:
            outcome = self._locked(self._admit)
            if isinstance(outcome, tuple):
                break
            delay = max(outcome, 0.01)
            await self.sleep(delay)
            waited += delay
        usage = self.usage if self.usage is not None else USAGE.get()
        if usage is not None:
            usage.waited += waited
            usage.used = outcome[0]
            usage.budget = self.budget
        return outcome[1]

    def exhaust(self, seconds: int | None) -> None:
        """Make every local process wait until Plane's ``Retry-After`` has passed."""
        if not seconds:
            return

        def mark(state):
            state["blocked_until"] = max(state["blocked_until"], self.clock() + seconds)

        self._locked(mark)
