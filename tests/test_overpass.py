"""Tests for the Overpass client (catchment POIs).

The Overpass QL is built server-side from enum-constrained categories; callers
never supply raw QL. HTTP is mocked via respx.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest
import respx

from osm_mcp.clients import OverpassError
from osm_mcp.clients.overpass import AMENITY_TAGS, OverpassClient
from osm_mcp.enums import AmenityEnum

BASE = "https://overpass.example.com"
OV = BASE
RING = [[101.70, 3.14], [101.72, 3.14], [101.72, 3.16], [101.70, 3.16]]


def _decode_query(route) -> str:
    """Pull the Overpass QL out of the form-encoded POST body."""
    body = route.calls.last.request.content.decode()
    return parse_qs(body)["data"][0]


@pytest.fixture
async def client():
    c = OverpassClient(base_url=BASE, user_agent="test-suite/1.0", timeout=5.0, retry=None)
    yield c
    await c.aclose()


def test_amenity_tags_cover_every_enum() -> None:
    for amenity in AmenityEnum:
        assert amenity in AMENITY_TAGS and AMENITY_TAGS[amenity]


@respx.mock
async def test_pois_happy_path(client: OverpassClient) -> None:
    route = respx.post(f"{BASE}/api/interpreter").respond(
        200,
        json={
            "elements": [
                {
                    "type": "node",
                    "id": 1,
                    "lat": 3.15,
                    "lon": 101.71,
                    "tags": {"amenity": "cafe", "name": "X Cafe"},
                },
                {
                    "type": "node",
                    "id": 2,
                    "lat": 3.1501,
                    "lon": 101.7101,
                    "tags": {"shop": "supermarket"},
                },
            ]
        },
    )
    pois = await client.pois_in_polygon(RING, [AmenityEnum.cafe, AmenityEnum.retail])
    assert route.called
    assert len(pois) == 2
    cats = {p.category for p in pois}
    assert cats == {"cafe", "retail"}
    cafe = next(p for p in pois if p.category == "cafe")
    assert cafe.name == "X Cafe"
    assert cafe.lat == pytest.approx(3.15)


@respx.mock
async def test_pois_empty_elements(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(200, json={"elements": []})
    pois = await client.pois_in_polygon(RING, [AmenityEnum.cafe])
    assert pois == []


async def test_pois_empty_categories_returns_empty(client: OverpassClient) -> None:
    pois = await client.pois_in_polygon(RING, [])
    assert pois == []


@respx.mock
async def test_pois_skips_tagless_or_unmatched_or_coordless(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(
        200,
        json={
            "elements": [
                {"type": "node", "id": 1, "lat": 3.15, "lon": 101.71},  # no tags -> skip
                {
                    "type": "node",
                    "id": 2,
                    "tags": {"leisure": "park"},
                },  # no coords + unmatched -> skip
                {
                    "type": "node",
                    "id": 3,
                    "lat": 3.15,
                    "lon": 101.71,
                    "tags": {"leisure": "park"},
                },  # unmatched -> skip
                {
                    "type": "node",
                    "id": 4,
                    "lat": 3.16,
                    "lon": 101.72,
                    "tags": {"amenity": "cafe", "name": "K"},
                },
            ]
        },
    )
    pois = await client.pois_in_polygon(RING, [AmenityEnum.cafe])
    assert len(pois) == 1
    assert pois[0].name == "K"


@respx.mock
async def test_pois_non_200_raises(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(429, json={})
    with pytest.raises(OverpassError):
        await client.pois_in_polygon(RING, [AmenityEnum.cafe])


@respx.mock
async def test_pois_timeout_raises(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").mock(side_effect=httpx.TimeoutException("slow"))
    with pytest.raises(OverpassError, match="timeout"):
        await client.pois_in_polygon(RING, [AmenityEnum.cafe])


@respx.mock
async def test_pois_connection_error_raises(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(OverpassError, match="request failed"):
        await client.pois_in_polygon(RING, [AmenityEnum.cafe])


@respx.mock
async def test_pois_malformed_payload_raises(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(200, json={"nope": True})
    with pytest.raises(OverpassError, match="elements"):
        await client.pois_in_polygon(RING, [AmenityEnum.cafe])


@respx.mock
async def test_pois_way_uses_center(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(
        200,
        json={
            "elements": [
                {
                    "type": "way",
                    "id": 9,
                    "center": {"lat": 3.151, "lon": 101.715},
                    "tags": {"amenity": "bank"},
                },
            ]
        },
    )
    pois = await client.pois_in_polygon(RING, [AmenityEnum.bank])
    assert len(pois) == 1
    assert pois[0].category == "bank"
    assert pois[0].lat == pytest.approx(3.151)
    assert pois[0].lon == pytest.approx(101.715)


@respx.mock
async def test_query_built_from_enum_not_free_text(client: OverpassClient) -> None:
    route = respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    await client.pois_in_polygon(RING, [AmenityEnum.cafe])
    ql = _decode_query(route)
    # QL derived from the cafe enum (amenity=cafe), with no caller-supplied raw tag text.
    assert '"amenity"="cafe"' in ql
    assert "(poly:" in ql
    # Overpass poly expects lat-then-lon; RING[0]=[101.70, 3.14] (lon,lat) -> "3.14 101.7 ...".
    # (Live regression: lon-first order made Overpass return HTTP 400.)
    assert '(poly:"3.14 101.7' in ql
    # Polygon coordinates are float-validated ring points, never caller QL.
    assert "101.7" in ql and "3.14" in ql


@respx.mock
async def test_query_includes_selected_categories_only(client: OverpassClient) -> None:
    route = respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    await client.pois_in_polygon(RING, [AmenityEnum.cafe, AmenityEnum.school])
    ql = _decode_query(route)
    assert '"amenity"="cafe"' in ql
    assert '"amenity"="school"' in ql
    # Unrequested category absent.
    assert '"amenity"="bank"' not in ql


@respx.mock
async def test_query_posted_as_form_encoded_data_field(client: OverpassClient) -> None:
    route = respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    await client.pois_in_polygon(RING, [AmenityEnum.cafe])
    request = route.calls.last.request
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert "data=" in request.content.decode()


# --- bbox / counts_in_bbox -------------------------------------------------

BBOX = (3.14, 101.70, 3.16, 101.72)  # min_lat, min_lon, max_lat, max_lon


@respx.mock
async def test_counts_in_bbox_happy_path(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(
        200,
        json={
            "elements": [
                {"type": "node", "lat": 3.15, "lon": 101.71, "tags": {"amenity": "cafe"}},
                {"type": "node", "lat": 3.1501, "lon": 101.7101, "tags": {"amenity": "cafe"}},
                {"type": "node", "lat": 3.1502, "lon": 101.7102, "tags": {"shop": "supermarket"}},
                {"type": "node", "lat": 3.15, "lon": 101.71, "tags": {"leisure": "park"}},
            ]
        },
    )
    counts = await client.counts_in_bbox(*BBOX, [AmenityEnum.cafe, AmenityEnum.retail])
    by_cat = {c.category: c.count for c in counts}
    assert by_cat == {"cafe": 2, "retail": 1}


@respx.mock
async def test_counts_in_bbox_empty(client: OverpassClient) -> None:
    respx.post(f"{BASE}/api/interpreter").respond(200, json={"elements": []})
    counts = await client.counts_in_bbox(*BBOX, [AmenityEnum.cafe, AmenityEnum.school])
    assert [c.count for c in counts] == [0, 0]
    assert [c.category for c in counts] == ["cafe", "school"]


async def test_counts_in_bbox_empty_categories(client: OverpassClient) -> None:
    counts = await client.counts_in_bbox(*BBOX, [])
    assert counts == []


@respx.mock
async def test_bbox_query_uses_south_west_north_east_order(client: OverpassClient) -> None:
    route = respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    await client.counts_in_bbox(*BBOX, [AmenityEnum.cafe])
    ql = _decode_query(route)
    # Overpass bbox clause: (south,west,north,east) = (min_lat,min_lon,max_lat,max_lon).
    assert "(3.14,101.7,3.16,101.72)" in ql
    assert "(bbox:" not in ql  # nwr uses the inline (S,W,N,E) form, not the (bbox:) shortcut
    assert '"amenity"="cafe"' in ql


@respx.mock
async def test_bbox_query_includes_selected_categories_only(client: OverpassClient) -> None:
    route = respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    await client.counts_in_bbox(*BBOX, [AmenityEnum.cafe, AmenityEnum.bank])
    ql = _decode_query(route)
    assert '"amenity"="cafe"' in ql
    assert '"amenity"="bank"' in ql
    assert '"amenity"="school"' not in ql
