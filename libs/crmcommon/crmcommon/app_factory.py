"""Fabrique d'application FastAPI standardisée pour tous les microservices."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .config import settings
from .db import db
from .logging_setup import setup_logging
from .metrics import EVENT_PROCESSING, EVENTS_CONSUMED, MetricsMiddleware
from .outbox import ProcessedEvent, Relay
from .telemetry import setup_tracing

Handler = Callable[[dict[str, Any]], None]


class ForwardedPrefixMiddleware:
    """Swagger (/docs) fonctionne derrière le reverse proxy (/api/<service>/docs)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            for name, value in scope.get("headers", []):
                if name == b"x-forwarded-prefix":
                    scope["root_path"] = value.decode("latin-1").rstrip("/")
                    break
        await self.app(scope, receive, send)


def _handle_once(handler: Handler, data: dict[str, Any], consumer: str) -> bool:
    """Traite l'événement et note son identifiant dans la même transaction ; False si déjà traité."""
    event_id = data.get("event_id") if isinstance(data, dict) else None
    with db.session() as s:
        if event_id:
            if s.get(ProcessedEvent, (event_id, consumer)):
                return False
            s.add(ProcessedEvent(event_id=event_id, consumer=consumer))
            s.flush()
        handler(data)
    return True


def create_app(
    service_name: str,
    *,
    version: str = "1.0.0",
    metadata=None,
    subscriptions: dict[str, Handler] | None = None,
    on_startup: Callable[[], None] | None = None,
    description: str = "",
) -> FastAPI:
    settings.service_name = service_name
    logger = setup_logging(service_name, settings.log_level)
    subscriptions = subscriptions or {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if metadata is not None:
            db.init(metadata)
        if on_startup:
            on_startup()
        relay = Relay() if metadata is not None and settings.dapr_enabled else None
        if relay:
            relay.start()
        logger.info("Service %s démarré (v%s)", service_name, version)
        yield
        if relay:
            relay.stop()
        logger.info("Service %s arrêté", service_name)

    app = FastAPI(title=f"TelcoCare CRM - {service_name}", version=version, description=description, lifespan=lifespan)
    app.add_middleware(MetricsMiddleware, service=service_name)
    app.add_middleware(ForwardedPrefixMiddleware)
    setup_tracing(app, service_name)

    # ---------- Sondes Kubernetes ----------
    @app.get("/health/live", tags=["ops"])
    def live():
        return {"status": "alive", "service": service_name}

    @app.get("/health/ready", tags=["ops"])
    def ready():
        if metadata is not None and not db.ping():
            return JSONResponse({"status": "not-ready", "reason": "database"}, status_code=503)
        return {"status": "ready", "service": service_name}

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # ---------- Abonnements Dapr pub/sub ----------
    @app.get("/dapr/subscribe", include_in_schema=False)
    def dapr_subscribe():
        return [
            {
                "pubsubname": settings.pubsub_name,
                "topic": topic,
                "route": f"/events/{topic}",
                "deadLetterTopic": "crm.deadletter",
            }
            for topic in subscriptions
        ]

    @app.post("/events/{topic}", include_in_schema=False)
    async def on_event(topic: str, request: Request):
        handler = subscriptions.get(topic)
        if handler is None:
            return JSONResponse({"status": "DROP"})
        body = await request.json()
        data = body.get("data", body) if isinstance(body, dict) else body
        start = time.perf_counter()
        try:
            if metadata is None:
                handler(data)
                done = True
            else:
                done = _handle_once(handler, data, service_name)
            EVENTS_CONSUMED.labels(service_name, topic, "ok" if done else "duplicate").inc()
            return {"status": "SUCCESS"}
        except Exception:
            EVENTS_CONSUMED.labels(service_name, topic, "error").inc()
            logging.getLogger(service_name).exception("Erreur de traitement de %s", topic)
            # RETRY : Dapr réessaie selon la politique de résilience, puis dead-letter.
            return JSONResponse({"status": "RETRY"}, status_code=500)
        finally:
            EVENT_PROCESSING.labels(service_name, topic).observe(time.perf_counter() - start)

    return app


def dispatch(app: FastAPI, topic: str, data: dict[str, Any]):
    """Utilitaire de test : simule la livraison d'un événement par Dapr."""
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        return c.post(f"/events/{topic}", json={"data": data})
