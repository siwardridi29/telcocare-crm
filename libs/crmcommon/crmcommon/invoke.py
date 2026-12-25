"""Appels synchrones entre services via Dapr service invocation (mTLS + contrôle d'accès)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from .config import settings

# Pour les tests : fonction (app_id, method, http_method, json) -> réponse JSON
_test_handler: Callable[..., Any] | None = None


def set_test_handler(handler: Callable[..., Any] | None) -> None:
    global _test_handler
    _test_handler = handler


def invoke(app_id: str, method: str, http_method: str = "GET", json: Any = None, timeout: float = 5.0) -> Any:
    method = method.lstrip("/")
    if _test_handler is not None:
        return _test_handler(app_id, method, http_method, json)
    if not settings.dapr_enabled:
        raise RuntimeError(f"Invocation de {app_id} impossible : Dapr désactivé")
    url = f"{settings.dapr_base}/invoke/{app_id}/method/{method}"
    resp = httpx.request(http_method, url, json=json, timeout=timeout)
    resp.raise_for_status()
    return resp.json() if resp.content else None


def get_secret(key: str) -> dict[str, str]:
    """Lit un secret via le building block Dapr Secrets."""
    url = f"{settings.dapr_base}/secrets/{settings.secret_store}/{key}"
    resp = httpx.get(url, timeout=5.0)
    resp.raise_for_status()
    return resp.json()
