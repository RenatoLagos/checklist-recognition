"""Application settings loaded from environment variables.

The :class:`Settings` model is the single source of truth for every piece of
runtime configuration the API needs. It reads from the process environment
(populated by Docker Compose from ``.env`` in deployment, or by
``monkeypatch.setenv`` in unit tests) and fails **loudly at boot** if anything
required is missing or malformed — so a misconfigured container crashes
immediately instead of limping along and surfacing obscure errors later.

Key design notes (see ADR-004 in the design doc):

* Async driver is enforced. Any DSN that does not start with
  ``postgresql+asyncpg://`` is rejected so we never accidentally load a sync
  driver into async code paths.
* CORS origins are parsed from a comma-separated string (the format Docker
  Compose and ``.env`` files use) into a ``list[str]``. An empty list is
  rejected — an API with no allowed origins is almost always a misconfiguration.
* ``get_settings`` is :func:`functools.lru_cache`-wrapped so the engine,
  session factory, and FastAPI dependencies all observe the same object
  identity and we don't re-parse the environment on every request.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Any

from pydantic import EmailStr, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ASYNC_DRIVER_PREFIX = "postgresql+asyncpg://"


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables.

    Attributes are lowercase Python identifiers; pydantic-settings reads them
    from the equivalent UPPER_CASE environment variable by default (e.g.
    ``database_url`` <- ``DATABASE_URL``).
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    daymark_user_email: EmailStr
    # NoDecode skips the default JSON parse for complex types so a plain
    # comma-separated string env var (API_CORS_ORIGINS=http://a,http://b)
    # reaches the mode="before" validator without exploding at the source
    # layer. Without this, pydantic-settings tries json.loads first and
    # raises SettingsError on any non-JSON input.
    api_cors_origins: Annotated[list[str], NoDecode]
    # Anthropic Claude API key for the scan engine VLM classifier
    # (``services/scan_engine/daymark_scan_engine/vlm.py``). Optional so
    # local dev / CI can boot without a key as long as no scan is
    # actually triggered — the VLM call site raises a clear error when
    # the key is missing at request time. SecretStr keeps the value out
    # of repr / log dumps. Read from env ``ANTHROPIC_API_KEY``.
    anthropic_api_key: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        """Reject empty/whitespace DSNs and non-async drivers.

        The stack is locked to ``asyncpg`` (see ADR-004). A sync DSN would
        silently load ``psycopg2`` into an async engine and deadlock the event
        loop on the first query — cheaper to crash at boot.
        """

        if not value or not value.strip():
            raise ValueError("DATABASE_URL must not be empty or whitespace.")
        if not value.startswith(_ASYNC_DRIVER_PREFIX):
            raise ValueError(
                "DATABASE_URL must use the async driver prefix "
                f"{_ASYNC_DRIVER_PREFIX!r} (got: {value!r}).",
            )
        return value

    @field_validator("api_cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: Any) -> Any:
        """Accept a comma-separated env string and split into a list.

        ``.env`` files and Docker Compose cannot serialize lists; the
        convention is ``API_CORS_ORIGINS=http://a,http://b``. If pydantic is
        already handing us a list (e.g. from a test fixture) we pass it
        through unchanged.
        """

        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("api_cors_origins")
    @classmethod
    def _require_non_empty_cors(cls, value: list[str]) -> list[str]:
        """An empty allow-list is almost always a config mistake."""

        if not value:
            raise ValueError(
                "API_CORS_ORIGINS must contain at least one origin "
                "(comma-separated string or list).",
            )
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide :class:`Settings` singleton.

    Wrapped with :func:`functools.lru_cache` so the engine, session factory,
    and every FastAPI dependency observe the same object identity. Tests that
    need a fresh instance can call ``get_settings.cache_clear()``.
    """

    return Settings()  # type: ignore[call-arg]
