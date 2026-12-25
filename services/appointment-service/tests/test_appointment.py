from conftest import deliver

from crmcommon import topics as T
from crmcommon.testing import published


def fault(cid, zone="Ariana"):
    return {"complaint_id": cid, "customer_id": "C0002", "zone": zone, "result": "line_fault", "details": "x"}


def test_full_appointment_flow(client):
    deliver(client, T.DIAGNOSIS_COMPLETED, fault("R-1"))
    proposed = published(T.APPOINTMENT_PROPOSED)[0]
    assert len(proposed["slots"]) == 4 and proposed["technician"] in {"Hela Brahmi", "Wafa Jlassi"}
    appt = client.get("/appointments", params={"customer_id": "C0002"}).json()[0]
    assert client.post(f"/appointments/{appt['id']}/book", json={"slot": "2000-01-01 09:00"}).status_code == 422
    booked = client.post(f"/appointments/{appt['id']}/book", json={"slot": proposed["slots"][1]})
    assert booked.status_code == 200 and published(T.APPOINTMENT_BOOKED)[0]["slot"] == proposed["slots"][1]
    done = client.post(f"/appointments/{appt['id']}/complete", json={"report": "Prise remplacée"})
    assert done.json()["status"] == "COMPLETED" and published(T.APPOINTMENT_COMPLETED)[0]["report"] == "Prise remplacée"


def test_load_balancing_between_technicians(client):
    deliver(client, T.DIAGNOSIS_COMPLETED, fault("R-2"))
    deliver(client, T.DIAGNOSIS_COMPLETED, fault("R-3"))
    techs = {t["id"]: t["load"] for t in client.get("/technicians").json()}
    assert techs["T02"] >= 1 and techs["T08"] >= 1


def test_cancel_when_linked_to_outage(client):
    deliver(client, T.DIAGNOSIS_COMPLETED, fault("R-4", zone="Sfax"))
    deliver(client, T.COMPLAINT_LINKED_OUTAGE, {"complaint_id": "R-4", "outage_id": "P-9"})
    assert published(T.APPOINTMENT_CANCELLED)[0]["reason"].endswith("P-9")


def test_other_results_ignored(client):
    deliver(client, T.DIAGNOSIS_COMPLETED, {**fault("R-5"), "result": "self_fixed"})
    assert published(T.APPOINTMENT_PROPOSED) == []
