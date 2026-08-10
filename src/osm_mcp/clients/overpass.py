"""Async Overpass client (POIs inside an isochrone polygon).

The Overpass QL is constructed SERVER-SIDE from :data:`AMENITY_TAGS`, keyed by
:class:`AmenityEnum`. Callers only ever pass enum values + a float-validated
polygon ring — there is no free-text Overpass QL surface to inject.
"""

from __future__ import annotations

import httpx

from osm_mcp.cache import RateLimiter, TTLCacheWrapper, guarded, make_key
from osm_mcp.enums import AmenityEnum
from osm_mcp.models import POI, CategoryCount
from osm_mcp.retry import DEFAULT_RETRY, RetryPolicy, parse_retry_after

from . import OverpassError

# Fixed enum -> OSM tag map. Adding a category = edit this map only.
AMENITY_TAGS: dict[AmenityEnum, list[str]] = {
    AmenityEnum.cafe: ["amenity=cafe"],
    AmenityEnum.restaurant: ["amenity=restaurant", "amenity=fast_food"],
    AmenityEnum.retail: ["shop"],
    AmenityEnum.transit: [
        "public_transport=platform",
        "railway=station",
        "railway=tram_stop",
        "highway=bus_stop",
    ],
    AmenityEnum.school: ["amenity=school", "amenity=university"],
    AmenityEnum.attraction: ["tourism=museum", "tourism=attraction", "tourism=artwork"],
    AmenityEnum.accommodation: [
        "tourism=hotel",
        "tourism=hostel",
        "tourism=apartment",
        "tourism=guest_house",
    ],
    AmenityEnum.bank: ["amenity=bank", "amenity=atm"],
    AmenityEnum.healthcare: ["amenity=hospital", "amenity=clinic", "amenity=pharmacy"],
}

_TIMEOUT = 25  # Overpass server-side timeout (seconds)

# Fixed, server-side tags for the junction-density proxy (street-network
# intersection density). Callers never supply these.
JUNCTION_TAGS: list[str] = [
    "highway=traffic_signals",
    "highway=crossing",
    "railway=level_crossing",
]


def _tag_to_filter(tag_expr: str) -> str:
    """Convert ``key`` or ``key=value`` to an Overpass bracket filter."""
    key, sep, value = tag_expr.partition("=")
    if sep:
        return f'["{key}"="{value}"]'
    return f'["{key}"]'


def _poly_string(ring: list[list[float]]) -> str:
    # Overpass `(poly:...)` expects latitude-then-longitude order. The isochrone
    # ring is stored GeoJSON-style as [lon, lat], so emit lat first.
    return " ".join(f"{lat} {lon}" for lon, lat in ring)


def _build_query_from_tags(ring: list[list[float]], tag_exprs: list[str]) -> str:
    poly = _poly_string(ring)
    clauses: list[str] = []
    seen: set[str] = set()
    for tag_expr in tag_exprs:
        clause = f'  nwr{_tag_to_filter(tag_expr)}(poly:"{poly}");'
        if clause not in seen:
            seen.add(clause)
            clauses.append(clause)
    body = "\n".join(clauses)
    return f"[out:json][timeout:{_TIMEOUT}];\n(\n{body}\n);\nout center tags;\n"


def _build_bbox_query(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    tag_exprs: list[str],
) -> str:
    # Overpass bbox order is (south, west, north, east) = (min_lat, min_lon, max_lat, max_lon).
    bbox = f"{min_lat},{min_lon},{max_lat},{max_lon}"
    clauses: list[str] = []
    seen: set[str] = set()
    for tag_expr in tag_exprs:
        clause = f"  nwr{_tag_to_filter(tag_expr)}({bbox});"
        if clause not in seen:
            seen.add(clause)
            clauses.append(clause)
    body = "\n".join(clauses)
    return f"[out:json][timeout:{_TIMEOUT}];\n(\n{body}\n);\nout center tags;\n"


def _infer_category(tags: dict, categories: list[AmenityEnum]) -> str | None:
    """First category whose tag set matches the element's OSM tags."""
    for category in categories:
        for tag_expr in AMENITY_TAGS.get(category, []):
            key, sep, value = tag_expr.partition("=")
            if key in tags and (not sep or tags.get(key) == value):
                return category.value
    return None


