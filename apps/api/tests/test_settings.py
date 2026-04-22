"""Unit tests for :class:`daymark_api.core.config.Settings`.

These tests are **pure pydantic** — no database, no HTTP client, no
filesystem ``.env`` loading. Every environment variable is injected via
:meth:`pytest.MonkeyPatch.setenv` and :class:`Settings` is instantiated with
``_env_file=None`` so the project's real ``.env`` never bleeds into the test
outcome.

The goal is to lock in the **fail-fast** behavior promised in the ``settings``
domain spec: a misconfigured container crashes at boot with a clear
``pydantic.ValidationError`` instead of silently loading a sync driver,
running with an empty CORS allow-list, or accepting an obviously invalid
user email.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from daymark_api.core.config import Settings

_VALID_DSN = "postgresql+asyncpg://daymark:daymark@db:5432/daymark"
_VALID_EMAIL = "renato.lagos.a@gmail.com"
_VALID_CORS = "http://localhost:3000"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Strip every Settings-relevant variable before each test.

    Without this, a shell export or a parent-process env var could silently
    satisfy a field the test was trying to leave unset, masking the real
    failure mode we're asserting on.
    """

    for var in ("DATABASE_URL", "DAYMARK_USER_EMAIL", "API_CORS_ORIGINS"):
        monkeypatch.delenv(var, raising=False)
    yield


def _set_valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Populate the three required env vars with known-good values."""

    monkeypatch.setenv("DATABASE_URL", _VALID_DSN)
    monkeypatch.setenv("DAYMARK_USER_EMAIL", _VALID_EMAIL)
    monkeypatch.setenv("API_CORS_ORIGINS", _VALID_CORS)


def test_settings_loads_with_valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Happy path: a well-formed env produces a usable ``Settings`` instance."""

    _set_valid_env(monkeypatch)

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.database_url == _VALID_DSN
    assert settings.daymark_user_email == _VALID_EMAIL
    assert settings.api_cors_origins == [_VALID_CORS]


def test_settings_parses_comma_separated_cors_origins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``API_CORS_ORIGINS`` splits on commas and trims whitespace."""

    _set_valid_env(monkeypatch)
    monkeypatch.setenv(
        "API_CORS_ORIGINS",
        "http://localhost:3000, https://daymark.app ,http://127.0.0.1:3000",
    )

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.api_cors_origins == [
        "http://localhost:3000",
        "https://daymark.app",
        "http://127.0.0.1:3000",
    ]


def test_settings_rejects_empty_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty ``DATABASE_URL`` must crash at construction."""

    _set_valid_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "   ")

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)  # type: ignore[call-arg]

    assert "DATABASE_URL" in str(excinfo.value)


def test_settings_rejects_sync_driver_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sync driver DSN (no ``+asyncpg``) must be refused."""

    _set_valid_env(monkeypatch)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://daymark:daymark@db:5432/daymark",
    )

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)  # type: ignore[call-arg]

    assert "postgresql+asyncpg://" in str(excinfo.value)


def test_settings_rejects_empty_cors_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    """``API_CORS_ORIGINS`` with no usable entries is a configuration error."""

    _set_valid_env(monkeypatch)
    monkeypatch.setenv("API_CORS_ORIGINS", "   ,  ,")

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)  # type: ignore[call-arg]

    assert "API_CORS_ORIGINS" in str(excinfo.value) or "api_cors_origins" in str(
        excinfo.value
    )


def test_settings_rejects_invalid_email(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pydantic's ``EmailStr`` enforces the shape of ``DAYMARK_USER_EMAIL``."""

    _set_valid_env(monkeypatch)
    monkeypatch.setenv("DAYMARK_USER_EMAIL", "not-a-real-email")

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)  # type: ignore[call-arg]

    assert "daymark_user_email" in str(excinfo.value).lower()
