from datetime import datetime, timedelta, timezone

from conftest import deliver

from crmcommon import topics as T
from crmcommon.invoke import set_test_handler
from crmcommon.testing import published


def customer_stub(app_id, method, http_method, json):
    return {"id": method.split("/")[-1], "zone": "Ariana", "line_id": "L-ARI-00002", "segment": "residential"}


def submit(client, category="internet", text="Plus d'internet depuis ce matin, c'est inadmissible !"):
    set_test_handler(customer_stub)
    r = client.post("/complaints", json={"customer_id": "C0002", "category": category, "description": text})
    assert r.status_code == 201, r.text
    return r.json()


def classify(client, cid, category="internet", priority="high"):
    deliver(client, T.COMPLAINT_CLASSIFIED, {"complaint_id": cid, "customer_id": "C0002", "zone": "Ariana",
                                             "category": category, "sentiment": "negative", "priority": priority,
                                             "team": "support-technique"})


def test_submit_publishes_event(client):
    c = submit(client)
    assert c["status"] == "SUBMITTED" and c["zone"] == "Ariana"
    evt = published(T.COMPLAINT_SUBMITTED)[0]
    assert evt["complaint_id"] == c["id"] and evt["line_id"] == "L-ARI-00002" and evt["event_id"]


def test_invalid_category_rejected(client):
    set_test_handler(customer_stub)
    r = client.post("/complaints", json={"customer_id": "C0002", "category": "pizza", "description": "x" * 20})
    assert r.status_code == 422


