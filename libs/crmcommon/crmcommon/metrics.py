"""Métriques Prometheus communes : méthode RED (Rate, Errors, Duration) + événements Kafka."""

from __future__ import annotations

import time

from prometheus_client import Counter, Histogram
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

HTTP_REQUESTS = Counter(
    "crm_http_requests_total",
    "Nombre de requêtes HTTP",
    ["crm_service", "method", "route", "status"],
)
HTTP_LATENCY = Histogram(
    "crm_http_request_duration_seconds",
    "Durée des requêtes HTTP",
    ["crm_service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
EVENTS_PUBLISHED = Counter(
    "crm_events_published_total",
    "Événements publiés sur Kafka via Dapr",
    ["crm_service", "topic", "status"],
)
EVENTS_CONSUMED = Counter(
    "crm_events_consumed_total",
    "Événements consommés depuis Kafka via Dapr",
    ["crm_service", "topic", "status"],
)
EVENT_PROCESSING = Histogram(
    "crm_event_processing_seconds",
    "Durée de traitement d'un événement",
    ["crm_service", "topic"],
)

_EXCLUDED = {"/metrics", "/health/live", "/health/ready"}


class MetricsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service: str):
        super().__init__(app)
        self.service = service

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in _EXCLUDED:
            return await call_next(request)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            route_path = getattr(route, "path", "unmatched")
            HTTP_REQUESTS.labels(self.service, request.method, route_path, str(status)).inc()
            HTTP_LATENCY.labels(self.service, request.method, route_path).observe(
                time.perf_counter() - start
            )
