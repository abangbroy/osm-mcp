"""Upstream HTTP clients (Nominatim, Overpass, OSRM) + shared error types."""

from __future__ import annotations

from osm_mcp.retry import TRANSIENT_STATUS, UpstreamError  # noqa: F401 (re-export)


class GeocodeError(UpstreamError):
    """Nominatim geocoding failure (no result, non-200, or timeout)."""


class IsochroneError(UpstreamError):
    """OSRM isochrone computation failure."""


class OverpassError(UpstreamError):
    """Overpass POI query failure."""


from .nominatim import NominatimClient  # noqa: E402  (re-export after error defs)

__all__ = [
    "UpstreamError",
    "TRANSIENT_STATUS",
    "GeocodeError",
    "IsochroneError",
    "OverpassError",
    "NominatimClient",
]
