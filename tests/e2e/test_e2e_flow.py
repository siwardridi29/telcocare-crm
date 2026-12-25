"""Test de bout en bout : les 11 microservices dans un seul processus, reliés par un bus en mémoire
qui imite Dapr (pub/sub via /dapr/subscribe + /events/<topic>, invocation via HTTP).

Il valide les CONTRATS d'événements entre services (noms de topics, champs attendus) sans Kafka.
Lancement : python -m pytest tests/e2e -q
"""

from __future__ import annotations

import collections
import importlib.util
import sys
from pathlib import Path

import pytest

from crmcommon.testing import test_env

test_env()

from crmcommon import events  # noqa: E402
from crmcommon.db import Base, db  # noqa: E402
from crmcommon.invoke import set_test_handler  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SERVICES = {
    "customer": "customer-service", "complaint": "complaint-service", "ai": "ai-service",
    "diagnostic": "diagnostic-service", "outage": "outage-service", "billing": "billing-service",
    "appointment": "appointment-service", "notification": "notification-service",
    "feedback": "feedback-service", "analytics": "analytics-service", "aiops": "aiops-agent",
}
QUEUE: collections.deque = collections.deque()
LOG: list[tuple[str, dict]] = []


def fake_deliver(topic, payload):
    QUEUE.append((topic, payload))
    LOG.append((topic, payload))


# Les services passent par la vraie outbox ; seul l'envoi final à Dapr est remplacé
events.deliver = fake_deliver


