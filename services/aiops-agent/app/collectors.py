"""Collecte des signaux en LECTURE SEULE : Prometheus (métriques), Loki (logs), Kubernetes (pods)."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://prometheus-operated.monitoring:9090")
LOKI_URL = os.getenv("LOKI_URL", "http://loki.monitoring:3100")
NAMESPACE = os.getenv("TARGET_NAMESPACE", "telcocare")
SA_TOKEN = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
SA_CA = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")


def prom(query: str) -> float | None:
    try:
        r = httpx.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": query}, timeout=5.0)
        result = r.json()["data"]["result"]
        if not result:
            return None
        return float(result[0]["value"][1])
    except Exception as exc:
        log.debug("Requête Prometheus échouée (%s) : %s", query, exc)
        return None


def loki_errors(service: str, minutes: int = 15, limit: int = 5) -> list[str]:
    query = f'{{namespace="{NAMESPACE}", container="{service}"}} |~ "\\"level\\": \\"(ERROR|CRITICAL)\\""'
    end = time.time_ns()
    try:
        r = httpx.get(f"{LOKI_URL}/loki/api/v1/query_range",
                      params={"query": query, "start": end - minutes * 60 * 10**9, "end": end,
                              "limit": limit, "direction": "backward"}, timeout=5.0)
        lines = []
        for stream in r.json()["data"]["result"]:
            lines += [v[1][:300] for v in stream["values"]]
        return lines[:limit]
    except Exception as exc:
        log.debug("Requête Loki échouée : %s", exc)
        return []


def k8s_pods(service: str) -> list[dict]:
    """Lecture de l'état des pods avec le ServiceAccount (Role en lecture seule : get/list pods)."""
    if not SA_TOKEN.exists():
        return []
    try:
        r = httpx.get(
            f"https://kubernetes.default.svc/api/v1/namespaces/{NAMESPACE}/pods",
            params={"labelSelector": f"app={service}"},
            headers={"Authorization": f"Bearer {SA_TOKEN.read_text()}"},
            verify=str(SA_CA), timeout=5.0,
        )
        pods = []
        for p in r.json().get("items", []):
            statuses = p.get("status", {}).get("containerStatuses", [])
            app_status = next((c for c in statuses if c["name"] == service), statuses[0] if statuses else {})
            waiting = app_status.get("state", {}).get("waiting", {})
            last = app_status.get("lastState", {}).get("terminated", {})
            pods.append({"name": p["metadata"]["name"], "phase": p["status"].get("phase"),
                         "restarts": app_status.get("restartCount", 0), "waiting_reason": waiting.get("reason"),
                         "last_termination": last.get("reason")})
        return pods
    except Exception as exc:
        log.debug("Lecture Kubernetes échouée : %s", exc)
        return []


def collect(service: str) -> dict:
    s = service
    signals = {
        "service": s,
        "up": prom(f'max(up{{service="{s}"}})'),
        "error_ratio": prom(
            f'sum(rate(crm_http_requests_total{{crm_service="{s}",status=~"5.."}}[5m])) / '
            f'sum(rate(crm_http_requests_total{{crm_service="{s}"}}[5m]))'),
        "p95_latency_s": prom(
            f'histogram_quantile(0.95, sum by (le) (rate(crm_http_request_duration_seconds_bucket{{crm_service="{s}"}}[5m])))'),
        "consumer_errors_per_s": prom(f'sum(rate(crm_events_consumed_total{{crm_service="{s}",status="error"}}[5m]))'),
        "restarts": prom(
            f'sum(increase(kube_pod_container_status_restarts_total{{namespace="{NAMESPACE}",container="{s}"}}[15m]))'),
        "cpu_ratio": prom(
            f'sum(rate(container_cpu_usage_seconds_total{{namespace="{NAMESPACE}",container="{s}"}}[5m])) / '
            f'sum(kube_pod_container_resource_limits{{namespace="{NAMESPACE}",container="{s}",resource="cpu"}})'),
        "memory_ratio": prom(
            f'sum(container_memory_working_set_bytes{{namespace="{NAMESPACE}",container="{s}"}}) / '
            f'sum(kube_pod_container_resource_limits{{namespace="{NAMESPACE}",container="{s}",resource="memory"}})'),
        "db_down": (prom('max(up{service="postgres"})') == 0) or (prom("max(pg_up)") == 0),
        "active_outages": prom("sum(crm_active_outages)") or 0,
        "complaint_rate_per_min": (prom("sum(rate(crm_complaints_submitted_total[5m]))") or 0) * 60,
        "recent_logs": loki_errors(s),
        "pods": k8s_pods(s),
    }
    if signals["up"] is None:
        available = prom(f'max(kube_deployment_status_replicas_available{{namespace="{NAMESPACE}",deployment="{s}"}})')
        signals["up"] = None if available is None else float(available > 0)
    signals["recent_errors"] = len(signals["recent_logs"])
    pod_restarts = sum(p["restarts"] for p in signals["pods"])
    if pod_restarts and not signals["restarts"]:
        signals["restarts"] = pod_restarts
    return signals
