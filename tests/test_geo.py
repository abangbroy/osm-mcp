"""Tests for geo.py — pure spherical geometry helpers (no network).

These underpin isochrone polygon construction and area, and are shared with the
Overpass polygon filter.
"""

from __future__ import annotations

import math

import pytest

from osm_mcp.geo import (
    circle_ring,
    destination_point,
    sample_radial_points,
    spherical_polygon_area,
)

EARTH_R = 6_371_000.0


def test_destination_point_one_degree_north() -> None:
    dist_for_1deg = math.radians(1.0) * EARTH_R
    lat, lon = destination_point(0.0, 0.0, bearing_deg=0.0, distance_m=dist_for_1deg)
    assert lat == pytest.approx(1.0, abs=1e-6)
    assert lon == pytest.approx(0.0, abs=1e-6)


def test_destination_point_east_at_equator() -> None:
    dist_for_1deg = math.radians(1.0) * EARTH_R
    lat, lon = destination_point(0.0, 0.0, bearing_deg=90.0, distance_m=dist_for_1deg)
    assert lat == pytest.approx(0.0, abs=1e-6)
    assert lon == pytest.approx(1.0, abs=1e-6)


def test_destination_point_zero_distance_is_identity() -> None:
    lat, lon = destination_point(3.15, 101.71, bearing_deg=45.0, distance_m=0.0)
    assert lat == pytest.approx(3.15)
    assert lon == pytest.approx(101.71)


def test_spherical_polygon_area_small_circle_approx_pi_r2() -> None:
    # 72-point circle of radius 1000 m around (3, 101); area ~ pi * r^2.
    radius = 1000.0
    pts = [destination_point(3.0, 101.0, b, radius) for b in (i * 5.0 for i in range(72))]
    ring = [[lon, lat] for (lat, lon) in pts]
    area = spherical_polygon_area(ring)
    assert area == pytest.approx(math.pi * radius**2, rel=2e-3)


def test_spherical_polygon_area_degenerate_is_zero() -> None:
    assert spherical_polygon_area([]) == 0.0
    assert spherical_polygon_area([[101.0, 3.0]]) == 0.0
    assert spherical_polygon_area([[101.0, 3.0], [101.1, 3.0]]) == 0.0


def test_spherical_polygon_area_closed_or_open_ring_same() -> None:
    ring = [[101.0, 3.0], [101.1, 3.0], [101.1, 3.1], [101.0, 3.1]]
    closed = ring + [ring[0]]
    assert spherical_polygon_area(ring) == pytest.approx(spherical_polygon_area(closed))


def test_sample_radial_points_count_and_order() -> None:
    bearings = [0.0, 90.0, 180.0]
    radii = [100.0, 200.0]
    samples = sample_radial_points(0.0, 0.0, bearings, radii)
    assert len(samples) == 6
    # Each sample is (bearing, radius, lat, lon).
    b, r, lat, lon = samples[0]
    assert b == 0.0 and r == 100.0
    assert lat > 0.0  # north of equator


def test_circle_ring_point_count_and_axis_order() -> None:
    ring = circle_ring(3.0, 101.0, radius_m=500.0, n=24)
    assert len(ring) == 24
    # Each vertex is [lon, lat] (GeoJSON-like), not [lat, lon].
    for vertex in ring:
        assert isinstance(vertex, list)
        assert len(vertex) == 2
        assert -180 <= vertex[0] <= 180  # lon
        assert -90 <= vertex[1] <= 90  # lat


def test_circle_ring_area_approximates_circle() -> None:
    # A 24-point ring is an inscribed polygon; its area is ~1% below pi*r^2,
    # so compare loosely against the circle area.
    radius = 1000.0
    ring = circle_ring(3.0, 101.0, radius_m=radius, n=24)
    area = spherical_polygon_area(ring)
    assert area == pytest.approx(math.pi * radius**2, rel=2e-2)
