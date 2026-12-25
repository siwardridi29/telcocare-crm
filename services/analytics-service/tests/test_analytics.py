from conftest import deliver

from crmcommon import topics as T


def test_kpis_projection(client):
    for i, zone in enumerate(["Tunis", "Tunis", "Sfax"]):
        deliver(client, T.COMPLAINT_SUBMITTED, {"event_id": f"e{i}", "complaint_id": f"R-{i}", "zone": zone,
                                                "declared_category": "internet"})
    deliver(client, T.COMPLAINT_CLASSIFIED, {"event_id": "c1", "zone": "Tunis", "category": "internet",
                                             "sentiment": "negative"})
    deliver(client, T.COMPLAINT_RESOLVED, {"event_id": "r1", "zone": "Tunis", "mode": "auto",
                                           "resolution_seconds": 120})
    deliver(client, T.COMPLAINT_RESOLVED, {"event_id": "r2", "zone": "Sfax", "mode": "agent",
                                           "resolution_seconds": 600})
    deliver(client, T.COMPLAINT_RESOLVED, {"event_id": "r2", "zone": "Sfax", "mode": "agent",
                                           "resolution_seconds": 600})  # doublon ignoré
    deliver(client, T.FEEDBACK_RECEIVED, {"event_id": "f1", "rating": 4})
    k = client.get("/kpis").json()
    assert k["complaints_submitted"] == 3 and k["complaints_by_zone"] == {"Tunis": 2, "Sfax": 1}
    assert k["complaints_resolved"] == 2 and k["auto_resolution_rate"] == 0.5
    assert k["avg_resolution_minutes"] == 6.0 and k["csat_average"] == 4.0
    assert k["sentiment"] == {"negative": 1}
    assert sum(b["complaints"] for b in client.get("/kpis/timeline").json()) == 3
