"""Rate-limited Plane API clients. Keys are sent as X-API-Key and never surfaced."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from urllib.parse import urlsplit

import httpx2

PER_PAGE = 100
MAX_PAGES = 1000
MAX_RETRIES = 5
BACKOFF_BASE = 1.0
BACKOFF_CAP = 30.0
MAX_WAIT = 300.0
# Adaptive pacing: start at the target rate, halve on each 429, recover a little on
# each success. 429s get a larger retry budget than other failures.
MIN_RPM = 10.0
RECOVER_STEP = 0.02  # fraction of the gap to target regained per success
MAX_429_RETRIES = 12
# Cloudflare in front of Plane Cloud rejects (403) bodies containing system paths such
# as "/etc/" or "../". The same text as HTML entities renders identically in Plane.
_WAF_PATTERNS = (("/etc/", "&#47;etc&#47;"), ("../", "..&#47;"))


def waf_safe(html: str) -> str:
    for raw, safe in _WAF_PATTERNS:
        html = html.replace(raw, safe)
    return html


def _waf_json(body):
    if isinstance(body, dict):
        return {
            k: waf_safe(v) if k.endswith("_html") and isinstance(v, str) else v
            for k, v in body.items()
        }
    return body


# Errors raised before any request bytes are sent: safe to retry for writes.
_PRE_SEND = (httpx2.ConnectError, httpx2.ConnectTimeout)


class ApiError(RuntimeError):
    """Request failed. Never carries credentials. `body` is for debugging only: it is
    never part of the message and callers must not print or persist it."""

    def __init__(
        self,
        message: str = "",
        *,
        status: int | None = None,
        body: str | None = None,
        blocked: bool = False,
    ):
        super().__init__(message)
        self.status = status
        self.body = body
        # True when the edge firewall (an HTML 403 page) refused the request content,
        # as opposed to Plane refusing the credentials (a JSON 403).
        self.blocked = blocked


class Limiter:
    """Paces one key: an adaptive rpm (halves on 429, recovers toward the target on
    success) plus server-reported remaining/reset."""

    def __init__(
        self,
        rpm: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        wall: Callable[[], float] = time.time,
    ):
        self.target = float(rpm)
        self.rpm = float(rpm)
        self.clock, self.sleep, self.wall = clock, sleep, wall
        self._next = 0.0  # monotonic time before which no request may start

    @property
    def interval(self) -> float:
        return 60.0 / self.rpm

    def throttled(self) -> None:
        self.rpm = max(MIN_RPM, self.rpm / 2)

    def succeeded(self) -> None:
        if self.rpm < self.target:
            self.rpm = min(self.target, self.rpm + (self.target - self.rpm) * RECOVER_STEP + 1)

    def wait_time(self) -> float:
        return max(0.0, self._next - self.clock())

    def acquire(self) -> None:
        delay = self.wait_time()
        if delay > 0:
            self.sleep(delay)
        self._next = max(self._next, self.clock()) + self.interval

    def block_for(self, seconds: float) -> None:
        if not math.isfinite(seconds) or seconds > MAX_WAIT:
            raise ApiError(f"server-requested wait refused (over {MAX_WAIT:.0f}s or invalid)")
        self._next = max(self._next, self.clock() + max(0.0, seconds))

    def observe(self, headers) -> None:
        """Header-driven pacing: when the budget is spent, wait for the reset time."""
        try:
            remaining = int(headers.get("x-ratelimit-remaining"))
            reset = float(headers.get("x-ratelimit-reset"))
        except (TypeError, ValueError):
            return
        wait = reset - self.wall()
        if remaining <= 0 and math.isfinite(wait):
            # Never raise here: the response may be a 2xx whose write already applied. An
            # unreasonable wait is clamped and taken by the next acquire.
            self.block_for(min(wait, MAX_WAIT))


class ReadClient:
    """GET-only client. It has no write methods, so writes cannot be attempted."""

    def __init__(
        self,
        base_url: str,
        workspace: str,
        keys: Sequence[str],
        rpm: float = 60,
        *,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        wall: Callable[[], float] = time.time,
    ):
        if urlsplit(base_url).scheme != "https":
            raise ValueError("base_url must be https")
        keys = [k for k in keys if k]
        if not keys:
            raise ValueError("at least one API key is required")
        self.base_url = base_url.rstrip("/")
        self.workspace = workspace
        self._keys = keys
        self._limiters = [Limiter(rpm, clock, sleep, wall) for _ in keys]
        self._last = -1
        self._sleep = sleep
        self._http = httpx2.Client(transport=transport, timeout=30.0, follow_redirects=False)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(base_url={self.base_url!r}, "
            f"workspace={self.workspace!r}, keys={len(self._keys)})"
        )

    def _url(self, path: str) -> str:
        if path.startswith("/"):
            return f"{self.base_url}{path}"
        return f"{self.base_url}/api/v1/workspaces/{self.workspace}/{path}"

    def _pick(self) -> int:
        n = len(self._keys)
        order = [(self._last + 1 + i) % n for i in range(n)]
        best = min(order, key=lambda i: self._limiters[i].wait_time())
        self._last = best
        return best

    def _backoff(self, attempt: int) -> float:
        return min(BACKOFF_CAP, BACKOFF_BASE * 2**attempt)

    def _request(self, method: str, url: str, *, retry_5xx: bool, auth: bool = True, **kw):
        label = f"{method} {urlsplit(url).path}"
        attempt = throttles = 0
        while True:
            idx = self._pick()
            limiter = self._limiters[idx]
            limiter.acquire()
            headers = {"X-API-Key": self._keys[idx]} if auth else {}
            last = attempt == MAX_RETRIES
            try:
                resp = self._http.request(method, url, headers=headers, **kw)
            except _PRE_SEND as exc:
                if last:
                    raise ApiError(f"{label} failed: {type(exc).__name__}") from None
                self._sleep(self._backoff(attempt))
                attempt += 1
                continue
            except httpx2.TransportError as exc:
                if not retry_5xx or last:
                    raise ApiError(f"{label} failed: {type(exc).__name__}") from None
                self._sleep(self._backoff(attempt))
                attempt += 1
                continue
            limiter.observe(resp.headers)
            if resp.status_code == 429:
                limiter.throttled()
                if throttles >= MAX_429_RETRIES:
                    raise ApiError(f"{label} rate limited (429)", status=429)
                try:
                    wait = float(resp.headers.get("retry-after"))
                except (TypeError, ValueError):
                    wait = self._backoff(throttles)
                limiter.block_for(wait)
                throttles += 1
                continue
            if resp.status_code >= 500 and retry_5xx and not last:
                self._sleep(self._backoff(attempt))
                attempt += 1
                continue
            if 300 <= resp.status_code < 400:
                raise ApiError(
                    f"{label} redirect refused ({resp.status_code})", status=resp.status_code
                )
            if resp.status_code >= 400:
                blocked = resp.status_code == 403 and "text/html" in resp.headers.get(
                    "content-type", ""
                )
                why = " blocked by firewall" if blocked else ""
                raise ApiError(
                    f"{label} failed ({resp.status_code}){why}",
                    status=resp.status_code,
                    body=resp.text[:200],
                    blocked=blocked,
                )
            limiter.succeeded()
            return resp
        raise ApiError(f"{label} failed")  # pragma: no cover

    def get(self, path: str, params: dict | None = None):
        return self._request("GET", self._url(path), retry_5xx=True, params=params).json()

    def get_all(self, path: str, params: dict | None = None) -> list:
        """All results of a list endpoint, following cursor pagination."""
        query = {**(params or {}), "per_page": PER_PAGE}
        # The default ordering is not unique for bulk-imported rows, so pages overlap and
        # skip rows. Work items have a unique sequence id: page by it.
        if path.rstrip("/").endswith("work-items"):
            query.setdefault("order_by", "sequence_id")
        out: list = []
        ids: set = set()
        seen: set[str] = set()
        for _ in range(MAX_PAGES):
            data = self.get(path, query)
            if isinstance(data, list):
                return data
            for row in data.get("results", []):
                rid = row.get("id") if isinstance(row, dict) else None
                if rid is not None and rid in ids:
                    raise ApiError(f"GET {path}: unstable pagination (row repeated), aborting")
                ids.add(rid)
                out.append(row)
            cursor = data.get("next_cursor")
            if not data.get("next_page_results") or not cursor:
                return out
            if cursor in seen:
                raise ApiError(f"GET {path}: repeated cursor, aborting")
            seen.add(cursor)
            query["cursor"] = cursor
        raise ApiError(f"GET {path}: more than {MAX_PAGES} pages, aborting")

    def download(self, url: str) -> bytes:
        """Fetch an absolute https URL. The key is sent only to this client's own host."""
        parts = urlsplit(url)
        if parts.scheme != "https":
            raise ApiError("download URL must be https")
        own = urlsplit(self.base_url).netloc == parts.netloc
        return self._request("GET", url, retry_5xx=True, auth=own).content


def _body(resp):
    """Decoded JSON, or None for an empty body (HTTP 204 from archive routes)."""
    return resp.json() if resp.content else None


class WriteClient(ReadClient):
    def post(self, path: str, json=None):
        return _body(self._request("POST", self._url(path), retry_5xx=False, json=_waf_json(json)))

    def put(self, path: str, json=None):
        return _body(self._request("PUT", self._url(path), retry_5xx=False, json=_waf_json(json)))

    def patch(self, path: str, json=None):
        return _body(self._request("PATCH", self._url(path), retry_5xx=False, json=_waf_json(json)))

    def delete(self, path: str) -> None:
        self._request("DELETE", self._url(path), retry_5xx=False)


ApiClient = WriteClient
