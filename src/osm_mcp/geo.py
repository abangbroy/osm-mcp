"""Pure spherical-geometry helpers (no I/O).

Used by the OSRM isochrone (radial sampling + polygon area) and reused by the
Overpass polygon filter. Standard small-distance spherical approximations.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(
    lat1: float, lon1: float, lat2: float, lon2: float, radius_m: float = EARTH_RADIUS_M
) -> float:
    """Great-circle distance between two points in metres (straight-line proxy)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * radius_m * math.asin(min(1.0, math.sqrt(a)))


def destination_point(
    lat: float, lon: float, bearing_deg: float, distance_m: float
) -> tuple[float, float]:
    """Destination coordinate given a start, bearing, and distance (great-circle).

    Returns ``(lat, lon)`` in decimal degrees.
    """
    if distance_m == 0.0:
        return lat, lon
    d_over_r = distance_m / EARTH_RADIUS_M
    lat_r = math.radians(lat)
    lon_r = math.radians(lon)
    brg = math.radians(bearing_deg)

    sin_lat2 = math.sin(lat_r) * math.cos(d_over_r) + math.cos(lat_r) * math.sin(
        d_over_r
    ) * math.cos(brg)
    lat2 = math.asin(max(-1.0, min(1.0, sin_lat2)))
    lon2 = lon_r + math.atan2(
        math.sin(brg) * math.sin(d_over_r) * math.cos(lat_r),
        math.cos(d_over_r) - math.sin(lat_r) * sin_lat2,
    )
    return math.degrees(lat2), (math.degrees(lon2) + 540.0) % 360.0 - 180.0


def spherical_polygon_area(
    ring_lonlat: list[list[float]], radius_m: float = EARTH_RADIUS_M
) -> float:
    """Spherical polygon area in square metres (Chamberlain-Duquette formula).

    ``ring_lonlat`` is a list of ``[lon, lat]`` pairs; open or closed rings are
    both accepted. Returns ``0.0`` for degenerate (< 3 vertex) polygons.
    """
    n = len(ring_lonlat)
    if n < 3:
        return 0.0
    closed = ring_lonlat if ring_lonlat[0] == ring_lonlat[-1] else ring_lonlat + [ring_lonlat[0]]
    total = 0.0
    for i in range(len(closed) - 1):
        lon1, lat1 = closed[i]
        lon2, lat2 = closed[i + 1]
        total += math.radians(lon2 - lon1) * (
            2.0 + math.sin(math.radians(lat1)) + math.sin(math.radians(lat2))
        )
    return abs(total * radius_m * radius_m / 2.0)


def sample_radial_points(
    lat: float,
    lon: float,
    bearings: Iterable[float],
    radii_m: Iterable[float],
) -> list[tuple[float, float, float, float]]:
    """Cartesian product of bearings x radii around ``(lat, lon)``.

    Returns ``(bearing, radius, lat, lon)`` tuples ordered bearing-major then
    radius-major, suitable for OSRM ``table`` destination ordering.
    """
    bearings = list(bearings)
    radii_m = list(radii_m)
    samples: list[tuple[float, float, float, float]] = []
    for bearing in bearings:
        for radius in radii_m:
            plat, plon = destination_point(lat, lon, bearing, radius)
            samples.append((bearing, radius, plat, plon))
    return samples


def circle_ring(lat: float, lon: float, radius_m: float, n: int = 24) -> list[list[float]]:
    """Circular polygon ring of ``n`` points around ``(lat, lon)``.

    Returns ``[lon, lat]`` pairs (GeoJSON-like axis order) matching the
    convention used by the isochrone polygon and the Overpass ``(poly:)``
    filter. Used to approximate a radius search as an Overpass polygon query.
    """
    return [
        [
            destination_point(lat, lon, 360.0 * i / n, radius_m)[1],  # lon
            destination_point(lat, lon, 360.0 * i / n, radius_m)[0],  # lat
        ]
        for i in range(n)
    ]
