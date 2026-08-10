"""Tests for the Nominatim client (geocode / reverse_geocode).

All HTTP is mocked via respx — no real network.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from osm_mcp.clients import GeocodeError, NominatimClient

BASE = "https://nominatim.example.com"


@pytest.fixture
async def client():
    c = NominatimClient(base_url=BASE, user_agent="test-suite/1.0", timeout=5.0, retry=None)
    yield c
    await c.aclose()


@respx.mock
async def test_geocode_happy_path(client: NominatimClient) -> None:
    route = respx.get(f"{BASE}/search").respond(
        200, json=[{"lat": "3.1579", "lon": "101.7116", "display_name": "KLCC, Kuala Lumpur"}]
    )
    point = await client.geocode("KLCC")
    assert route.called
    assert point.lat == pytest.approx(3.1579)
    assert point.lon == pytest.approx(101.7116)
    # User-Agent header sent.
    assert route.calls.last.request.headers["user-agent"] == "test-suite/1.0"


@respx.mock
async def test_geocode_uses_search_params(client: NominatimClient) -> None:
    route = respx.get(f"{BASE}/search").respond(200, json=[{"lat": "1.0", "lon": "2.0"}])
    await client.geocode("Bukit Bintang")
    params = route.calls.last.request.url.params
    assert params["q"] == "Bukit Bintang"
    assert params["format"] == "json"
    assert params["limit"] == "1"


@respx.mock
async def test_geocode_empty_results_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/search").respond(200, json=[])
    with pytest.raises(GeocodeError, match="No results"):
        await client.geocode("nowhere-real-xyzzy")


@respx.mock
async def test_geocode_non_200_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/search").respond(503, json={})
    with pytest.raises(GeocodeError):
        await client.geocode("KLCC")


@respx.mock
async def test_geocode_timeout_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/search").mock(side_effect=httpx.TimeoutException("slow"))
    with pytest.raises(GeocodeError, match="timeout"):
        await client.geocode("KLCC")


@respx.mock
async def test_geocode_connection_error_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/search").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(GeocodeError, match="request failed"):
        await client.geocode("KLCC")


@respx.mock
async def test_reverse_geocode_happy_path(client: NominatimClient) -> None:
    route = respx.get(f"{BASE}/reverse").respond(
        200, json={"display_name": "Bukit Bintang, Kuala Lumpur, Malaysia"}
    )
    name = await client.reverse_geocode(3.15, 101.71)
    assert route.called
    assert name == "Bukit Bintang, Kuala Lumpur, Malaysia"
    params = route.calls.last.request.url.params
    assert params["lat"] == "3.15"
    assert params["lon"] == "101.71"


@respx.mock
async def test_reverse_geocode_missing_display_name_returns_empty(client: NominatimClient) -> None:
    respx.get(f"{BASE}/reverse").respond(200, json={"error": "unable"})
    name = await client.reverse_geocode(0.0, 0.0)
    assert name == ""


@respx.mock
async def test_reverse_geocode_non_dict_payload_returns_empty(client: NominatimClient) -> None:
    respx.get(f"{BASE}/reverse").respond(200, json=["unexpected", "list"])
    assert await client.reverse_geocode(1.0, 2.0) == ""


@respx.mock
async def test_reverse_geocode_non_200_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/reverse").respond(500, json={})
    with pytest.raises(GeocodeError):
        await client.reverse_geocode(3.15, 101.71)


@respx.mock
async def test_reverse_geocode_timeout_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/reverse").mock(side_effect=httpx.TimeoutException("slow"))
    with pytest.raises(GeocodeError, match="timeout"):
        await client.reverse_geocode(3.15, 101.71)


@respx.mock
async def test_reverse_geocode_connection_error_raises(client: NominatimClient) -> None:
    respx.get(f"{BASE}/reverse").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(GeocodeError, match="request failed"):
        await client.reverse_geocode(3.15, 101.71)
