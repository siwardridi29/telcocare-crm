from conftest import deliver

from crmcommon import topics as T
from crmcommon.invoke import set_test_handler


def test_health_and_metrics(client):
    assert client.get("/health/live").json()["status"] == "alive"
    assert client.get("/health/ready").status_code == 200
    assert "crm_http_requests_total" in client.get("/metrics").text


def test_seed_and_zone_filter(client):
    rows = client.get("/customers", params={"zone": "Ariana", "limit": 500}).json()
    assert len(rows) == 30 and all(r["zone"] == "Ariana" for r in rows)
    assert sum(z["customers"] for z in client.get("/zones").json()) == 240


def test_dapr_subscriptions_declared(client):
    topics = {s["topic"] for s in client.get("/dapr/subscribe").json()}
    assert {T.CHURN_RISK_DETECTED, T.BILLING_CREDIT_ISSUED, T.COMPENSATION_ISSUED} <= topics


def test_events_update_customer(client):
    deliver(client, T.BILLING_CREDIT_ISSUED, {"customer_id": "C0003", "amount_tnd": 12.5, "complaint_id": "R-1"})
    deliver(client, T.COMPENSATION_ISSUED, {"customer_id": "C0003", "data_bonus_gb": 5})
    deliver(client, T.CHURN_RISK_DETECTED, {"customer_id": "C0003", "score": 75, "reasons": ["x"]})
    c = client.get("/customers/C0003").json()
    assert c["credits_tnd"] == 12.5 and c["data_bonus_gb"] == 5 and c["churn_risk"] and c["churn_score"] == 75


def test_360_degrades_gracefully(client):
    def handler(app_id, method, http_method, json):
        if app_id == "complaint":
            return [{"id": "R-1"}]
        raise RuntimeError("feedback down")

    set_test_handler(handler)
    view = client.get("/customers/C0001/360").json()
    assert view["complaints"] == [{"id": "R-1"}] and view["partial"] is True


def test_create_customer_validation(client):
    bad = client.post("/customers", json={"full_name": "Test", "phone": "+216 22 333 444", "zone": "Paris",
                                          "offer": "Fibre 100M"})
    assert bad.status_code == 422
    ok = client.post("/customers", json={"full_name": "Test Client", "phone": "+216 22 333 444", "zone": "Sfax",
                                         "offer": "Fibre 100M"})
    assert ok.status_code == 201 and ok.json()["id"] == "C0241"


NEW = {"first_name": "Leila", "last_name": "Mansour", "email": "leila@example.tn", "phone": "+216 20 123 456",
       "zone": "La Marsa", "offer": "Fibre 100M", "username": "leila.m", "password": "Motdepasse1!"}


def test_register_creates_customer_with_next_number(client):
    before = len(client.get("/customers", params={"limit": 500}).json())
    r = client.post("/register", json=NEW)
    assert r.status_code == 201 and "password" not in r.text and "Motdepasse1!" not in r.text
    c = client.get(f"/customers/{r.json()['customer_id']}").json()
    assert c["full_name"] == "Leila Mansour" and c["zone"] == "La Marsa" and c["line_id"].startswith("L-LAM-")
    assert len(client.get("/customers", params={"limit": 500}).json()) == before + 1


def test_register_rejects_bad_input(client):
    assert client.post("/register", json={**NEW, "zone": "Paris"}).status_code == 422
    assert client.post("/register", json={**NEW, "username": "Leila M"}).status_code == 422
    assert client.post("/register", json={**NEW, "offer": "Gratuit"}).status_code == 422


def test_register_keeps_nothing_when_keycloak_refuses(client, monkeypatch):
    from fastapi import HTTPException

    import app.main as m

    def refuse(**kwargs):
        raise HTTPException(409, "Cet identifiant ou cet e-mail est déjà utilisé.")

    before = len(client.get("/customers", params={"limit": 500}).json())
    monkeypatch.setattr(m.settings, "auth_enabled", True)
    monkeypatch.setattr(m, "create_account", refuse)
    r = client.post("/register", json=NEW)
    monkeypatch.undo()
    assert r.status_code == 409
    assert len(client.get("/customers", params={"limit": 500}).json()) == before
