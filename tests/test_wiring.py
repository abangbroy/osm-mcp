"""Integration tests proving the cache + per-host rate limiter are WIRED into the
clients (the HIGH finding from the review: guardrails must actually apply).
"""

from __future__ import annotations

import httpx
import pytest
import respx

from osm_mcp.cache import RateLimiter, TTLCacheWrapper
from osm_mcp.clients import GeocodeError
from osm_mcp.clients.nominatim import NominatimClient
from osm_mcp.clients.osrm import OSRMClient

NOM = "https://nominatim.example.com"
OSRM = "https://osrm.example.com"


@respx.mock
async def test_cache_suppresses_repeated_upstream_call() -> None:
    cache = TTLCacheWrapper(maxsize=16, ttl_seconds=60.0)
    route = respx.get(f"{NOM}/search").respond(200, json=[{"lat": "3.15", "lon": "101.71"}])
    client = NominatimClient(NOM, "test", timeout=5.0, cache=cache)

    first = await client.geocode("KLCC")
    second = await client.geocode("KLCC")
    await client.aclose()

    assert first == second
    assert route.call_count == 1  # 2nd call served from cache, no re-hit


@respx.mock
async def test_cache_miss_for_different_args() -> None:
    cache = TTLCacheWrapper(maxsize=16, ttl_seconds=60.0)
    route = respx.get(f"{NOM}/search").respond(200, json=[{"lat": "1", "lon": "2"}])
    client = NominatimClient(NOM, "test", timeout=5.0, cache=cache)

    await client.geocode("KLCC")
    await client.geocode("Bukit Bintang")
    await client.aclose()
    assert route.call_count == 2


@respx.mock
async def test_errors_are_not_cached() -> None:
    cache = TTLCacheWrapper(maxsize=16, ttl_seconds=60.0)
    route = respx.get(f"{NOM}/search").respond(200, json=[])  # empty -> GeocodeError
    client = NominatimClient(NOM, "test", timeout=5.0, cache=cache)

    with pytest.raises(GeocodeError):
        await client.geocode("nowhere")
    with pytest.raises(GeocodeError):
        await client.geocode("nowhere")
    await client.aclose()
    assert route.call_count == 2  # failure was not cached; both hit upstream


@respx.mock
async def test_rate_limiter_gates_calls() -> None:
    t = [0.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    rl = RateLimiter(1.0, clock=lambda: t[0], sleep=fake_sleep)
    respx.get(f"{NOM}/search").respond(200, json=[{"lat": "1", "lon": "2"}])
    client = NominatimClient(NOM, "test", timeout=5.0, rate_limiter=rl)

    await client.geocode("KLCC")  # first call: no wait
    t[0] = 0.3
    await client.geocode("Bukit Bintang")  # different arg -> cache miss -> must wait
    await client.aclose()
    assert slept == [pytest.approx(0.7)]


@respx.mock
async def test_rate_limiter_skipped_on_cache_hit() -> None:
    t = [0.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)

    cache = TTLCacheWrapper(maxsize=16, ttl_seconds=60.0)
    rl = RateLimiter(1.0, clock=lambda: t[0], sleep=fake_sleep)
    respx.get(f"{NOM}/search").respond(200, json=[{"lat": "1", "lon": "2"}])
    client = NominatimClient(NOM, "test", timeout=5.0, cache=cache, rate_limiter=rl)

    await client.geocode("KLCC")
    t[0] = 0.1
    await client.geocode("KLCC")  # cache hit -> no network, no rate limiting
    await client.aclose()
    assert slept == []


@respx.mock
async def test_osrm_isochrone_cached() -> None:
    cache = TTLCacheWrapper(maxsize=16, ttl_seconds=60.0)
    route = respx.route(url__startswith=f"{OSRM}/table/v1").respond(
        200, json={"durations": [[0.0, 1.0, 1.0, 1.0, 1.0]]}
    )
    client = OSRMClient(
        OSRM, timeout=5.0, bearings=[0.0, 90.0, 180.0, 270.0], radius_levels=(1.0,), cache=cache
    )

    await client.isochrone(3.15, 101.71, "walk", 10)
    await client.isochrone(3.15, 101.71, "walk", 10)
    await client.aclose()
    assert route.call_count == 1


@respx.mock
async def test_transient_error_retried_then_succeeds() -> None:
    # 503 (transient) once, then 200 — default retry must absorb it.
    from osm_mcp.clients.nominatim import NominatimClient as Nom

    route = respx.get(f"{NOM}/search").mock(
        side_effect=[
            httpx.Response(503, headers={"retry-after": "0"}),
            httpx.Response(200, json=[{"lat": "3.15", "lon": "101.71"}]),
        ]
    )
    client = Nom(NOM, "test", timeout=5.0)  # DEFAULT_RETRY applies
    try:
        point = await client.geocode("KLCC")
    finally:
        await client.aclose()
    assert point.lat == pytest.approx(3.15)
    assert route.call_count == 2  # initial 503 + retried 200


@respx.mock
async def test_non_transient_error_not_retried() -> None:
    from osm_mcp.clients.nominatim import NominatimClient as Nom

    route = respx.get(f"{NOM}/search").respond(400, json={})  # 400 -> permanent
    client = Nom(NOM, "test", timeout=5.0)
    try:
        with pytest.raises(GeocodeError):
            await client.geocode("KLCC")
    finally:
        await client.aclose()
    assert route.call_count == 1


@respx.mock
async def test_retry_gates_each_attempt_via_rate_limiter() -> None:
    # Regression (review Finding 1): the rate limiter must be acquired PER HTTP
    # attempt, not once per guarded() call. A 503->200 retry must acquire twice.
    from osm_mcp.clients.nominatim import NominatimClient as Nom
    from osm_mcp.retry import RetryPolicy

    class _Counting:
        def __init__(self, inner):
            self._inner = inner
            self.acquires = 0

        async def acquire(self, host):
            self.acquires += 1
            await self._inner.acquire(host)

    limiter = _Counting(RateLimiter(0.0))  # no spacing; we only count acquires
    route = respx.get(f"{NOM}/search").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(200, json=[{"lat": "3.15", "lon": "101.71"}]),
        ]
    )
    client = Nom(
        NOM,
        "test",
        timeout=5.0,
        rate_limiter=limiter,
        retry=RetryPolicy(attempts=3, base_delay=0.0, max_delay=0.0),
    )
    try:
        await client.geocode("KLCC")
    finally:
        await client.aclose()
    assert route.call_count == 2  # 503 then 200
    assert limiter.acquires == 2  # one acquire PER request, not once total
