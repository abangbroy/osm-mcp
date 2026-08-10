"""Async Nominatim client (forward + reverse geocoding).

Implements OSM Nominatim usage policy: sends a descriptive ``User-Agent`` and
one result per forward query. Errors are mapped to :class:`GeocodeError`.
"""

from __future__ import annotations

import httpx

from osm_mcp.cache import RateLimiter, TTLCacheWrapper, guarded, make_key
from osm_mcp.models import GeoPoint
from osm_mcp.retry import DEFAULT_RETRY, RetryPolicy, parse_retry_after

from . import GeocodeError


class NominatimClient:
    """Thin async wrapper over the Nominatim /search and /reverse endpoints."""

    def __init__(
        self,
        base_url: str,
        user_agent: str,
        *,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        cache: TTLCacheWrapper | None = None,
        rate_limiter: RateLimiter | None = None,
        retry: RetryPolicy | None = DEFAULT_RETRY,
    ) -> None:
        headers = {"User-Agent": user_agent}
        self._client = httpx.AsyncClient(
            base_url=base_url, headers=headers, timeout=timeout, transport=transport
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

    async def geocode(self, query: str) -> GeoPoint:
        """Forward geocode ``query`` to a single :class:`GeoPoint`.

        Raises :class:`GeocodeError` on no results, non-200, or timeout.
        """

        async def fetch() -> GeoPoint:
            try:
                resp = await self._client.get(
                    "/search",
                    params={"q": query, "format": "json", "limit": "1"},
                )
                resp.raise_for_status()
            except httpx.TimeoutException as exc:
                raise GeocodeError(f"Nominatim timeout for query {query!r}", timeout=True) from exc
            except httpx.HTTPStatusError as exc:
                raise GeocodeError(
                    f"Nominatim request failed for query {query!r}: {exc}",
                    status_code=exc.response.status_code,
                    retry_after_seconds=parse_retry_after(exc.response.headers),
                ) from exc
            except httpx.HTTPError as exc:
                raise GeocodeError(f"Nominatim request failed for query {query!r}: {exc}") from exc

            data = resp.json()
            if not data:
                raise GeocodeError(f"No results for query {query!r}")
            hit = data[0]
            return GeoPoint(lat=float(hit["lat"]), lon=float(hit["lon"]))

        key = make_key("NominatimClient.geocode", (query,), {})
        return await self._guarded(key, fetch)

    async def reverse_geocode(self, lat: float, lon: float) -> str:
        """Reverse geocode a coordinate to a Nominatim ``display_name`` string."""

        async def fetch() -> str:
            try:
                resp = await self._client.get(
                    "/reverse",
                    params={"lat": str(lat), "lon": str(lon), "format": "json"},
                )
                resp.raise_for_status()
            except httpx.TimeoutException as exc:
                raise GeocodeError(f"Nominatim timeout for ({lat}, {lon})", timeout=True) from exc
            except httpx.HTTPStatusError as exc:
                raise GeocodeError(
                    f"Nominatim request failed for ({lat}, {lon}): {exc}",
                    status_code=exc.response.status_code,
                    retry_after_seconds=parse_retry_after(exc.response.headers),
                ) from exc
            except httpx.HTTPError as exc:
                raise GeocodeError(f"Nominatim request failed for ({lat}, {lon}): {exc}") from exc

            data = resp.json()
            if not isinstance(data, dict):
                return ""
            return str(data.get("display_name") or "")

        key = make_key("NominatimClient.reverse_geocode", (lat, lon), {})
        return await self._guarded(key, fetch)
