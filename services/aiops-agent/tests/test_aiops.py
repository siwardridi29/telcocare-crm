import pytest

from app import collectors
from app.engine import RUNBOOKS, detect, diagnose
from crmcommon import topics as T
from crmcommon.testing import published


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Aucun Prometheus/Loki en test : collecte simulée."""
    monkeypatch.setattr(collectors, "prom", lambda q: None)
    monkeypatch.setattr(collectors, "loki_errors", lambda *a, **k: [])
    import app.main as m

    monkeypatch.setattr(m, "collect", lambda svc: {"service": svc, "up": 0, "restarts": 5, "recent_errors": 0})


def test_runbooks_are_complete():
    for key, rb in RUNBOOKS.items():
        assert rb["hypotheses"] and rb["actions"], key
        for a in rb["actions"]:
            assert {"action", "command", "risk", "prerequisites", "rollback"} <= set(a), key


def test_diagnose_picks_specific_hypothesis():
    r = diagnose("ServiceDown", {"service": "billing-service", "up": 0, "restarts": 4, "memory_ratio": 0.5})
    assert r["hypotheses"] == [RUNBOOKS["ServiceDown"]["hypotheses"][0]["cause"]]
    assert "rollout undo deployment/billing-service" in r["actions"][1]["command"]
    assert "validation humaine" in r["summary"]


def test_detect():
    assert detect({"up": 1, "error_ratio": 0.2, "p95_latency_s": 3}) == ["HighErrorRate", "HighLatency"]
    assert detect({"up": 1, "error_ratio": 0.0}) == []


def test_simulation_approval_and_resolution(client):
    inc = client.post("/simulate", json={"runbook": "HighErrorRate", "service": "complaint-service"}).json()
    assert inc["hypotheses"][0].startswith("PostgreSQL") and inc["status"] == "DIAGNOSED"
    assert published(T.OPS_INCIDENT_OPENED)[0]["incident_id"] == inc["id"]
    assert client.post("/simulate", json={"runbook": "HighErrorRate", "service": "complaint-service"}).status_code == 409
    pid = inc["proposals"][1]["id"]
    ok = client.post(f"/incidents/{inc['id']}/proposals/{pid}/approve", json={"comment": "rollback validé"})
    assert ok.json()["status"] == "APPROVED" and "rollout undo" in ok.json()["next_step"]
    assert client.post(f"/incidents/{inc['id']}/proposals/{pid}/approve").status_code == 409
    done = client.post(f"/incidents/{inc['id']}/resolve", json={"note": "Rollback effectué, SLI revenus à la normale"})
    assert done.json()["status"] == "RESOLVED"
    actions = [a["action"] for a in client.get("/audit").json()]
    assert actions[:3] == ["incident_resolved", "proposal_approve", "incident_opened"]
    assert client.get("/kpis").json()["incidents_total"] == 1


def test_alertmanager_webhook_and_dedup(client):
    payload = {"alerts": [{"status": "firing", "startsAt": "2026-12-23T10:00:00Z",
                           "labels": {"alertname": "CrmServiceDown", "service": "billing-service"}},
                          {"status": "firing", "labels": {"alertname": "Unknown", "service": "x"}}]}
    first = client.post("/alerts", json=payload).json()
    assert len(first["opened"]) == 1
    assert client.post("/alerts", json=payload).json()["opened"] == []
    inc = client.get(f"/incidents/{first['opened'][0]}").json()
    assert inc["runbook"] == "ServiceDown" and inc["source"] == "alertmanager"


def test_scan_job(client):
    out = client.post("/internal/jobs/scan").json()
    assert out["scanned"] == 10 and len(out["opened"]) >= 9  # billing déjà ouvert par le test précédent


def test_falco_webhook(client):
    evt = {"rule": "TelcoCare - Shell dans un conteneur applicatif", "priority": "Warning",
           "output": "Shell interactif dans billing-service", "output_fields": {"k8s.pod.name": "billing-service-5d8f7-x2k9q"}}
    out = client.post("/falco", json=evt).json()
    inc = client.get(f"/incidents/{out['opened'][0]}").json()
    assert inc["service"] == "billing-service" and inc["runbook"] == "SecurityRuntimeAlert"
    assert "billing-service-5d8f7-x2k9q" in inc["proposals"][1]["command"]


def test_observability_gateway(client, monkeypatch):
    import app.main as m
    from crmcommon import settings

    assert client.get("/authz/observability").status_code == 204  # authentification désactivée
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert client.get("/authz/observability").status_code == 401
    users = {"tok-admin": ["admin"], "tok-agent": ["agent"]}
    monkeypatch.setattr(m, "decode_token", lambda t: {"preferred_username": t, "roles": users[t]})
    client.cookies.set("tc_at", "tok-agent")
    assert client.get("/authz/observability").status_code == 403
    client.cookies.set("tc_at", "tok-admin")
    assert client.get("/authz/observability").status_code == 204
    client.cookies.clear()
    assert client.get("/authz/observability", headers={"Authorization": "Bearer tok-admin"}).status_code == 204


def test_service_scaled_to_zero_is_detected(monkeypatch):
    """À 0 réplica, la cible Prometheus disparaît : « up » n'existe plus, on se fie au nombre de réplicas."""
    values = {"kube_deployment_status_replicas_available": 0.0}
    monkeypatch.setattr(collectors, "prom", lambda q: next((v for k, v in values.items() if k in q), None))
    monkeypatch.setattr(collectors, "k8s_pods", lambda s: [])
    assert detect(collectors.collect("notification-service")) == ["ServiceDown"]
