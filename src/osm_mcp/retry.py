"""Bounded retry with exponential backoff for transient upstream failures.

Leaf module (no osm_mcp imports) so clients can depend on it without
cycles. ``UpstreamError`` is the base type raised by all upstream clients;
``with_retry`` retries only on transient members.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

TRANSIENT_STATUS: frozenset[int] = frozenset({408, 429, 502, 503, 504})


class UpstreamError(RuntimeError):
    """Base class for upstream HTTP/parse failures.

    ``transient`` is True for timeouts and retryable HTTP statuses; ``with_retry``
    only retries transient members.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
        timeout: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.timeout = timeout

    @property
    def transient(self) -> bool:
        return self.timeout or (self.status_code in TRANSIENT_STATUS)


def parse_retry_after(headers: Any) -> float | None:
    """Parse a ``Retry-After`` header (integer-seconds form) to seconds.

    HTTP-date form and unparseable values return ``None``. ``headers`` may be a
    mapping (case-insensitive key) or an httpx.Headers.
    """
    value: str | None = None
    if isinstance(headers, dict):
        for key, val in headers.items():
            if str(key).lower() == "retry-after":
                value = val
                break
    else:  # httpx.Headers / Mapping-like with .get
        getter = getattr(headers, "get", None)
        if callable(getter):
            value = getter("retry-after") or getter("Retry-After")
    if value is None:
        return None
    try:
        return float(int(value))
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 8.0


DEFAULT_RETRY = RetryPolicy()


async def with_retry(
    coro_factory: Callable[[], Awaitable[Any]],
    policy: RetryPolicy = DEFAULT_RETRY,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Any:
    """Call ``coro_factory()`` up to ``policy.attempts`` times.

    Retries only on transient :class:`UpstreamError` with exponential backoff
    (``base_delay * 2**(attempt-1)``, capped at ``max_delay``). A ``Retry-After``
    value on the error raises the floor (capped at ``max_delay``). Non-transient
    errors and non-``UpstreamError`` exceptions propagate immediately.
    """
    attempt = 0
    while True:
        try:
            return await coro_factory()
        except UpstreamError as exc:
            attempt += 1
            if not exc.transient or attempt >= policy.attempts:
                raise
            delay = min(policy.max_delay, policy.base_delay * (2 ** (attempt - 1)))
            if exc.retry_after_seconds is not None:
                delay = max(delay, min(exc.retry_after_seconds, policy.max_delay))
            await sleep(delay)
