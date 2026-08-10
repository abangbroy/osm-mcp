# Changelog

All notable changes to Open MCP Data Server are documented here.
This project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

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
