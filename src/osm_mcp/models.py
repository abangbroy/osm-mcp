"""Pydantic v2 schemas (typed tool I/O contracts).

Coordinate-range, radius, bbox, and enum-category guardrails live here so every
tool inherits them automatically via FastMCP's schema generation.

The ``Annotated`` aliases below are the input guardrails. They must be used on
the tool signatures in ``server.py``, not only on the result models — a bound
that exists only on a result rejects *after* the upstream call has already been
spent, which defeats the point.

Cross-field rules (e.g. bbox corner ordering) cannot be expressed as scalar
``Annotated`` bounds, so they live in explicit precondition helpers such as
:func:`bbox_order_error`, which the tool calls before touching an upstream. The
matching validators on the result models are postconditions, not the guardrail.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from osm_mcp.enums import AmenityEnum

# --- Input bounds -----------------------------------------------------------
# Upper bounds stop one tool call from fanning out into unbounded load on the
# free public upstreams. Nominatim's usage policy attributes that load to our
# User-Agent, so an unbounded published server spends our reputation, not just
# our latency budget.
MAX_MINUTES = 120  # a 2-hour walk catchment already spans ~10 km
MAX_CATEGORIES = 9  # == len(AmenityEnum); duplicates add no information
MAX_RADIUS_M = 5000  # 5 km search radius — bounds Overpass query size

Latitude = Annotated[
    float, Field(ge=-90, le=90, description="Latitude in decimal degrees [-90, 90].")
]
Longitude = Annotated[
    float, Field(ge=-180, le=180, description="Longitude in decimal degrees [-180, 180].")
]
Minutes = Annotated[
    int,
    Field(
        ge=1,
        le=MAX_MINUTES,
        description=f"Travel-time budget in minutes (1-{MAX_MINUTES}).",
    ),
]
RadiusM = Annotated[
    float,
    Field(
        gt=0,
        le=MAX_RADIUS_M,
        description=f"Search radius in metres (0-{MAX_RADIUS_M}).",
    ),
]
CategoryList = Annotated[
    list[AmenityEnum],
    Field(
        max_length=MAX_CATEGORIES,
        description=f"POI categories to query (enum-constrained, max {MAX_CATEGORIES}).",
    ),
]


def bbox_order_error(min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> str | None:
    """Return why this bounding box is degenerate, or ``None`` if well-formed.

    A cross-field rule cannot be expressed as an ``Annotated`` scalar bound, so
    tools must call this explicitly *before* spending an upstream request — the
    per-field ranges above pass happily on a box whose corners are swapped.

    Returns a message rather than raising so this module stays free of any
    transport/protocol dependency; the caller decides how to surface it. The
    mirrored validator on :class:`BBoxSummaryResult` is the postcondition to
    this precondition.
    """
    if min_lat > max_lat:
        return f"min_lat ({min_lat}) must be <= max_lat ({max_lat})"
    if min_lon > max_lon:
        return f"min_lon ({min_lon}) must be <= max_lon ({max_lon})"
    return None


class GeoPoint(BaseModel):
    """A WGS84 coordinate."""

    model_config = ConfigDict(extra="forbid")

    lat: Latitude
    lon: Longitude


class CategoryCount(BaseModel):
    """Count of POIs in a single category."""

    model_config = ConfigDict(extra="forbid")

    category: str
    count: int = Field(..., ge=0)


class POI(BaseModel):
    """A single point of interest."""

    model_config = ConfigDict(extra="forbid")

    lat: Latitude
    lon: Longitude
    category: str
    name: str | None = None


class IsochroneResult(GeoPoint):
    """Reachable area polygon within a time budget.

    ``polygon`` is a list of ``[lon, lat]`` rings (GeoJSON-like order); ``area_m2``
    is the spherical polygon area in square meters.
    """

    mode: str
    minutes: int = Field(..., ge=0)
    polygon: list[list[float]]
    area_m2: float = Field(..., ge=0.0)


class POIsResult(GeoPoint):
    """POIs within ``radius_m`` of a point."""

    radius_m: float = Field(..., gt=0.0)
    total: int = Field(..., ge=0)
    pois: list[POI]


class BBoxSummaryResult(BaseModel):
    """Counts of key amenities inside a bounding box (light density helper).

    Coordinates follow GeoJSON axis order: (min_lat, min_lon) is the
    south-west corner, (max_lat, max_lon) the north-east corner.
    """

    model_config = ConfigDict(extra="forbid")

    min_lat: Latitude
    min_lon: Longitude
    max_lat: Latitude
    max_lon: Longitude
    total: int = Field(..., ge=0)
    by_category: list[CategoryCount]

    @model_validator(mode="after")
    def _check_bbox(self) -> BBoxSummaryResult:
        if self.min_lat > self.max_lat:
            raise ValueError("min_lat must be <= max_lat")
        if self.min_lon > self.max_lon:
            raise ValueError("min_lon must be <= max_lon")
        return self
