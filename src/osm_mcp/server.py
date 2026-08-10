"""FastMCP server definition for Open MCP Data Server.

``build_server(ctx=None)`` constructs the FastMCP instance, wires the five
geospatial tools plus a ``ping`` health tool, and returns it. With no ``ctx``
it builds real upstream clients from settings (the stdio entry point). Tests
inject a custom :class:`tools.ServerContext` (real clients behind respx, or stubs).
"""

from __future__ import annotations

from fastmcp import FastMCP
from fastmcp.exceptions import ValidationError

from osm_mcp import __version__
from osm_mcp import tools as T
from osm_mcp.cache import RateLimiter, TTLCacheWrapper
from osm_mcp.clients.nominatim import NominatimClient
from osm_mcp.clients.osrm import OSRMClient
from osm_mcp.clients.overpass import OverpassClient
from osm_mcp.config import Settings, get_settings
from osm_mcp.enums import ModeEnum
from osm_mcp.models import (
    BBoxSummaryResult,
    CategoryList,
    GeoPoint,
    IsochroneResult,
    Latitude,
    Longitude,
    Minutes,
    POIsResult,
    RadiusM,
    bbox_order_error,
)
from osm_mcp.tools import ServerContext


def _default_context(settings: Settings) -> ServerContext:
    # One shared cache + rate limiter across all upstreams. The rate limiter is
    # per-host internally, so different upstreams are spaced independently.
    cache = TTLCacheWrapper(settings.cache_maxsize, settings.cache_ttl_seconds)
    rate_limiter = RateLimiter(settings.rate_limit_min_interval_seconds)
    return ServerContext(
        nominatim=NominatimClient(
            settings.nominatim_base_url,
            settings.user_agent,
            timeout=settings.http_timeout_seconds,
            cache=cache,
            rate_limiter=rate_limiter,
        ),
        osrm=OSRMClient(
            settings.osrm_base_url,
            timeout=settings.http_timeout_seconds,
            cache=cache,
            rate_limiter=rate_limiter,
        ),
        overpass=OverpassClient(
            settings.overpass_base_url,
            settings.user_agent,
            timeout=settings.http_timeout_seconds,
            cache=cache,
            rate_limiter=rate_limiter,
        ),
    )


def build_server(ctx: ServerContext | None = None, *, settings: Settings | None = None) -> FastMCP:
    """Construct the FastMCP server with all tools registered."""
    if ctx is None:
        ctx = _default_context(settings or get_settings())

    # Without an explicit version FastMCP advertises its own, so clients would
    # see the library version where this server's belongs.
    mcp: FastMCP = FastMCP("osm-mcp", version=__version__)

    @mcp.tool
    def ping() -> dict[str, str]:
        """Health-check tool.

        Returns ``{"status": "ok"}`` so any MCP client can confirm reachability.

        Example:
            ping() -> {"status": "ok"}
        """
        return {"status": "ok"}

    @mcp.tool
    async def geocode(query: str) -> GeoPoint:
        """Forward geocode a place name to a WGS84 coordinate (decimal degrees).

        Units: latitude/longitude in decimal degrees.
        Example: geocode(query="KL Sentral") -> GeoPoint(lat=3.1355, lon=101.7044)
        """
        return await T.geocode(ctx, query)

    @mcp.tool
    async def reverse_geocode(lat: Latitude, lon: Longitude) -> str:
        """Reverse geocode a coordinate to a human-readable address.

        Units: lat/lon in decimal degrees; returns a display-name string.
        Example: reverse_geocode(lat=3.15, lon=101.71) -> "Bukit Bintang, ..."
        """
        return await T.reverse_geocode(ctx, lat, lon)

    @mcp.tool
    async def isochrone(
        lat: Latitude, lon: Longitude, mode: ModeEnum, minutes: Minutes
    ) -> IsochroneResult:
        """Reachable-area polygon within a travel-time budget.

        Units: lat/lon in decimal degrees; ``minutes`` in minutes (1-120);
        polygon ring as ``[lon, lat]`` pairs; ``area_m2`` in square metres.
        Example: isochrone(lat=3.15, lon=101.71, mode="walk", minutes=10)
        """
        return await T.isochrone(ctx, lat, lon, mode.value, minutes)

    @mcp.tool
    async def pois(
        lat: Latitude, lon: Longitude, radius_m: RadiusM, categories: CategoryList
    ) -> POIsResult:
        """Points of interest within ``radius_m`` of a point, grouped by category.

        Units: lat/lon decimal degrees; ``radius_m`` metres (max 5000).
        ``categories`` is enum-constrained (no free-text queries).
        Example: pois(lat=3.15, lon=101.71, radius_m=500,
                      categories=["cafe","transit"])
        """
        return await T.pois(ctx, lat, lon, radius_m, categories)

    @mcp.tool
    async def bbox_summary(
        min_lat: Latitude,
        min_lon: Longitude,
        max_lat: Latitude,
        max_lon: Longitude,
        categories: CategoryList | None = None,
    ) -> BBoxSummaryResult:
        """Counts of key amenities inside a bounding box (a light density helper).

        Units: all coordinates decimal degrees. ``min`` is south-west,
        ``max`` is north-east, so ``min_lat <= max_lat`` and
        ``min_lon <= max_lon`` are required. ``categories`` defaults to a
        sensible set when omitted.
        Example: bbox_summary(min_lat=3.14, min_lon=101.70,
                              max_lat=3.16, max_lon=101.72)
        """
        # Cross-field precondition: reject a swapped-corner box here, before an
        # upstream request (and its retries) are spent on a query that cannot
        # succeed.
        order_error = bbox_order_error(min_lat, min_lon, max_lat, max_lon)
        if order_error is not None:
            raise ValidationError(order_error)
        return await T.bbox_summary(ctx, min_lat, min_lon, max_lat, max_lon, categories)

    return mcp
