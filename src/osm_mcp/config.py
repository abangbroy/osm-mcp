"""Runtime configuration, read from environment via pydantic-settings.

All upstream URLs, the required Nominatim ``User-Agent``, cache sizing, and
rate-limit spacing live here so they are tunable without code changes.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven settings. See ``.env.example`` for documentation."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    nominatim_base_url: str = Field(default="https://nominatim.openstreetmap.org")
    overpass_base_url: str = Field(default="https://overpass-api.de")
    osrm_base_url: str = Field(default="https://router.project-osrm.org")

    user_agent: str = Field(
        default="osm-mcp/0.1.0 (https://github.com/abangbroy/osm-mcp)",
        description="Descriptive User-Agent; Nominatim usage policy requires this.",
    )

    cache_maxsize: int = Field(default=2048, ge=1)
    cache_ttl_seconds: int = Field(default=86_400, ge=1)
    rate_limit_min_interval_seconds: float = Field(default=1.0, ge=0.0)
    http_timeout_seconds: float = Field(default=15.0, ge=1.0)


def get_settings() -> Settings:
    """Construct a fresh ``Settings`` from the environment."""
    return Settings()
