"""Tests for the MCP tools layer.

Per-tool happy paths use real clients behind respx (end-to-end HTTP), so the
guardrails, caching, and parsing are exercised together.
"""

from __future__ import annotations

from collections.abc import Iterable

import httpx
import pytest
import respx

from osm_mcp import tools as T
from osm_mcp.clients.nominatim import NominatimClient
from osm_mcp.clients.osrm import OSRMClient
from osm_mcp.clients.overpass import OverpassClient
from osm_mcp.enums import AmenityEnum
from osm_mcp.models import IsochroneResult
from osm_mcp.server import build_server
from osm_mcp.tools import ServerContext

NOM = "https://nominatim.example.com"
OSRM = "https://osrm.example.com"
OV = "https://overpass.example.com"


@pytest.fixture
async def ctx() -> Iterable[ServerContext]:
    c = ServerContext(
        nominatim=NominatimClient(NOM, "test", timeout=5.0),
        osrm=OSRMClient(
            OSRM, timeout=5.0, bearings=[0.0, 90.0, 180.0, 270.0], radius_levels=(1.0,)
        ),
        overpass=OverpassClient(OV, "test", timeout=5.0),
    )
    yield c
    await c.aclose()


def _overpass_elements(specs: list[tuple[str, int]]) -> object:
    """Build an Overpass ``elements`` payload with ``n`` tagged nodes per amenity."""
    elements = []
    for amenity, n in specs:
        for _ in range(n):
            elements.append(
                {"type": "node", "lat": 3.15, "lon": 101.71, "tags": {"amenity": amenity}}
            )
    return httpx.Response(200, json={"elements": elements})


# --- build_server registration --------------------------------------------


async def test_build_server_registers_all_tools() -> None:
    server = build_server(ctx=ctx_from_stubs())
    names = {t.name for t in await server.list_tools()}
    assert names == {
        "ping",
        "geocode",
        "reverse_geocode",
        "isochrone",
        "pois",
        "bbox_summary",
    }


# --- per-tool happy paths (respx) -----------------------------------------


@respx.mock
async def test_tool_geocode(ctx: ServerContext) -> None:
    respx.get(f"{NOM}/search").respond(200, json=[{"lat": "3.15", "lon": "101.71"}])
    point = await T.geocode(ctx, "KLCC")
    assert point.lat == pytest.approx(3.15)
    assert point.lon == pytest.approx(101.71)


@respx.mock
async def test_tool_reverse_geocode(ctx: ServerContext) -> None:
    respx.get(f"{NOM}/reverse").respond(200, json={"display_name": "Somewhere, KL"})
    assert await T.reverse_geocode(ctx, 3.15, 101.71) == "Somewhere, KL"


@respx.mock
async def test_tool_isochrone(ctx: ServerContext) -> None:
    respx.route(url__startswith=f"{OSRM}/table/v1").respond(
        200, json={"durations": [[0.0, 300.0, 300.0, 300.0, 300.0]]}
    )
    iso = await T.isochrone(ctx, 3.15, 101.71, "walk", 10)
    assert iso.area_m2 > 0
    assert iso.mode == "walk"


@respx.mock
async def test_tool_pois(ctx: ServerContext) -> None:
    respx.post(f"{OV}/api/interpreter").mock(
        return_value=_overpass_elements([("cafe", 2), ("restaurant", 1)])
    )
    result = await T.pois(ctx, 3.15, 101.71, 500.0, [AmenityEnum.cafe, AmenityEnum.restaurant])
    assert result.total == 3
    assert result.radius_m == pytest.approx(500.0)
    cats = {p.category for p in result.pois}
    assert cats == {"cafe", "restaurant"}


@respx.mock
async def test_tool_pois_empty(ctx: ServerContext) -> None:
    respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    result = await T.pois(ctx, 3.15, 101.71, 500.0, [AmenityEnum.cafe])
    assert result.total == 0
    assert result.pois == []