def test_customer_service_down_returns_503(client):
    set_test_handler(lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    r = client.post("/complaints", json={"customer_id": "C0077", "category": "internet", "description": "x" * 20})
    assert r.status_code == 503


def test_known_customer_can_complain_while_customer_service_is_down(client):
    submit(client)  # la fiche de C0002 est copiée dans le state store
    set_test_handler(lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    r = client.post("/complaints", json={"customer_id": "C0002", "category": "internet", "description": "x" * 20})
    assert r.status_code == 201 and r.json()["zone"] == "Ariana"


def test_draft_saved_then_cleared_on_submit(client):
    client.put("/drafts/C0002", json={"category": "internet", "description": "Débit lent dep"})
    assert client.get("/drafts/C0002").json()["description"] == "Débit lent dep"
    submit(client)
    assert client.get("/drafts/C0002").json()["description"] == ""


def test_same_event_delivered_twice_is_processed_once(client):
    c = submit(client)
    evt = {"event_id": "evt-1", "complaint_id": c["id"], "customer_id": "C0002", "technician": "Rim", "slot": "demain"}
    deliver(client, T.APPOINTMENT_BOOKED, evt)
    deliver(client, T.APPOINTMENT_BOOKED, evt)
    steps = [s["status"] for s in client.get(f"/complaints/{c['id']}").json()["timeline"]]
    assert steps.count("TECHNICIAN_SCHEDULED") == 1


def test_event_survives_kafka_outage_and_rollback_sends_nothing(client, monkeypatch):
    from sqlalchemy import select

    from crmcommon import events, outbox, publish
    from crmcommon.db import db

    def pending():
        with db.new_session() as s:
            return s.scalars(select(outbox.OutboxEvent.event_id).where(outbox.OutboxEvent.sent_at.is_(None))).all()

    real = events.deliver
    monkeypatch.setattr(events, "deliver", lambda *a: (_ for _ in ()).throw(ConnectionError("kafka")))
    c = submit(client)  # la réclamation est acceptée malgré la panne
    waiting = pending()
    assert len(waiting) == 1 and published(T.COMPLAINT_SUBMITTED) == []
    monkeypatch.setattr(events, "deliver", real)
    assert outbox.dispatch(waiting) == 1 and pending() == []
    assert published(T.COMPLAINT_SUBMITTED)[0]["complaint_id"] == c["id"]
    try:
        with db.session():
            publish("test.annule", {})
            raise ValueError
    except ValueError:
        pass
    assert published("test.annule") == [] and pending() == []


def test_analysis_arriving_after_resolution_is_kept(client):
    c = submit(client, "billing", "Ma facture contient des frais que je conteste.")
    deliver(client, T.BILLING_CREDIT_ISSUED, {"complaint_id": c["id"], "customer_id": "C0002", "amount_tnd": 5, "reason": "x"})
    classify(client, c["id"], "billing", "medium")
    got = client.get(f"/complaints/{c['id']}").json()
    assert got["status"] == "RESOLVED" and got["category"] == "billing"


def test_auto_resolution_by_remote_fix(client):
    c = submit(client)
    classify(client, c["id"])
    deliver(client, T.DIAGNOSIS_COMPLETED, {"complaint_id": c["id"], "result": "self_fixed",
                                            "details": "Box redémarrée à distance."})
    got = client.get(f"/complaints/{c['id']}").json()
    assert got["status"] == "RESOLVED" and got["resolution_mode"] == "auto"
    assert [s["status"] for s in got["timeline"]] == ["SUBMITTED", "CLASSIFIED", "AUTO_RESOLVED", "RESOLVED"]
    assert published(T.COMPLAINT_RESOLVED)[0]["mode"] == "auto"


def test_outage_lifecycle(client):
    c = submit(client)
    classify(client, c["id"])
    deliver(client, T.COMPLAINT_LINKED_OUTAGE, {"complaint_id": c["id"], "outage_id": "P-AB12", "zone": "Ariana",
                                                "eta": "18:00"})
    assert client.get(f"/complaints/{c['id']}").json()["status"] == "LINKED_OUTAGE"
    # Un diagnostic tardif ne doit pas écraser le rattachement à la panne
    deliver(client, T.DIAGNOSIS_COMPLETED, {"complaint_id": c["id"], "result": "line_fault", "details": "x"})
    assert client.get(f"/complaints/{c['id']}").json()["status"] == "LINKED_OUTAGE"
    deliver(client, T.OUTAGE_RESOLVED, {"outage_id": "P-AB12", "zone": "Ariana", "duration_minutes": 90})
    assert client.get(f"/complaints/{c['id']}").json()["status"] == "RESOLVED"


def test_billing_credit_resolves(client):
    c = submit(client, "billing", "Ma facture contient des frais de roaming, je ne suis jamais parti.")
    classify(client, c["id"], "billing", "medium")
    deliver(client, T.BILLING_CREDIT_ISSUED, {"complaint_id": c["id"], "customer_id": "C0002", "amount_tnd": 18.5,
                                              "reason": "roaming"})
    got = client.get(f"/complaints/{c['id']}").json()
    assert got["status"] == "RESOLVED" and "18.5 TND" in got["resolution"]


def test_security_goes_to_review(client):
    c = submit(client, "security", "Quelqu'un a piraté mon compte, connexion inconnue !")
    classify(client, c["id"], "security", "critical")
    assert client.get(f"/complaints/{c['id']}").json()["status"] == "SECURITY_REVIEW"


def test_sla_escalation_job(client):
    c = submit(client)
    classify(client, c["id"], priority="critical")
    from app.main import Complaint, db

    with db.session() as s:
        s.get(Complaint, c["id"]).due_at = datetime.now(timezone.utc) - timedelta(minutes=30)
    out = client.post("/internal/jobs/sla-check").json()
    assert c["id"] in out["escalated"]
    assert published(T.COMPLAINT_ESCALATED)[0]["overdue_minutes"] >= 29
    assert c["id"] not in client.post("/internal/jobs/sla-check").json()["escalated"]  # une seule fois


def test_manual_resolution_and_stats(client):
    c = submit(client, "offer", "Je voudrais changer mon offre pour la fibre 1G.")
    classify(client, c["id"], "offer", "low")
    assert client.get(f"/complaints/{c['id']}").json()["status"] == "AWAITING_AGENT"
    r = client.post(f"/complaints/{c['id']}/resolve", json={"resolution": "Migration vers Fibre 1G programmée"})
    assert r.status_code == 200 and r.json()["resolution_mode"] == "agent"
    assert client.post(f"/complaints/{c['id']}/resolve", json={"resolution": "encore"}).status_code == 409
    stats = client.get("/stats").json()
    assert stats["total"] >= 6 and stats["by_resolution_mode"]["agent"] >= 1
