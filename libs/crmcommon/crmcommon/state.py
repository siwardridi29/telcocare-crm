"""Dapr State Management (composant ``crm-state`` = Redis) pour des données TEMPORAIRES uniquement.

Les données métier restent dans PostgreSQL. Si Redis est indisponible, le service continue :
la lecture renvoie ``None`` et l'écriture est ignorée.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from .config import settings

log = logging.getLogger(__name__)
_memory: dict[str, Any] = {}  # utilisé seulement quand Dapr est désactivé (tests)


def _url(key: str = "") -> str:
    base = f"{settings.dapr_base}/state/{settings.state_store}"
    return f"{base}/{quote(key, safe='')}" if key else base


def get_state(key: str) -> Any | None:
    if not settings.dapr_enabled:
        return _memory.get(key)
    try:
        r = httpx.get(_url(key), timeout=2.0)
        r.raise_for_status()
        return r.json() if r.status_code == 200 and r.content else None
    except Exception as exc:
        log.warning("State store indisponible (lecture) : %s", exc)
        return None


def save_state(key: str, value: Any, ttl_seconds: int) -> bool:
    if not settings.dapr_enabled:
        _memory[key] = value
        return True
    try:
        body = [{"key": key, "value": value, "metadata": {"ttlInSeconds": str(ttl_seconds)}}]
        httpx.post(_url(), json=body, timeout=2.0).raise_for_status()
        return True
    except Exception as exc:
        log.warning("State store indisponible (écriture) : %s", exc)
        return False


def delete_state(key: str) -> None:
    if not settings.dapr_enabled:
        _memory.pop(key, None)
        return
    try:
        httpx.delete(_url(key), timeout=2.0).raise_for_status()
    except Exception as exc:
        log.warning("State store indisponible (suppression) : %s", exc)
