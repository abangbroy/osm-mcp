"""Enums constraining free-text inputs to upstream queries.

Callers can only pass these enum values; the actual OSM/Overpass query
construction happens server-side (see ``clients.overpass.AMENITY_TAGS``).
This is the guardrail against free-text Overpass QL injection.
"""

from __future__ import annotations

from enum import StrEnum


class ModeEnum(StrEnum):
    """Routing mode for reachability/isochrone computation."""

    walk = "walk"
    drive = "drive"
    transit = "transit"


class AmenityEnum(StrEnum):
    """POI categories exposed to clients.

    Each value maps to a fixed set of OSM tags server-side. Adding a category
    requires editing ``clients.overpass.AMENITY_TAGS`` only — callers never
    pass raw tag expressions.
    """

    cafe = "cafe"
    restaurant = "restaurant"
    retail = "retail"
    transit = "transit"
    school = "school"
    attraction = "attraction"
    accommodation = "accommodation"
    bank = "bank"
    healthcare = "healthcare"
