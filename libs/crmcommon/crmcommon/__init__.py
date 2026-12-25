"""Socle commun des microservices TelcoCare CRM.

Chaque microservice obtient, via ``create_app`` :
- les sondes Kubernetes ``/health/live`` et ``/health/ready`` ;
- les métriques Prometheus sur ``/metrics`` (HTTP, événements, métier) ;
- le traçage distribué OpenTelemetry (FastAPI + appels sortants) ;
- des logs JSON corrélés avec le ``trace_id`` (collectés par Loki) ;
- l'abonnement Dapr pub/sub (Kafka) déclaratif par code ;
- l'authentification OIDC (Keycloak) et le contrôle d'accès par rôles.
"""

from .app_factory import create_app
from .clock import to_local
from .config import settings
from .events import publish
from .invoke import invoke
from .state import delete_state, get_state, save_state

__all__ = ["create_app", "delete_state", "get_state", "invoke", "publish", "save_state", "settings", "to_local"]