def load(app_id: str, folder: str):
    pkg = f"svc_{app_id}"
    path = ROOT / "services" / folder / "app"
    spec = importlib.util.spec_from_file_location(pkg, path / "__init__.py", submodule_search_locations=[str(path)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[pkg] = module
    spec.loader.exec_module(module)
    return importlib.import_module(f"{pkg}.main").app


@pytest.fixture(scope="module")
def platform():
    from fastapi.testclient import TestClient

    apps = {app_id: load(app_id, folder) for app_id, folder in SERVICES.items()}
    db.init(Base.metadata)  # une base partagée : les noms de tables sont uniques entre services
    original_init = db.init
    db.init = lambda metadata: None
    clients = {k: TestClient(a) for k, a in apps.items()}
    for c in clients.values():
        c.__enter__()
    subs = collections.defaultdict(list)
    for app_id, c in clients.items():
        for s in c.get("/dapr/subscribe").json():
            subs[s["topic"]].append((app_id, s["route"]))

    def route_invoke(app_id, method, http_method, json):
        r = clients[app_id].request(http_method, "/" + method, json=json)
        r.raise_for_status()
        return r.json()

    set_test_handler(route_invoke)

    def pump(max_events=5000):
        n = 0
        while QUEUE and n < max_events:
            topic, payload = QUEUE.popleft()
            for app_id, route in subs.get(topic, []):
                r = clients[app_id].post(route, json={"data": payload})
                assert r.status_code == 200, f"{app_id} a échoué sur {topic}: {r.text}"
            n += 1
        return n

    yield clients, pump, subs
    for c in clients.values():
        c.__exit__(None, None, None)
    db.init = original_init
    set_test_handler(None)


def topics_for(complaint_id):
    return [t for t, p in LOG if p.get("complaint_id") == complaint_id]


def test_every_topic_has_a_consumer_or_is_terminal(platform):
    _, _, subs = platform
    from crmcommon import topics as T

    terminal = {T.APPOINTMENT_CANCELLED, T.FEEDBACK_RECEIVED, T.OPS_INCIDENT_OPENED}
    for topic in T.ALL_TOPICS:
        assert topic in subs or topic in terminal, f"Aucun consommateur pour {topic}"


def test_billing_complaint_auto_credit(platform):
    clients, pump, _ = platform
    r = clients["complaint"].post("/complaints", json={
        "customer_id": "C0006", "category": "billing", "channel": "web",
        "description": "Ma facture contient des frais que je ne comprends pas, montant trop élevé."})
    cid = r.json()["id"]
    pump()
    c = clients["complaint"].get(f"/complaints/{cid}").json()
    assert c["status"] == "RESOLVED" and c["resolution_mode"] == "auto"
    assert "billing.credit-issued" in topics_for(cid)
    assert clients["customer"].get("/customers/C0006").json()["credits_tnd"] > 0
    notes = [n["template"] for n in clients["notification"].get("/notifications", params={"customer_id": "C0006"}).json()]
    assert {"ack", "credit", "resolved"} <= set(notes)
    survey = clients["feedback"].get("/surveys", params={"customer_id": "C0006"}).json()[0]
    assert clients["feedback"].post(f"/surveys/{survey['id']}", json={"rating": 5}).status_code == 200
    pump()


def test_zone_outage_detected_from_customer_complaints(platform):
    clients, pump, _ = platform
    sousse = [c["id"] for c in clients["customer"].get("/customers", params={"zone": "Sousse", "limit": 10}).json()]
    ids = []
    for cust in sousse[:6]:
        r = clients["complaint"].post("/complaints", json={
            "customer_id": cust, "category": "internet",
            "description": "Plus d'internet depuis 20 minutes, la box clignote, c'est inadmissible !"})
        ids.append(r.json()["id"])
        pump()
    outages = clients["outage"].get("/outages", params={"status": "ACTIVE"}).json()
    assert len(outages) == 1 and outages[0]["zone"] == "Sousse"
    statuses = {clients["complaint"].get(f"/complaints/{i}").json()["status"] for i in ids}
    # les réclamations sont rattachées à la panne (sauf celles déjà corrigées à distance)
    assert "LINKED_OUTAGE" in statuses and statuses <= {"LINKED_OUTAGE", "RESOLVED"}
    # tous les clients de Sousse ont été prévenus, y compris ceux qui n'ont rien signalé
    silent = sousse[8]
    assert any(n["template"] == "outage_detected"
               for n in clients["notification"].get("/notifications", params={"customer_id": silent}).json())
    # aucun technicien ne reste programmé pour une panne de zone
    appts = clients["appointment"].get("/appointments").json()
    assert all(a["status"] == "CANCELLED" for a in appts if a["complaint_id"] in ids)

    # La panne est longue : résolution -> réclamations closes + compensation de toute la zone
    from datetime import datetime, timedelta, timezone

    import svc_outage.main as om

    with db.session() as s:
        s.get(om.Outage, outages[0]["id"]).detected_at = datetime.now(timezone.utc) - timedelta(hours=3)
    clients["outage"].post(f"/outages/{outages[0]['id']}/resolve", json={"root_cause": "Carte OLT défaillante"})
    pump()
    assert {clients["complaint"].get(f"/complaints/{i}").json()["status"] for i in ids} == {"RESOLVED"}
    assert clients["customer"].get(f"/customers/{silent}").json()["data_bonus_gb"] == 5
    kpis = clients["analytics"].get("/kpis").json()
    assert kpis["outages_detected"] == 1 and kpis["complaints_by_zone"]["Sousse"] >= 6


def test_line_fault_goes_to_technician(platform):
    clients, pump, _ = platform
    import svc_diagnostic.main as dm

    original = dm.line_test
    dm.line_test = lambda line_id, category: ("line_fault", "Atténuation anormale")
    try:
        r = clients["complaint"].post("/complaints", json={
            "customer_id": "C0001", "category": "internet", "description": "Internet très lent le soir depuis une semaine"})
        cid = r.json()["id"]
        pump()
    finally:
        dm.line_test = original
    appt = [a for a in clients["appointment"].get("/appointments", params={"customer_id": "C0001"}).json()
            if a["complaint_id"] == cid][0]
    clients["appointment"].post(f"/appointments/{appt['id']}/book", json={"slot": appt["proposed_slots"][0]})
    pump()
    assert clients["complaint"].get(f"/complaints/{cid}").json()["status"] == "TECHNICIAN_SCHEDULED"
    clients["appointment"].post(f"/appointments/{appt['id']}/complete", json={"report": "Connecteur changé"})
    pump()
    c = clients["complaint"].get(f"/complaints/{cid}").json()
    assert c["status"] == "RESOLVED" and c["resolution_mode"] == "technician"


def test_security_and_churn(platform):
    clients, pump, _ = platform
    r = clients["complaint"].post("/complaints", json={
        "customer_id": "C0010", "category": "other",
        "description": "Mon compte a été piraté, connexion inconnue, je vais résilier chez un concurrent !"})
    cid = r.json()["id"]
    pump()
    assert clients["complaint"].get(f"/complaints/{cid}").json()["status"] == "SECURITY_REVIEW"
    r2 = clients["complaint"].post("/complaints", json={
        "customer_id": "C0010", "category": "billing", "description": "Et en plus la facture est fausse, inadmissible !"})
    pump()
    assert any(f["customer_id"] == "C0010" for f in clients["feedback"].get("/churn/at-risk").json())
    assert clients["customer"].get("/customers/C0010").json()["churn_risk"] is True
    assert r2.status_code == 201
