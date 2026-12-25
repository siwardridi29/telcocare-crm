from conftest import deliver

from app.main import line_test
from crmcommon import topics as T
from crmcommon.invoke import set_test_handler
from crmcommon.testing import published


def event(cid, line="L-TUN-00001"):
    return {"complaint_id": cid, "customer_id": "C0001", "zone": "Tunis", "category": "internet", "line_id": line}


def test_known_outage(client):
    set_test_handler(lambda *a: {"active_outage": {"id": "P-1", "eta": "2026-12-23T18:30:00+00:00"},
                                 "suspected": False})
    deliver(client, T.COMPLAINT_CLASSIFIED, event("R-1"))
    d = published(T.DIAGNOSIS_COMPLETED)[0]
    assert d["result"] == "known_outage" and d["outage_id"] == "P-1" and "19:30" in d["details"]  # heure de Tunis


def test_suspected_outage(client):
    set_test_handler(lambda *a: {"active_outage": None, "suspected": True})
    deliver(client, T.COMPLAINT_CLASSIFIED, event("R-2"))
    assert published(T.DIAGNOSIS_COMPLETED)[0]["result"] == "suspected_outage"


def test_line_test_when_zone_ok_and_outage_service_down(client):
    set_test_handler(lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    deliver(client, T.COMPLAINT_CLASSIFIED, event("R-3"))
    assert published(T.DIAGNOSIS_COMPLETED)[0]["result"] in {"self_fixed", "line_fault", "no_fault"}


def test_line_test_distribution():
    results = [line_test(f"L-X-{i:05d}", "internet")[0] for i in range(400)]
    assert {"self_fixed", "line_fault", "no_fault"} == set(results)


def test_ignores_billing_and_duplicates(client):
    set_test_handler(lambda *a: {"active_outage": None, "suspected": False})
    deliver(client, T.COMPLAINT_CLASSIFIED, {**event("R-4"), "category": "billing"})
    deliver(client, T.COMPLAINT_CLASSIFIED, event("R-5"))
    deliver(client, T.COMPLAINT_CLASSIFIED, event("R-5"))
    assert len(published(T.DIAGNOSIS_COMPLETED)) == 1
    assert client.get("/diagnostics/R-5").status_code == 200
