"""Publication d'événements métier via le building block Dapr pub/sub (composant Kafka).

En mode test (DAPR_ENABLED=false), les événements sont conservés en mémoire
dans ``PUBLISHED`` pour pouvoir être vérifiés.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from .config import settings
from .db import current_session
from .metrics import EVENTS_PUBLISHED

log = logging.getLogger(__name__)

PUBLISHED: list[dict[str, Any]] = []


def envelope(event_type: str, data: dict[str, Any]) -> dict[str, Any]:
    """Ajoute des métadonnées communes à chaque événement."""
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "source": settings.service_name,
        **data,
    }


def publish(topic: str, data: dict[str, Any]) -> dict[str, Any]:
    """Dans une transaction : l'événement part avec elle (outbox). Hors transaction : envoi immédiat."""
    payload = envelope(topic, data)
    session = current_session.get()
    if session is None:
        deliver(topic, payload)
    else:
        from .outbox import OutboxEvent

        session.add(OutboxEvent(event_id=payload["event_id"], topic=topic, payload=payload))
        session.info.setdefault("outbox", []).append(payload["event_id"])
    return payload


def deliver(topic: str, payload: dict[str, Any]) -> None:
    """Remet l'événement à Dapr, qui l'écrit dans Kafka."""
    if not settings.dapr_enabled:
        PUBLISHED.append({"topic": topic, "data": payload})
        EVENTS_PUBLISHED.labels(settings.service_name, topic, "memory").inc()
        return
    url = f"{settings.dapr_base}/publish/{settings.pubsub_name}/{topic}"
    try:
        # Le contexte de trace (traceparent) est propagé par Dapr jusqu'aux consommateurs.
        httpx.post(url, json=payload, timeout=5.0).raise_for_status()
    except Exception:
        EVENTS_PUBLISHED.labels(settings.service_name, topic, "error").inc()
        raise
    EVENTS_PUBLISHED.labels(settings.service_name, topic, "ok").inc()
    log.info("Événement publié", extra={"extra_fields": {"topic": topic, "event_id": payload["event_id"]}})