class OverpassClient:
    """Async Overpass client returning flat POIs inside a polygon ring."""

    def __init__(
        self,
        base_url: str,
        user_agent: str,
        *,
        timeout: float = 25.0,
        transport: httpx.AsyncBaseTransport | None = None,
        cache: TTLCacheWrapper | None = None,
        rate_limiter: RateLimiter | None = None,
        retry: RetryPolicy | None = DEFAULT_RETRY,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"User-Agent": user_agent},
            timeout=timeout,
            transport=transport,
        )
        self._host = httpx.URL(base_url).host
        self._cache = cache
        self._rate_limiter = rate_limiter
        self._retry = retry

    async def aclose(self) -> None:
        await self._client.aclose()

    def _guarded(self, key: str, fetch):
        """Cache + rate-limit (per attempt) + optional retry around ``fetch``."""
        return guarded(self._cache, self._rate_limiter, key, self._host, fetch, retry=self._retry)

    async def _post_ql(self, query: str) -> list[dict]:
        """POST a server-built QL string and return the parsed ``elements`` list.

        Shared by polygon and bbox queries. The cache key is the query string
        itself, so identical queries (whatever their region shape) share a result.
        """

        async def fetch() -> list[dict]:
            try:
                # Form-encoded `data=` is the universally-compatible Overpass POST form.
                resp = await self._client.post(
                    "/api/interpreter",
                    data={"data": query},
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                resp.raise_for_status()
            except httpx.TimeoutException as exc:
                raise OverpassError("Overpass timeout while fetching POIs", timeout=True) from exc
            except httpx.HTTPStatusError as exc:
                raise OverpassError(
                    f"Overpass request failed: {exc}",
                    status_code=exc.response.status_code,
                    retry_after_seconds=parse_retry_after(exc.response.headers),
                ) from exc
            except httpx.HTTPError as exc:
                raise OverpassError(f"Overpass request failed: {exc}") from exc

            data = resp.json()
            if (
                not isinstance(data, dict)
                or "elements" not in data
                or not isinstance(data["elements"], list)
            ):
                raise OverpassError("Overpass response missing 'elements'")
            return data["elements"]

        key = make_key("OverpassClient.post_ql", (query,), {})
        return await self._guarded(key, fetch)

    async def _run_query(self, ring: list[list[float]], tag_exprs: list[str]) -> list[dict]:
        """POI query inside a polygon ring."""
        if not tag_exprs:
            return []
        return await self._post_ql(_build_query_from_tags(ring, tag_exprs))

    async def _run_bbox_query(
        self,
        min_lat: float,
        min_lon: float,
        max_lat: float,
        max_lon: float,
        tag_exprs: list[str],
    ) -> list[dict]:
        """POI query inside a bounding box (south, west, north, east)."""
        if not tag_exprs:
            return []
        return await self._post_ql(_build_bbox_query(min_lat, min_lon, max_lat, max_lon, tag_exprs))

    async def junction_count(self, ring: list[list[float]]) -> int:
        """Count street-network junction/signal nodes inside ``ring`` (density proxy)."""
        elements = await self._run_query(ring, JUNCTION_TAGS)
        return len(elements)

    async def pois_in_polygon(
        self, ring: list[list[float]], categories: list[AmenityEnum]
    ) -> list[POI]:
        """Return POIs inside ``ring`` for the given enum-constrained ``categories``."""
        elements = await self._run_query(
            ring, [t for c in categories for t in AMENITY_TAGS.get(c, [])]
        )

        pois: list[POI] = []
        for el in elements:
            if not isinstance(el, dict) or "tags" not in el:
                continue
            tags = el.get("tags") or {}
            if "lat" in el and "lon" in el:
                lat, lon = float(el["lat"]), float(el["lon"])
            elif (
                isinstance(el.get("center"), dict)
                and "lat" in el["center"]
                and "lon" in el["center"]
            ):
                lat, lon = float(el["center"]["lat"]), float(el["center"]["lon"])
            else:
                continue
            category = _infer_category(tags, categories)
            if category is None:
                continue
            pois.append(POI(lat=lat, lon=lon, category=category, name=tags.get("name")))
        return pois

    async def counts_in_bbox(
        self,
        min_lat: float,
        min_lon: float,
        max_lat: float,
        max_lon: float,
        categories: list[AmenityEnum],
    ) -> list[CategoryCount]:
        """Count POIs per requested category inside the bounding box.

        Bounding-box order is ``(min_lat, min_lon, max_lat, max_lon)`` =
        (south, west, north, east). Each element is counted once under the first
        matching category (consistent with :meth:`pois_in_polygon`).
        """
        tag_exprs = [t for c in categories for t in AMENITY_TAGS.get(c, [])]
        elements = await self._run_bbox_query(min_lat, min_lon, max_lat, max_lon, tag_exprs)
        counts: dict[str, int] = {}
        for el in elements:
            if not isinstance(el, dict) or "tags" not in el:
                continue
            category = _infer_category(el.get("tags") or {}, categories)
            if category is None:
                continue
            counts[category] = counts.get(category, 0) + 1
        return [CategoryCount(category=c.value, count=counts.get(c.value, 0)) for c in categories]
