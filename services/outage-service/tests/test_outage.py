from conftest import deliver

from crmcommon import topics as T
from crmcommon.testing import published


def signal(client, i, zone="Sousse", category="internet"):
    deliver(client, T.COMPLAINT_CLASSIFIED, {"complaint_id": f"R-{zone[:2]}{i}", "customer_id": f"C{i:04d}",
                                             "zone": zone, "category": category})


def test_threshold_triggers_outage_and_links_window(client):
    for i in range(1, 5):
        signal(client, i)
    assert published(T.OUTAGE_DETECTED) == []
    assert client.get("/internal/zone-status", params={"zone": "Sousse"}).json()["suspected"] is True
    signal(client, 5)
    outage = published(T.OUTAGE_DETECTED)[0]
    assert outage["zone"] == "Sousse" and outage["source"] == "auto"
    assert len(published(T.COMPLAINT_LINKED_OUTAGE)) == 5
    # Réclamation suivante : rattachée directement
    signal(client, 6)
    assert len(published(T.COMPLAINT_LINKED_OUTAGE)) == 6
    assert client.get("/outages/public").json()[0]["zone"] == "Sousse"


def test_non_technical_ignored_and_idempotent(client):
    deliver(client, T.COMPLAINT_CLASSIFIED, {"complaint_id": "R-B1", "customer_id": "C0001", "zone": "Sfax",
                                             "category": "billing"})
    signal(client, 1, zone="Nabeul")
    signal(client, 1, zone="Nabeul")  # doublon (redelivery Kafka)
    assert client.get("/internal/zone-status", params={"zone": "Nabeul"}).json()["recent_customers"] == 1
    assert client.get("/internal/zone-status", params={"zone": "Sfax"}).json()["recent_customers"] == 0


def test_manual_declare_and_resolve(client):
    r = client.post("/outages", json={"zone": "Bizerte", "category": "mobile", "eta_minutes": 60})
    assert r.status_code == 201
    assert client.post("/outages", json={"zone": "Bizerte", "category": "mobile"}).status_code == 409
    res = client.post(f"/outages/{r.json()['id']}/resolve", json={"root_cause": "Fibre sectionnée par des travaux"})
    assert res.status_code == 200 and res.json()["status"] == "RESOLVED"
    assert published(T.OUTAGE_RESOLVED)[0]["root_cause"].startswith("Fibre")
    assert 'crm_active_outages{zone="Bizerte"} 0.0' in client.get("/metrics").text


def test_correlation_is_per_service_type(client):
    for i in range(1, 4):
        signal(client, i, zone="La Marsa", category="internet")
        signal(client, i + 10, zone="La Marsa", category="mobile")
    assert published(T.OUTAGE_DETECTED) == []  # 3 + 3 : aucune panne (types différents)
    status = client.get("/internal/zone-status", params={"zone": "La Marsa", "category": "mobile"}).json()
    assert status["recent_customers"] == 3 and status["suspected"] is True


def test_one_customer_alone_never_triggers_outage(client):
    for i in range(8):
        deliver(client, T.COMPLAINT_CLASSIFIED, {"complaint_id": f"R-X{i}", "customer_id": "C0012",
                                                 "zone": "La Marsa", "category": "internet"})
    assert published(T.OUTAGE_DETECTED) == []
