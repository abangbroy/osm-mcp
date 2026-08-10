"""Tests for cache.py — TTL cache + per-host rate limiter.

Deterministic: the cache timer and rate-limiter clock/sleep are injected so no
real time elapses.
"""

from __future__ import annotations

import asyncio

import pytest

from osm_mcp.cache import (
    RateLimiter,
    TTLCacheWrapper,
    cached,
    make_key,
)

# --- make_key --------------------------------------------------------------


def test_make_key_ignores_dict_arg_order() -> None:
    k1 = make_key("fn", ({"a": 1, "b": 2},), {})
    k2 = make_key("fn", ({"b": 2, "a": 1},), {})
    assert k1 == k2


def test_make_key_ignores_kwarg_order() -> None:
    k1 = make_key("fn", (), {"x": 1, "y": 2})
    k2 = make_key("fn", (), {"y": 2, "x": 1})
    assert k1 == k2


def test_make_key_distinguishes_values() -> None:
    assert make_key("fn", (1,), {}) != make_key("fn", (2,), {})


def test_make_key_includes_function_name() -> None:
    assert make_key("fnA", (1,), {}) != make_key("fnB", (1,), {})


# --- TTLCacheWrapper -------------------------------------------------------


async def test_cache_miss_then_hit() -> None:
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        return 42

    first = await cache.get_or_compute("k", compute)
    second = await cache.get_or_compute("k", compute)
    assert first == 42 and second == 42
    assert calls == 1  # compute ran once


async def test_cache_ttl_expiry_triggers_recompute() -> None:
    t = [0.0]
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=5.0, timer=lambda: t[0])
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_compute("k", compute) == 1
    t[0] = 3.0  # within TTL
    assert await cache.get_or_compute("k", compute) == 1
    t[0] = 6.0  # past TTL
    assert await cache.get_or_compute("k", compute) == 2
    assert calls == 2


async def test_cache_isolates_keys() -> None:
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)

    async def comp_a() -> str:
        return "A"

    async def comp_b() -> str:
        return "B"

    assert await cache.get_or_compute("a", comp_a) == "A"
    assert await cache.get_or_compute("b", comp_b) == "B"


async def test_cache_clear_forces_recompute() -> None:
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_compute("k", compute) == 1
    cache.clear()
    assert await cache.get_or_compute("k", compute) == 2


async def test_cache_concurrent_single_flight() -> None:
    # Concurrent get_or_compute for the same key computes once.
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return 7

    results = await asyncio.gather(
        cache.get_or_compute("k", compute),
        cache.get_or_compute("k", compute),
    )
    assert results == [7, 7]
    assert calls == 1


async def test_cache_compute_failure_propagates_and_clears_inflight() -> None:
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)

    async def boom() -> int:
        raise RuntimeError("upstream down")

    with pytest.raises(RuntimeError, match="upstream down"):
        await cache.get_or_compute("k", boom)

    # In-flight entry must be cleared so a later call retries (not stuck awaiting a dead future).
    async def ok() -> int:
        return 9

    assert await cache.get_or_compute("k", ok) == 9


async def test_cache_concurrent_failure_shares_exception() -> None:
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)

    async def boom() -> int:
        await asyncio.sleep(0)
        raise ValueError("nope")

    results = await asyncio.gather(
        cache.get_or_compute("k", boom),
        cache.get_or_compute("k", boom),
        return_exceptions=True,
    )
    assert all(isinstance(r, ValueError) for r in results)


# --- RateLimiter -----------------------------------------------------------


async def test_rate_limiter_first_call_no_wait() -> None:
    t = [100.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    rl = RateLimiter(min_interval_seconds=1.0, clock=lambda: t[0], sleep=fake_sleep)
    await rl.acquire("host.example")
    assert slept == []


async def test_rate_limiter_second_call_within_interval_waits() -> None:
    t = [100.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    rl = RateLimiter(min_interval_seconds=1.0, clock=lambda: t[0], sleep=fake_sleep)
    await rl.acquire("host.example")
    t[0] = 100.4  # 0.4s later, within 1.0s interval
    await rl.acquire("host.example")
    assert slept == [pytest.approx(0.6)]


async def test_rate_limiter_after_interval_no_wait() -> None:
    t = [100.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    rl = RateLimiter(min_interval_seconds=1.0, clock=lambda: t[0], sleep=fake_sleep)
    await rl.acquire("host.example")
    t[0] = 101.5  # past interval
    await rl.acquire("host.example")
    assert slept == []


async def test_rate_limiter_hosts_are_independent() -> None:
    t = [100.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    rl = RateLimiter(min_interval_seconds=1.0, clock=lambda: t[0], sleep=fake_sleep)
    await rl.acquire("a.example")
    await rl.acquire("b.example")
    assert slept == []


# --- cached decorator ------------------------------------------------------


async def test_cached_decorator_caches() -> None:
    cache = TTLCacheWrapper(maxsize=10, ttl_seconds=60.0)
    calls = 0

    @cached(cache=cache)
    async def expensive(x: int) -> int:
        nonlocal calls
        calls += 1
        return x * 2

    assert await expensive(5) == 10
    assert await expensive(5) == 10
    assert calls == 1
    assert await expensive(6) == 12
    assert calls == 2


async def test_cached_decorator_applies_rate_limit() -> None:
    t = [100.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    cache = TTLCacheWrapper(maxsize=1, ttl_seconds=0.0, timer=lambda: t[0])  # always miss
    rl = RateLimiter(min_interval_seconds=1.0, clock=lambda: t[0], sleep=fake_sleep)

    @cached(cache=cache, rate_limiter=rl, host_of=lambda a, k: "host.example")
    async def fetch(x: int) -> int:
        return x

    await fetch(1)
    t[0] = 100.2  # within interval => next call must wait
    await fetch(2)
    assert slept == [pytest.approx(0.8)]