@respx.mock
async def test_tool_bbox_summary(ctx: ServerContext) -> None:
    respx.post(f"{OV}/api/interpreter").respond(
        200,
        json={
            "elements": [
                {"type": "node", "lat": 3.15, "lon": 101.71, "tags": {"amenity": "cafe"}},
                {"type": "node", "lat": 3.1501, "lon": 101.7101, "tags": {"amenity": "cafe"}},
                {"type": "node", "lat": 3.1502, "lon": 101.7102, "tags": {"amenity": "cafe"}},
                {"type": "node", "lat": 3.1503, "lon": 101.7103, "tags": {"shop": "supermarket"}},
                {"type": "node", "lat": 3.1504, "lon": 101.7104, "tags": {"shop": "convenience"}},
            ]
        },
    )
    result = await T.bbox_summary(
        ctx, 3.14, 101.70, 3.16, 101.72, [AmenityEnum.cafe, AmenityEnum.retail]
    )
    # "shop" key maps to the retail category server-side.
    assert result.total == 5
    by_cat = {c.category: c.count for c in result.by_category}
    assert by_cat == {"cafe": 3, "retail": 2}


@respx.mock
async def test_tool_bbox_summary_uses_default_categories(ctx: ServerContext) -> None:
    route = respx.post(f"{OV}/api/interpreter").respond(200, json={"elements": []})
    result = await T.bbox_summary(ctx, 3.14, 101.70, 3.16, 101.72)
    assert result.total == 0
    assert {c.category for c in result.by_category} == {
        "cafe",
        "restaurant",
        "retail",
        "transit",
        "school",
    }
    assert route.called


# --- dispatch through the MCP server --------------------------------------


@respx.mock
async def test_geocode_dispatched_through_mcp(ctx: ServerContext) -> None:
    respx.get(f"{NOM}/search").respond(200, json=[{"lat": "3.15", "lon": "101.71"}])
    server = build_server(ctx=ctx)
    result = await server.call_tool("geocode", {"query": "KLCC"})
    assert result.structured_content["lat"] == pytest.approx(3.15)


@respx.mock
async def test_remaining_tools_dispatched_through_mcp(ctx: ServerContext) -> None:
    respx.get(f"{NOM}/reverse").respond(200, json={"display_name": "X"})
    respx.route(url__startswith=f"{OSRM}/table/v1").respond(
        200, json={"durations": [[0.0, 1.0, 1.0, 1.0, 1.0]]}
    )
    respx.post(f"{OV}/api/interpreter").mock(return_value=_overpass_elements([("cafe", 5)]))
    server = build_server(ctx=ctx)

    rev = await server.call_tool("reverse_geocode", {"lat": 3.15, "lon": 101.71})
    assert rev.is_error is False

    iso = await server.call_tool(
        "isochrone", {"lat": 3.15, "lon": 101.71, "mode": "walk", "minutes": 10}
    )
    assert iso.structured_content["area_m2"] >= 0

    pois = await server.call_tool(
        "pois",
        {"lat": 3.15, "lon": 101.71, "radius_m": 500, "categories": ["cafe"]},
    )
    assert pois.structured_content["total"] == 5

    bbox = await server.call_tool(
        "bbox_summary",
        {"min_lat": 3.14, "min_lon": 101.70, "max_lat": 3.16, "max_lon": 101.72},
    )
    assert bbox.structured_content["total"] == 5


# --- helpers ---------------------------------------------------------------


def ctx_from_stubs() -> ServerContext:
    return ServerContext(nominatim=_StubNominatim(), osrm=_StubOSRM(), overpass=_StubOverpass())


class _StubNominatim:
    async def aclose(self) -> None:
        pass


class _StubOSRM:
    async def aclose(self) -> None:
        pass

    async def isochrone(self, lat: float, lon: float, mode: str, minutes: int) -> IsochroneResult:
        ring = [
            [lon - 0.005, lat - 0.005],
            [lon + 0.005, lat - 0.005],
            [lon + 0.005, lat + 0.005],
            [lon - 0.005, lat + 0.005],
        ]
        return IsochroneResult(
            lat=lat, lon=lon, mode=mode, minutes=minutes, polygon=ring, area_m2=1_000_000.0
        )


class _StubOverpass:
    async def aclose(self) -> None:
        pass
