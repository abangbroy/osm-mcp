"""Tests for the OSRM client (isochrone via the table service).

OSRM has no native isochrone endpoint; reachability is derived by querying
travel durations from the source to radially sampled destinations and taking,
per bearing, the farthest reachable radius. HTTP is mocked via respx.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from osm_mcp.cache import TTLCacheWrapper
from osm_mcp.clients import IsochroneError
from osm_mcp.clients.osrm import OSRMClient

BASE = "https://osrm.example.com"


def _client() -> OSRMClient:
    # Small fan so the mocked durations matrix is hand-craftable.
    return OSRMClient(
        base_url=BASE,
        timeout=5.0,
        bearings=[0.0, 90.0, 180.0, 270.0],
        radius_levels=(1.0,),
        retry=None,
    )


@respx.mock
async def test_walk_and_transit_do_not_share_a_cache_entry() -> None:
    """`walk` and `transit` both map to the OSRM `foot` profile but move at
    different speeds, so they must not collapse into one cache entry.

    Keying on the profile silently serves the first mode's polygon to the
    second caller — including the wrong `mode` echoed back — and the model has
    no way to detect it.
    """
    route = respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"code": "Ok", "durations": [[0.0, 300.0, 300.0, 300.0, 300.0]]}
    )
    cache = TTLCacheWrapper(maxsize=128, ttl_seconds=3600)
    client = OSRMClient(
        base_url=BASE,
        timeout=5.0,
        bearings=[0.0, 90.0, 180.0, 270.0],
        radius_levels=(1.0,),
        retry=None,
        cache=cache,
    )

    walk = await client.isochrone(lat=3.15, lon=101.71, mode="walk", minutes=10)
    transit = await client.isochrone(lat=3.15, lon=101.71, mode="transit", minutes=10)
    await client.aclose()

    assert route.call_count == 2, "second mode was served from the first mode's cache entry"
    assert walk.mode == "walk"
    assert transit.mode == "transit"
    # transit (4.0 m/s) reaches ~2.86x the radius of walk (1.4 m/s) => ~8.2x area.
    assert transit.area_m2 > walk.area_m2 * 5


@respx.mock
async def test_same_mode_is_served_from_cache() -> None:
    """The fix must not defeat caching: an identical call still hits once."""
    route = respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"code": "Ok", "durations": [[0.0, 300.0, 300.0, 300.0, 300.0]]}
    )
    cache = TTLCacheWrapper(maxsize=128, ttl_seconds=3600)
    client = OSRMClient(
        base_url=BASE,
        timeout=5.0,
        bearings=[0.0, 90.0, 180.0, 270.0],
        radius_levels=(1.0,),
        retry=None,
        cache=cache,
    )

    first = await client.isochrone(lat=3.15, lon=101.71, mode="walk", minutes=10)
    second = await client.isochrone(lat=3.15, lon=101.71, mode="walk", minutes=10)
    await client.aclose()

    assert route.call_count == 1
    assert first.area_m2 == second.area_m2


@respx.mock
async def test_isochrone_all_reachable_diamond() -> None:
    route = respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"code": "Ok", "durations": [[0.0, 300.0, 300.0, 300.0, 300.0]]}
    )
    client = _client()
    result = await client.isochrone(lat=3.15, lon=101.71, mode="walk", minutes=10)
    await client.aclose()

    assert route.called
    # All four bearings reachable at radius = 600s * 1.4 m/s = 840 m => diamond.
    r = 600.0 * 1.4
    assert result.area_m2 == pytest.approx(2.0 * r * r, rel=1e-2)
    assert len(result.polygon) == 4
    assert result.mode == "walk"
    assert result.minutes == 10
    assert result.lat == pytest.approx(3.15)
    assert result.lon == pytest.approx(101.71)


@respx.mock
async def test_isochrone_unreachable_bearing_collapses_to_center() -> None:
    # North (index 1) unreachable; others reachable.
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"code": "Ok", "durations": [[0.0, 9999.0, 300.0, 300.0, 300.0]]}
    )
    client = _client()
    result = await client.isochrone(lat=3.15, lon=101.71, mode="walk", minutes=10)
    await client.aclose()

    north, east, south, west = result.polygon  # [lon, lat]
    # North collapsed to the centre.
    assert north[0] == pytest.approx(101.71, abs=1e-6)
    assert north[1] == pytest.approx(3.15, abs=1e-6)
    # East moved off-centre (lon increased).
    assert east[0] > 101.71


@respx.mock
async def test_isochrone_walk_uses_foot_profile() -> None:
    route = respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"durations": [[0.0, 1.0, 1.0, 1.0, 1.0]]}
    )
    client = _client()
    await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()
    assert "/table/v1/foot/" in str(route.calls.last.request.url)


@respx.mock
async def test_isochrone_drive_uses_car_profile() -> None:
    route = respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"durations": [[0.0, 1.0, 1.0, 1.0, 1.0]]}
    )
    client = _client()
    await client.isochrone(3.15, 101.71, mode="drive", minutes=5)
    await client.aclose()
    assert "/table/v1/car/" in str(route.calls.last.request.url)


@respx.mock
async def test_isochrone_transit_falls_back_to_foot_profile() -> None:
    route = respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"durations": [[0.0, 1.0, 1.0, 1.0, 1.0]]}
    )
    client = _client()
    await client.isochrone(3.15, 101.71, mode="transit", minutes=5)
    await client.aclose()
    assert "/table/v1/foot/" in str(route.calls.last.request.url)


@respx.mock
async def test_isochrone_non_200_raises() -> None:
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(500, json={})
    client = _client()
    with pytest.raises(IsochroneError):
        await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()


@respx.mock
async def test_isochrone_timeout_raises() -> None:
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").mock(
        side_effect=httpx.TimeoutException("slow")
    )
    client = _client()
    with pytest.raises(IsochroneError, match="timeout"):
        await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()


@respx.mock
async def test_isochrone_connection_error_raises() -> None:
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").mock(
        side_effect=httpx.ConnectError("refused")
    )
    client = _client()
    with pytest.raises(IsochroneError, match="request failed"):
        await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()


@respx.mock
async def test_isochrone_malformed_payload_raises() -> None:
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"unexpected": True}
    )
    client = _client()
    with pytest.raises(IsochroneError, match="durations"):
        await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()


@respx.mock
async def test_isochrone_durations_not_matrix_raises() -> None:
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"durations": [42]}
    )
    client = _client()
    with pytest.raises(IsochroneError, match="malformed"):
        await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()


@respx.mock
async def test_isochrone_durations_length_mismatch_raises() -> None:
    # Expect 5 entries (1 source + 4 destinations); give 3.
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"durations": [[0.0, 1.0, 2.0]]}
    )
    client = _client()
    with pytest.raises(IsochroneError, match="length"):
        await client.isochrone(3.15, 101.71, mode="walk", minutes=5)
    await client.aclose()


async def test_isochrone_unsupported_mode_raises() -> None:
    client = _client()
    with pytest.raises(IsochroneError, match="Unsupported mode"):
        await client.isochrone(3.15, 101.71, mode="teleport", minutes=5)
    await client.aclose()


@respx.mock
async def test_isochrone_zero_minutes_degenerate() -> None:
    respx.route(method="GET", url__startswith=f"{BASE}/table/v1").respond(
        200, json={"durations": [[0.0, 0.0, 0.0, 0.0, 0.0]]}
    )
    client = _client()
    result = await client.isochrone(3.15, 101.71, mode="walk", minutes=0)
    await client.aclose()
    assert result.area_m2 == pytest.approx(0.0)
