"""Aides pour les tests unitaires des services (sans Dapr, sans PostgreSQL)."""

from __future__ import annotations

import os


def test_env() -> None:
    os.environ.update(
        {
            "DAPR_ENABLED": "false",
            "OTEL_ENABLED": "false",
            "AUTH_ENABLED": "false",
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "LOG_LEVEL": "WARNING",
        }
    )
    from .config import reload_settings

    reload_settings()


def published(topic: str | None = None) -> list[dict]:
    from .events import PUBLISHED

    return [e["data"] for e in PUBLISHED if topic is None or e["topic"] == topic]


def clear_published() -> None:
    from .events import PUBLISHED

    PUBLISHED.clear()
