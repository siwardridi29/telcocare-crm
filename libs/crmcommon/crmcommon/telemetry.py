"""Traçage distribué OpenTelemetry -> OTel Collector -> Tempo/Jaeger."""

from __future__ import annotations

import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from .config import settings

log = logging.getLogger(__name__)
_configured = False


def setup_tracing(app, service: str) -> None:
    global _configured
    if not settings.otel_enabled or _configured:
        return
    try:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        resource = Resource.create(
            {
                "service.name": service,
                "service.namespace": "telcocare-crm",
                "deployment.environment": settings.environment,
            }
        )
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_endpoint, insecure=True))
        )
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health/live,health/ready,metrics")
        HTTPXClientInstrumentor().instrument()
        _configured = True
        log.info("Traçage OpenTelemetry actif vers %s", settings.otel_endpoint)
    except Exception:  # pragma: no cover - l'observabilité ne doit jamais bloquer le service
        log.exception("Initialisation OpenTelemetry impossible, poursuite sans traces")


def tracer(name: str = "telcocare"):
    return trace.get_tracer(name)
