"""Tests for retry.py — bounded retry with backoff + Retry-After.

Deterministic: ``sleep`` is injected so no real time elapses.
"""

from __future__ import annotations

import pytest

from osm_mcp.retry import (
    DEFAULT_RETRY,
    RetryPolicy,
    UpstreamError,
    parse_retry_after,
    with_retry,
)

SLEPT: list[float] = []


async def _noop_sleep(d: float) -> None:
    SLEPT.append(d)


def _reset() -> None:
    SLEPT.clear()


async def _ok_after(n_fails: int, *, transient: bool = True):
    """Coro factory that raises a transient UpstreamError ``n_fails`` times then returns."""
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        if calls["n"] <= n_fails:
            raise UpstreamError("boom", status_code=503 if transient else 400)
        return "ok"

    return factory, calls


async def test_success_first_try_no_retry() -> None:
    _reset()
    factory, _ = await _ok_after(0)
    result = await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert result == "ok"
    assert SLEPT == []


async def test_transient_then_success_retries_once() -> None:
    _reset()
    factory, calls = await _ok_after(1)
    result = await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert result == "ok"
    assert calls["n"] == 2
    assert SLEPT == [pytest.approx(0.5)]  # base_delay * 2**0


async def test_backoff_doubles() -> None:
    _reset()
    factory, calls = await _ok_after(2)
    await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert calls["n"] == 3
    assert SLEPT == [pytest.approx(0.5), pytest.approx(1.0)]


async def test_non_transient_raises_immediately() -> None:
    _reset()
    factory, calls = await _ok_after(1, transient=False)  # 400 -> permanent
    with pytest.raises(UpstreamError):
        await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert calls["n"] == 1
    assert SLEPT == []


async def test_exhaust_attempts_raises_last_error() -> None:
    _reset()
    factory, calls = await _ok_after(99)  # always fails (transient)
    policy = RetryPolicy(attempts=3, base_delay=0.5, max_delay=8.0)
    with pytest.raises(UpstreamError, match="boom"):
        await with_retry(factory, policy, sleep=_noop_sleep)
    assert calls["n"] == 3
    assert len(SLEPT) == 2  # 2 sleeps between 3 attempts


async def test_timeout_is_transient() -> None:
    _reset()
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        if calls["n"] == 1:
            raise UpstreamError("timed out", timeout=True)
        return "ok"

    result = await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert result == "ok"
    assert calls["n"] == 2


async def test_retry_after_overrides_floor() -> None:
    _reset()
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        if calls["n"] == 1:
            raise UpstreamError("rate limited", status_code=429, retry_after_seconds=3.0)
        return "ok"

    await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert SLEPT == [pytest.approx(3.0)]  # Retry-After dominates base_delay


async def test_retry_after_capped_at_max_delay() -> None:
    _reset()
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        if calls["n"] == 1:
            raise UpstreamError("rate limited", status_code=429, retry_after_seconds=999.0)
        return "ok"

    await with_retry(
        factory, RetryPolicy(attempts=2, base_delay=0.5, max_delay=4.0), sleep=_noop_sleep
    )
    assert SLEPT == [pytest.approx(4.0)]  # capped


async def test_non_upstream_error_not_retried() -> None:
    _reset()
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        raise ValueError("not an upstream error")

    with pytest.raises(ValueError):
        await with_retry(factory, DEFAULT_RETRY, sleep=_noop_sleep)
    assert calls["n"] == 1


def test_upstream_error_transient_property() -> None:
    assert UpstreamError("x", status_code=503).transient is True
    assert UpstreamError("x", status_code=429).transient is True
    assert UpstreamError("x", status_code=400).transient is False
    assert UpstreamError("x", timeout=True).transient is True
    assert UpstreamError("x").transient is False


def test_parse_retry_after() -> None:
    assert parse_retry_after({"retry-after": "5"}) == 5.0
    assert parse_retry_after({"Retry-After": "12"}) == 12.0
    assert parse_retry_after({}) is None
    assert parse_retry_after({"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}) is None
    assert parse_retry_after({"retry-after": "garbage"}) is None
