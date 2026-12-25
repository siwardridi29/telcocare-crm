from conftest import deliver

from crmcommon import topics as T
from crmcommon.invoke import set_test_handler


def test_ack_and_resolution_messages(client):
    deliver(client, T.COMPLAINT_SUBMITTED, {"complaint_id": "R-1", "customer_id": "C0001", "zone": "Tunis"})
    deliver(client, T.COMPLAINT_RESOLVED, {"complaint_id": "R-1", "customer_id": "C0001"})
    msgs = client.get("/notifications", params={"customer_id": "C0001"}).json()
    assert [m["template"] for m in msgs] == ["resolved", "ack"]


def test_mass_notification_on_outage(client):
    set_test_handler(lambda *a: [{"id": f"C{i:04d}", "phone": "+216", "email": "", "full_name": "x"}
                                 for i in range(100, 130)])
    deliver(client, T.OUTAGE_DETECTED, {"outage_id": "P-1", "zone": "Sousse", "eta": "18:00"})
    msgs = client.get("/notifications", params={"customer_id": "C0105"}).json()
    assert msgs[0]["template"] == "outage_detected" and "Sousse" in msgs[0]["message"]
    assert 'template="outage_detected"} 30.0' in client.get("/metrics").text


def test_team_alerts(client):
    deliver(client, T.CHURN_RISK_DETECTED, {"customer_id": "C0009", "score": 80, "reasons": ["ton négatif"]})
    deliver(client, T.COMPLAINT_ESCALATED, {"complaint_id": "R-2", "customer_id": "C0009", "priority": "high",
                                            "overdue_minutes": 15})
    recipients = {m["recipient"] for m in client.get("/notifications/recent").json()}
    assert {"team:agents", "C0009"} <= recipients
