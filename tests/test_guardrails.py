"""Input-bound guardrail tests.

Coordinate-range validation plus caps on ``minutes``, ``radius_m``, and
``categories``, so that one tool call cannot fan out into unbounded load on the
free public upstreams (Nominatim policy attributes that load to our
``User-Agent``).

Every bound must reject at the MCP tool boundary — *before* an upstream request
is spent. Each test therefore points the server at an unreachable host: a
``ValidationError`` proves the guardrail rejected first, whereas a connection
error would prove the request escaped to the network.
"""

from __future__ import annotations

from functools import lru_cache

import pytest
from fastmcp.exceptions import ValidationError

from osm_mcp.config import Settings
from osm_mcp.models import MAX_CATEGORIES, MAX_MINUTES, MAX_RADIUS_M
from osm_mcp.server import build_server

UNREACHABLE = "http://127.0.0.1:1"

KL = {"lat": 3.15, "lon": 101.71}


@lru_cache(maxsize=1)
def _server():
    """A server whose upstreams are unreachable, so any escaped call fails loudly.

    Built once for the module: construction registers every tool and opens three
    HTTP clients, which dominated this file's runtime when repeated per test.
    Sharing is safe here because every call in this module is expected to fail,
    and failures are never written to the cache.
    """
    return build_server(
        settings=Settings(
            nominatim_base_url=UNREACHABLE,
            overpass_base_url=UNREACHABLE,
            osrm_base_url=UNREACHABLE,
            rate_limit_min_interval_seconds=0.0,
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lat,lon",
    [
        (999.0, 101.71),
        (-999.0, 101.71),
        (90.5, 101.71),
        (3.15, 999.0),
        (3.15, -180.5),
    ],
)
async def test_out_of_range_coordinates_rejected(lat: float, lon: float) -> None:
    """Coordinates outside WGS84 range must be refused, not forwarded upstream."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("isochrone", {"lat": lat, "lon": lon, "mode": "walk", "minutes": 10})


@pytest.mark.asyncio
async def test_minutes_above_cap_rejected() -> None:
    """A huge time budget would expand the catchment and hammer upstreams."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("isochrone", {**KL, "mode": "walk", "minutes": MAX_MINUTES + 1})


@pytest.mark.asyncio
@pytest.mark.parametrize("minutes", [0, -5])
async def test_non_positive_minutes_rejected(minutes: int) -> None:
    """A zero/negative budget is a guaranteed-empty result; don't spend a call on it."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("isochrone", {**KL, "mode": "walk", "minutes": minutes})


@pytest.mark.asyncio
async def test_radius_above_cap_rejected() -> None:
    """A huge radius would expand the Overpass polygon and hammer the upstream."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("pois", {**KL, "radius_m": MAX_RADIUS_M + 1, "categories": ["cafe"]})


@pytest.mark.asyncio
@pytest.mark.parametrize("radius_m", [0, -100])
async def test_non_positive_radius_rejected(radius_m: float) -> None:
    """A non-positive radius is meaningless; refuse it before any network call."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("pois", {**KL, "radius_m": radius_m, "categories": ["cafe"]})


@pytest.mark.asyncio
async def test_categories_above_cap_rejected() -> None:
    """Duplicates past the enum cardinality add no information, only query bloat."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool(
            "pois",
            {**KL, "radius_m": 500, "categories": ["cafe"] * (MAX_CATEGORIES + 1)},
        )


@pytest.mark.asyncio
async def test_free_text_category_rejected() -> None:
    """Only enum categories are allowed; raw text must not reach Overpass QL."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("pois", {**KL, "radius_m": 500, "categories": ["amenity='cafe');--"]})


@pytest.mark.asyncio
async def test_bbox_out_of_range_rejected() -> None:
    """Bounding-box coordinates are WGS84-bounded too."""
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool(
            "bbox_summary",
            {"min_lat": -999, "min_lon": 101.70, "max_lat": 3.16, "max_lon": 101.72},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bbox",
    [
        # South-west corner is north of the north-east corner.
        {"min_lat": 3.16, "min_lon": 101.70, "max_lat": 3.14, "max_lon": 101.72},
        # South-west corner is east of the north-east corner.
        {"min_lat": 3.14, "min_lon": 101.72, "max_lat": 3.16, "max_lon": 101.70},
        # Both axes inverted.
        {"min_lat": 3.16, "min_lon": 101.72, "max_lat": 3.14, "max_lon": 101.70},
    ],
)
async def test_inverted_bbox_rejected_before_upstream(bbox: dict[str, float]) -> None:
    """A degenerate box must be refused at the boundary, not sent to Overpass.

    Every coordinate here is individually in range, so the per-field bounds pass;
    only the cross-field ordering rule catches it. Left unchecked, one bad call
    burns up to three Overpass attempts via the retry loop.
    """
    mcp = _server()
    with pytest.raises(ValidationError):
        await mcp.call_tool("bbox_summary", bbox)


@pytest.mark.asyncio
async def test_degenerate_but_ordered_bbox_is_accepted() -> None:
    """min == max is a zero-area box, but it is well-ordered — not a guardrail case.

    It must reach the upstream (which is unreachable here), proving the check
    rejects only genuine inversions rather than over-blocking.
    """
    mcp = _server()
    with pytest.raises(Exception) as exc_info:
        await mcp.call_tool(
            "bbox_summary",
            {"min_lat": 3.15, "min_lon": 101.71, "max_lat": 3.15, "max_lon": 101.71},
        )
    assert not isinstance(exc_info.value, ValidationError), (
        "a well-ordered zero-area bbox must not be rejected by the ordering guardrail"
    )


@pytest.mark.asyncio
async def test_schema_advertises_bounds_to_the_client_model() -> None:
    """The JSON schema is the prompt surface: the model must see the limits.

    Enforcement alone is not enough — an unadvertised bound just produces a
    confusing tool error instead of steering the caller to a valid value.
    """
    mcp = _server()
    tools = {t.name: t.parameters for t in await mcp.list_tools()}

    minutes = tools["isochrone"]["properties"]["minutes"]
    assert minutes["maximum"] == MAX_MINUTES
    assert minutes["minimum"] == 1

    lat = tools["isochrone"]["properties"]["lat"]
    assert lat["minimum"] == -90
    assert lat["maximum"] == 90

    radius = tools["pois"]["properties"]["radius_m"]
    assert radius["maximum"] == MAX_RADIUS_M
    assert tools["pois"]["properties"]["categories"]["maxItems"] == MAX_CATEGORIES

    min_lat = tools["bbox_summary"]["properties"]["min_lat"]
    assert min_lat["minimum"] == -90
    assert min_lat["maximum"] == 90
