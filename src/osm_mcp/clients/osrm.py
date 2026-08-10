"""Async OSRM client producing an isochrone (reachable-area polygon).

OSRM has no native isochrone endpoint. The documented public-methodology
approach used here:

1. Radially sample candidate destinations around the source at several radii
   (radii scaled to ``minutes`` x mode speed).
2. Query OSRM ``/table/v1/{profile}/{coords}?sources=0`` once for travel
   durations from the source to every sampled destination.
3. Per bearing, keep the farthest radius whose travel time is within the budget;
   unreachable bearings collapse to the source.
4. Build the boundary ring and compute its spherical area.

This keeps a single upstream call per isochrone and is cache/rate-limit
friendly. Transit has no OSRM profile; it falls back to ``foot`` (documented as a
known limitation — self-host a transit router for production transit isochrones).
"""

from __future__ import annotations

import httpx

from osm_mcp.cache import RateLimiter, TTLCacheWrapper, guarded, make_key
from osm_mcp.geo import destination_point, sample_radial_points, spherical_polygon_area
from osm_mcp.models import IsochroneResult
from osm_mcp.retry import DEFAULT_RETRY, RetryPolicy, parse_retry_after

from . import IsochroneError

PROFILE_MAP: dict[str, str] = {
    "walk": "foot",
    "drive": "car",
    "transit": "foot",  # no native transit profile; documented foot fallback
}

DEFAULT_SPEEDS_MPS: dict[str, float] = {
    "walk": 1.4,
    "drive": 11.0,
    "transit": 4.0,
}


class OSRMClient:
    """Async OSRM isochrone client."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        speeds: dict[str, float] | None = None,
        bearings: list[float] | None = None,
        radius_levels: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.2),
        cache: TTLCacheWrapper | None = None,
        rate_limiter: RateLimiter | None = None,
        retry: RetryPolicy | None = DEFAULT_RETRY,
    ) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)
        self._speeds = speeds or dict(DEFAULT_SPEEDS_MPS)
        self._bearings = list(bearings) if bearings is not None else [i * 30.0 for i in range(12)]
        self._radius_levels = radius_levels
        self._host = httpx.URL(base_url).host
        self._cache = cache
        self._rate_limiter = rate_limiter
        self._retry = retry

    async def aclose(self) -> None:
        await self._client.aclose()

    def _guarded(self, key: str, fetch):
        """Cache + rate-limit (per attempt) + optional retry around ``fetch``."""
        return guarded(self._cache, self._rate_limiter, key, self._host, fetch, retry=self._retry)

    def _profile(self, mode: str) -> str:
        try:
            return PROFILE_MAP[mode]
        except KeyError as exc:
            raise IsochroneError(f"Unsupported mode {mode!r}") from exc

    async def isochrone(self, lat: float, lon: float, mode: str, minutes: int) -> IsochroneResult:
        """Compute the reachable-area polygon within ``minutes`` of ``(lat, lon)``."""
        profile = self._profile(mode)

        async def fetch() -> IsochroneResult:
            speed = self._speeds.get(mode, DEFAULT_SPEEDS_MPS.get(mode, 1.4))
            budget_s = minutes * 60.0
            max_radius_m = budget_s * speed
            radii = [level * max_radius_m for level in self._radius_levels]

            samples = sample_radial_points(lat, lon, self._bearings, radii)
            coord_pairs: list[tuple[float, float]] = [(lon, lat)]
            coord_pairs.extend((plon, plat) for (_b, _r, plat, plon) in samples)
            coords_str = ";".join(f"{c[0]:.6f},{c[1]:.6f}" for c in coord_pairs)

            try:
                resp = await self._client.get(
                    f"/table/v1/{profile}/{coords_str}", params={"sources": "0"}
                )
                resp.raise_for_status()
            except httpx.TimeoutException as exc:
                raise IsochroneError(
                    f"OSRM timeout for isochrone ({lat}, {lon})", timeout=True
                ) from exc
            except httpx.HTTPStatusError as exc:
                raise IsochroneError(
                    f"OSRM request failed for isochrone ({lat}, {lon}): {exc}",
                    status_code=exc.response.status_code,
                    retry_after_seconds=parse_retry_after(exc.response.headers),
                ) from exc
            except httpx.HTTPError as exc:
                raise IsochroneError(
                    f"OSRM request failed for isochrone ({lat}, {lon}): {exc}"
                ) from exc

            data = resp.json()
            durations = self._extract_duration_row(data, expected_len=1 + len(samples))

            boundary: list[list[float]] = []
            num_radii = len(radii)
            for b_idx in range(len(self._bearings)):
                reachable_radii: list[float] = []
                for r_idx in range(num_radii):
                    sample_k = b_idx * num_radii + r_idx
                    t = durations[1 + sample_k]
                    if t is not None and t <= budget_s:
                        reachable_radii.append(radii[r_idx])
                best_r = max(reachable_radii) if reachable_radii else 0.0
                plat, plon = destination_point(lat, lon, self._bearings[b_idx], best_r)
                boundary.append([round(plon, 6), round(plat, 6)])

            area_m2 = spherical_polygon_area(boundary)
            return IsochroneResult(
                lat=lat, lon=lon, mode=mode, minutes=minutes, polygon=boundary, area_m2=area_m2
            )

        # Key on `mode`, not `profile`: several modes share one OSRM profile
        # (walk and transit both route as `foot`) but travel at different
        # speeds, so they sample different radii and yield different polygons.
        # Keying on the profile would serve one mode's result to the other.
        key = make_key("OSRMClient.isochrone", (lat, lon, mode, minutes), {})
        return await self._guarded(key, fetch)

    @staticmethod
    def _extract_duration_row(data: object, expected_len: int) -> list[float | None]:
        """Validate the table payload and return the source duration row."""
        if not isinstance(data, dict) or "durations" not in data:
            raise IsochroneError("OSRM response missing 'durations'")
        durations = data["durations"]
        if not isinstance(durations, list) or not durations or not isinstance(durations[0], list):
            raise IsochroneError("OSRM 'durations' is malformed")
        row = durations[0]
        if len(row) != expected_len:
            raise IsochroneError(f"OSRM 'durations' length {len(row)} != expected {expected_len}")
        return list(row)
