from conftest import deliver

from crmcommon import topics as T
from crmcommon.invoke import set_test_handler
from crmcommon.testing import published


def classified(cid, customer, sentiment="neutral", churn=False):
    return {"complaint_id": cid, "customer_id": customer, "zone": "Tunis", "category": "internet",
            "sentiment": sentiment, "churn_signal": churn}


def test_survey_after_resolution_and_answer(client):
    deliver(client, T.COMPLAINT_RESOLVED, {"complaint_id": "R-1", "customer_id": "C0001"})
    sv = client.get("/surveys", params={"customer_id": "C0001"}).json()[0]
    r = client.post(f"/surveys/{sv['id']}", json={"rating": 5, "comment": "Très rapide, merci"})
    assert r.status_code == 200 and published(T.FEEDBACK_RECEIVED)[0]["rating"] == 5
    assert client.post(f"/surveys/{sv['id']}", json={"rating": 4}).status_code == 409
    assert client.get("/stats").json()["csat_average"] == 5.0


def test_churn_risk_detection_no_spam(client):
    deliver(client, T.COMPLAINT_CLASSIFIED, classified("R-10", "C0050", "negative"))
    assert published(T.CHURN_RISK_DETECTED) == []
    deliver(client, T.COMPLAINT_CLASSIFIED, classified("R-11", "C0050", "negative", churn=True))
    alert = published(T.CHURN_RISK_DETECTED)[0]
    assert alert["score"] >= 60 and "intention de résilier" in alert["reasons"]
    deliver(client, T.COMPLAINT_CLASSIFIED, classified("R-12", "C0050", "negative"))
    assert len(published(T.CHURN_RISK_DETECTED)) == 1
    assert client.get("/churn/at-risk").json()[0]["customer_id"] == "C0050"
    assert client.post("/churn/C0050/handled").json()["handled"] is True


def test_sla_compensation_once(client):
    evt = {"complaint_id": "R-20", "customer_id": "C0020", "priority": "high", "overdue_minutes": 30}
    deliver(client, T.COMPLAINT_ESCALATED, evt)
    deliver(client, T.COMPLAINT_ESCALATED, evt)
    comps = published(T.COMPENSATION_ISSUED)
    assert len(comps) == 1 and comps[0]["data_bonus_gb"] == 2


def test_zone_compensation_after_long_outage(client):
    set_test_handler(lambda *a: [{"id": f"C{i:04d}"} for i in range(200, 210)])
    deliver(client, T.OUTAGE_RESOLVED, {"outage_id": "P-7", "zone": "Sfax", "duration_minutes": 300})
    comps = published(T.COMPENSATION_ISSUED)
    assert len(comps) == 10 and all(c["data_bonus_gb"] == 10 for c in comps)
    deliver(client, T.OUTAGE_RESOLVED, {"outage_id": "P-8", "zone": "Sfax", "duration_minutes": 20})
    assert len(published(T.COMPENSATION_ISSUED)) == 10
