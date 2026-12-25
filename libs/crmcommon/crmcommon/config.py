"""Configuration lue depuis les variables d'environnement (ConfigMap / Secret Kubernetes)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    service_name: str = field(default_factory=lambda: os.getenv("SERVICE_NAME", "crm-service"))
    environment: str = field(default_factory=lambda: os.getenv("ENVIRONMENT", "dev"))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))

    # Dapr
    dapr_enabled: bool = field(default_factory=lambda: _bool("DAPR_ENABLED", True))
    dapr_http_port: int = field(default_factory=lambda: int(os.getenv("DAPR_HTTP_PORT", "3500")))
    pubsub_name: str = field(default_factory=lambda: os.getenv("PUBSUB_NAME", "crm-pubsub"))
    state_store: str = field(default_factory=lambda: os.getenv("STATE_STORE", "crm-state"))
    demo_mode: bool = field(default_factory=lambda: _bool("DEMO_MODE", False))
    secret_store: str = field(default_factory=lambda: os.getenv("SECRET_STORE", "kubernetes"))
    db_secret_name: str = field(default_factory=lambda: os.getenv("DB_SECRET_NAME", ""))

    # Base de données
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", ""))

    # Observabilité
    otel_enabled: bool = field(default_factory=lambda: _bool("OTEL_ENABLED", True))
    otel_endpoint: str = field(
        default_factory=lambda: os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317")
    )

    # Sécurité
    auth_enabled: bool = field(default_factory=lambda: _bool("AUTH_ENABLED", False))
    keycloak_url: str = field(default_factory=lambda: os.getenv("KEYCLOAK_URL", "http://keycloak:8080"))
    keycloak_realm: str = field(default_factory=lambda: os.getenv("KEYCLOAK_REALM", "telcocare"))

    @property
    def dapr_base(self) -> str:
        return f"http://127.0.0.1:{self.dapr_http_port}/v1.0"


settings = Settings()


def reload_settings() -> Settings:
    """Relit l'environnement (utile pour les tests)."""
    global settings
    fresh = Settings()
    settings.__dict__.update(fresh.__dict__)
    return settings
