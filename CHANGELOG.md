# Changelog

All notable changes to Open MCP Data Server are documented here.
This project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Automated PyPI release on `v*` tags via Trusted Publishing, gated on the test
  suite, lint, and a tag-vs-`pyproject` version check.

### Changed
- `server.json` rewritten against the 2025-09-29 registry schema: reverse-DNS
  name `io.github.abangbroy/osm-mcp`, single-object root, required package
  `version`. The previous file would have been rejected by the registry.
- The server now advertises its own version over MCP rather than FastMCP's.
- The FastMCP instance is built by the entry point instead of at import, so
  importing `osm_mcp.server` no longer reads settings or opens HTTP clients.

### Removed
- Unused `geo.haversine_m`.

### Fixed
- **Isochrone cache served the wrong mode.** The OSRM cache key was built from
  the routing profile, but `walk` and `transit` share the `foot` profile while
  travelling at different speeds. A `transit` request could return the cached
  `walk` polygon — roughly 8x too small — with `mode` echoed back incorrectly.
  The key is now built from the mode.
- **Bounding-box ordering was validated too late.** `min_lat <= max_lat` and
  `min_lon <= max_lon` were enforced only on the result model, so a
  swapped-corner box reached Overpass — and its retries — before failing. The
  check now runs at the tool boundary, before any upstream request is spent.

## [0.1.0] — 2026-08-06

### Added
- First release. MCP server over **stdio** transport using FastMCP.
- Five geospatial tools: `geocode`, `reverse_geocode`, `pois`, `isochrone`,
  `bbox_summary` — covering the MVP scope of the project brief.
- Async upstream clients for Nominatim (geocoding), Overpass (enum-constrained
  POI queries — no free-text QL surface), and OSRM (table-based isochrone).
- TTL cache + per-host rate limiting; configurable via environment.
- Pydantic v2 typed tool I/O with coordinate-range, radius, bbox, and
  enum-category guardrails.
- Bounded retry with exponential backoff (honors `Retry-After`) for transient
  upstream failures across all three clients.
- Test suite with network-mocked upstreams (`respx`).

### Notes
- `transit` mode falls back to the OSRM `foot` profile (documented limitation:
  OSRM has no transit router).
- All upstream APIs are free-tier and shared/public; the README documents the
  caching + rate-limiting policy used to respect their usage terms.
