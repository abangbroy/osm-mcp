"""TTL cache + per-host rate limiter + combined ``cached()`` decorator.

Respects upstream free-tier limits (Nominatim ~1 req/s, shared Overpass/OSRM
demos). The cache timer and the rate-limiter clock/sleep are injectable so the
behaviour is fully deterministic under test.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from cachetools import TTLCache

from osm_mcp.retry import RetryPolicy, with_retry


def _canonical(obj: Any) -> Any:
    """Recursively rebuild containers so dict key order is canonical.

    Positional order (lists/tuples) is preserved; only mapping key order is
    normalized, so semantically identical kwargs/dict-args share a cache key.
    """
    if isinstance(obj, dict):
        return {k: _canonical(obj[k]) for k in sorted(obj, key=str)}
    if isinstance(obj, (list, tuple)):
        return [_canonical(x) for x in obj]
    return obj


def make_key(func_name: str, args: tuple, kwargs: dict) -> str:
    """Build a deterministic cache key that is invariant to dict-arg order."""
    payload = [func_name, _canonical(list(args)), _canonical(dict(kwargs))]
    return json.dumps(payload, sort_keys=True, default=str)


class TTLCacheWrapper:
    """Async-safe TTL cache backed by :class:`cachetools.TTLCache`.

    Concurrent ``get_or_compute`` calls for the same key compute once
    (single-flight) thanks to a single serialization lock.
    """

    def __init__(
        self, maxsize: int, ttl_seconds: float, *, timer: Callable[[], float] = time.monotonic
    ) -> None:
        self._cache: TTLCache = TTLCache(maxsize=maxsize, ttl=ttl_seconds, timer=timer)
        self._lock = asyncio.Lock()
        self._inflight: dict[str, asyncio.Future] = {}

    async def get_or_compute(self, key: str, compute: Callable[[], Awaitable[Any]]) -> Any:
        """Return the cached value for ``key`` or compute, cache, and return it.

        Concurrent callers for the same key share a single compute (single-flight):
        only the first miss triggers ``compute``; the rest await its result.
        """
        async with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            if key in self._inflight:
                shared_future = self._inflight[key]
                is_owner = False
            else:
                shared_future = asyncio.get_running_loop().create_future()
                self._inflight[key] = shared_future
                is_owner = True

        if not is_owner:
            return await shared_future

        try:
            value = await compute()
            async with self._lock:
                self._cache[key] = value
            shared_future.set_result(value)
            return value
        except BaseException as exc:  # noqa: BLE001 - propagate to awaiters
            shared_future.set_exception(exc)
            raise
        finally:
            async with self._lock:
                self._inflight.pop(key, None)

    def clear(self) -> None:
        self._cache.clear()


class RateLimiter:
    """Per-host minimum-interval gate, safe under asyncio.

    Calls to the same ``host`` are spaced at least ``min_interval_seconds`` apart;
    different hosts are independent (separate locks).
    """

    def __init__(
        self,
        min_interval_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._min_interval = min_interval_seconds
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._guard = asyncio.Lock()
        self._clock = clock
        self._sleep = sleep

    async def acquire(self, host: str) -> None:
        """Block until at least ``min_interval`` has passed since the last call to ``host``."""
        async with self._guard:
            lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = self._clock()
            last = self._last.get(host)
            if last is not None:
                elapsed = now - last
                if elapsed < self._min_interval:
                    await self._sleep(self._min_interval - elapsed)
            self._last[host] = self._clock()


def cached(
    cache: TTLCacheWrapper,
    rate_limiter: RateLimiter | None = None,
    host_of: Callable[[tuple, dict], str | None] | None = None,
) -> Callable[[Callable], Callable]:
    """Decorator combining TTL caching with optional per-host rate limiting.

    ``host_of`` extracts the upstream host from the wrapped call's args/kwargs;
    when it returns ``None`` (or no limiter is supplied) no rate limiting applies.
    """

    def decorator(func: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        func_name = f"{func.__module__}.{func.__qualname__}"

        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            key = make_key(func_name, args, kwargs)

            async def compute() -> Any:
                if rate_limiter is not None and host_of is not None:
                    host = host_of(args, kwargs)
                    if host is not None:
                        await rate_limiter.acquire(host)
                return await func(*args, **kwargs)

            return await cache.get_or_compute(key, compute)

        return wrapper

    return decorator


async def guarded(
    cache: TTLCacheWrapper | None,
    rate_limiter: RateLimiter | None,
    key: str,
    host: str | None,
    fetch: Callable[[], Awaitable[Any]],
    retry: RetryPolicy | None = None,
) -> Any:
    """Cache + per-host rate limiting + optional retry around a single ``fetch``.

    The rate limiter is applied **per attempt**, inside the retry loop — so a
    transient failure that triggers a retry still respects the upstream min
    spacing (e.g. Nominatim <=1 req/s). Cache hits short-circuit before any
    acquire or network call. ``fetch`` is one attempt; ``retry`` wraps it.
    """

    async def attempt() -> Any:
        if rate_limiter is not None and host is not None:
            await rate_limiter.acquire(host)
        return await fetch()

    factory: Callable[[], Awaitable[Any]] = (
        attempt if retry is None else (lambda: with_retry(attempt, retry))
    )

    if cache is not None:
        return await cache.get_or_compute(key, factory)
    return await factory()
