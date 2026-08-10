"""Tool orchestration: glue between upstream clients and typed result models.

These functions are thin — they fetch upstream data and return typed models.
They take a :class:`ServerContext` so callers (HTTP tests, the MCP server)
inject whichever clients they want.
"""

from __future__ import annotations

from dataclasses import dataclass

from osm_mcp.clients.nominatim import NominatimClient
from osm_mcp.clients.osrm import OSRMClient
from osm_mcp.clients.overpass import OverpassClient
from osm_mcp.enums import AmenityEnum
from osm_mcp.geo import circle_ring
from osm_mcp.models import (
    BBoxSummaryResult,
    GeoPoint,
    IsochroneResult,
    POIsResult,
)

DEFAULT_BBOX_CATEGORIES: list[AmenityEnum] = [
    AmenityEnum.cafe,
    AmenityEnum.restaurant,
    AmenityEnum.retail,
    AmenityEnum.transit,
    AmenityEnum.school,
]

# Resolution of the circular polygon approximating a radius search. 24 points is
# a smooth-enough boundary for Overpass `(poly:)` without bloating the query.
_CIRCLE_POINTS = 24


@dataclass
class ServerContext:
    """Bundle of upstream clients injected into every tool."""

    nominatim: NominatimClient
    osrm: OSRMClient
    overpass: OverpassClient

    async def aclose(self) -> None:
        await self.nominatim.aclose()
        await self.osrm.aclose()
        await self.overpass.aclose()


async def geocode(ctx: ServerContext, query: str) -> GeoPoint:
    return await ctx.nominatim.geocode(query)


async def reverse_geocode(ctx: ServerContext, lat: float, lon: float) -> str:
    return await ctx.nominatim.reverse_geocode(lat, lon)


async def isochrone(
    ctx: ServerContext, lat: float, lon: float, mode: str, minutes: int
) -> IsochroneResult:
    return await ctx.osrm.isochrone(lat, lon, mode, minutes)


async def pois(
    ctx: ServerContext,
    lat: float,
    lon: float,
    radius_m: float,
    categories: list[AmenityEnum],
) -> POIsResult:
    """POIs within ``radius_m`` of ``(lat, lon)``.

    Builds a circular polygon around the point and queries Overpass inside it;
    callers never supply raw Overpass QL.
    """
    ring = circle_ring(lat, lon, radius_m, n=_CIRCLE_POINTS)
    found = await ctx.overpass.pois_in_polygon(ring, categories)
    return POIsResult(lat=lat, lon=lon, radius_m=radius_m, total=len(found), pois=found)


async def bbox_summary(
    ctx: ServerContext,
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    categories: list[AmenityEnum] | None = None,
) -> BBoxSummaryResult:
    """Counts of key amenities inside a bounding box.

    A light "density" helper: returns the total and per-category count of POIs
    inside ``(min_lat, min_lon)`` .. ``(max_lat, max_lon)``. When ``categories``
    is omitted, a sensible default set is used.
    """
    cats = categories if categories is not None else DEFAULT_BBOX_CATEGORIES
    counts = await ctx.overpass.counts_in_bbox(min_lat, min_lon, max_lat, max_lon, cats)
    total = sum(c.count for c in counts)
    return BBoxSummaryResult(
        min_lat=min_lat,
        min_lon=min_lon,
        max_lat=max_lat,
        max_lon=max_lon,
        total=total,
        by_category=counts,
    )
