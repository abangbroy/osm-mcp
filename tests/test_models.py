"""Tests for enums, Pydantic models, and config.

Covers the coordinate-range, radius, bbox, and enum-category guardrails.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from osm_mcp import enums
from osm_mcp.config import Settings
from osm_mcp.models import (
    POI,
    BBoxSummaryResult,
    CategoryCount,
    GeoPoint,
    IsochroneResult,
    POIsResult,
    bbox_order_error,
)

# --- enums -----------------------------------------------------------------


def test_mode_enum_values() -> None:
    assert {m.value for m in enums.ModeEnum} == {"walk", "drive", "transit"}


def test_amenity_enum_includes_core_categories() -> None:
    values = {a.value for a in enums.AmenityEnum}
    for required in (
        "cafe",
        "restaurant",
        "retail",
        "transit",
        "school",
        "attraction",
        "accommodation",
        "bank",
        "healthcare",
    ):
        assert required in values


def test_amenity_enum_rejects_free_text() -> None:
    with pytest.raises(ValueError):
        enums.AmenityEnum("malicious'--injection")


# --- GeoPoint coordinate guardrails ---------------------------------------


def test_geopoint_valid() -> None:
    p = GeoPoint(lat=3.1579, lon=101.7116)
    assert p.lat == pytest.approx(3.1579)
    assert p.lon == pytest.approx(101.7116)


@pytest.mark.parametrize("bad_lat", [-90.1, 90.1, 200])
def test_geopoint_rejects_invalid_latitude(bad_lat: float) -> None:
    with pytest.raises(ValidationError):
        GeoPoint(lat=bad_lat, lon=0.0)


@pytest.mark.parametrize("bad_lon", [-180.1, 180.1, 360])
def test_geopoint_rejects_invalid_longitude(bad_lon: float) -> None:
    with pytest.raises(ValidationError):
        GeoPoint(lat=0.0, lon=bad_lon)


# --- result models round-trip ---------------------------------------------


def test_isochrone_result() -> None:
    r = IsochroneResult(
        lat=3.15,
        lon=101.71,
        mode="walk",
        minutes=10,
        polygon=[[101.70, 3.14], [101.72, 3.14], [101.72, 3.16], [101.70, 3.16]],
        area_m2=500_000.0,
    )
    assert r.area_m2 == pytest.approx(500_000.0)
    assert r.mode == "walk"


def test_poi_model() -> None:
    poi = POI(lat=3.15, lon=101.71, category="cafe", name="X Cafe")
    assert poi.category == "cafe"
    assert poi.name == "X Cafe"


def test_pois_result() -> None:
    r = POIsResult(
        lat=3.15,
        lon=101.71,
        radius_m=500.0,
        total=2,
        pois=[
            POI(lat=3.15, lon=101.71, category="cafe"),
            POI(lat=3.151, lon=101.711, category="retail"),
        ],
    )
    assert r.total == 2
    assert r.radius_m == pytest.approx(500.0)
    assert len(r.pois) == 2


def test_bbox_summary_result() -> None:
    r = BBoxSummaryResult(
        min_lat=3.14,
        min_lon=101.70,
        max_lat=3.16,
        max_lon=101.72,
        total=5,
        by_category=[CategoryCount(category="cafe", count=5)],
    )
    assert r.total == 5
    assert r.by_category[0].count == 5


def test_bbox_summary_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        BBoxSummaryResult(
            min_lat=3.16,
            min_lon=101.72,
            max_lat=3.14,  # max < min -> invalid
            max_lon=101.70,
            total=0,
            by_category=[],
        )


def test_bbox_summary_rejects_inverted_longitude_alone() -> None:
    """Latitude ordered, longitude not — exercises the second postcondition branch."""
    with pytest.raises(ValidationError):
        BBoxSummaryResult(
            min_lat=3.14,
            min_lon=101.72,
            max_lat=3.16,
            max_lon=101.70,  # max < min -> invalid
            total=0,
            by_category=[],
        )


# --- config ----------------------------------------------------------------


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    # Clear any local .env interference.
    for key in ("NOMINATIM_BASE_URL", "OVERPASS_BASE_URL", "OSRM_BASE_URL", "USER_AGENT"):
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=None)
    assert s.nominatim_base_url.startswith("http")
    assert s.cache_maxsize > 0
    assert s.rate_limit_min_interval_seconds > 0


def test_settings_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER_AGENT", "test-agent/1.0")
    monkeypatch.setenv("CACHE_MAXSIZE", "512")
    s = Settings(_env_file=None)
    assert s.user_agent == "test-agent/1.0"
    assert s.cache_maxsize == 512


# --- bbox ordering precondition --------------------------------------------


@pytest.mark.parametrize(
    "min_lat,min_lon,max_lat,max_lon",
    [
        (3.14, 101.70, 3.16, 101.72),  # normal
        (3.15, 101.71, 3.15, 101.71),  # zero-area but ordered
        (-90.0, -180.0, 90.0, 180.0),  # whole world
    ],
)
def test_bbox_order_error_accepts_well_ordered(
    min_lat: float, min_lon: float, max_lat: float, max_lon: float
) -> None:
    assert bbox_order_error(min_lat, min_lon, max_lat, max_lon) is None


def test_bbox_order_error_reports_inverted_latitude() -> None:
    msg = bbox_order_error(3.16, 101.70, 3.14, 101.72)
    assert msg is not None
    assert "min_lat" in msg and "max_lat" in msg


def test_bbox_order_error_reports_inverted_longitude() -> None:
    msg = bbox_order_error(3.14, 101.72, 3.16, 101.70)
    assert msg is not None
    assert "min_lon" in msg and "max_lon" in msg
