from conftest import deliver

from crmcommon import topics as T
from crmcommon.testing import published


def billing_event(cid, customer):
    return {"complaint_id": cid, "customer_id": customer, "zone": "Tunis", "category": "billing"}


def test_anomaly_produces_credit_once(client):
    # Les clients dont le numéro est multiple de 3 ont une anomalie dans le jeu de démonstration
    deliver(client, T.COMPLAINT_CLASSIFIED, billing_event("R-1", "C0003"))
    credit = published(T.BILLING_CREDIT_ISSUED)[0]
    assert credit["amount_tnd"] > 0 and credit["customer_id"] == "C0003"
    deliver(client, T.COMPLAINT_CLASSIFIED, billing_event("R-1", "C0003"))
    assert len(published(T.BILLING_CREDIT_ISSUED)) == 1
    # La facture est corrigée : une nouvelle réclamation obtient une explication
    deliver(client, T.COMPLAINT_CLASSIFIED, billing_event("R-2", "C0003"))
    assert published(T.BILLING_EXPLAINED)[0]["complaint_id"] == "R-2"


def test_correct_invoice_explained(client):
    deliver(client, T.COMPLAINT_CLASSIFIED, billing_event("R-3", "C0001"))
    assert "total" in published(T.BILLING_EXPLAINED)[0]["summary"]
    assert published(T.BILLING_CREDIT_ISSUED) == []


def test_other_categories_ignored(client):
    deliver(client, T.COMPLAINT_CLASSIFIED, {**billing_event("R-4", "C0006"), "category": "internet"})
    assert published() == []


def test_invoices_and_credits_api(client):
    assert client.get("/invoices", params={"customer_id": "C0001"}).json()[0]["total_tnd"] > 0
    assert len(client.get("/credits").json()) >= 1
