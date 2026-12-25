import pytest
from conftest import deliver

from app.classifier import classify
from crmcommon import topics as T
from crmcommon.testing import published


@pytest.mark.parametrize("text,declared,expected", [
    ("Plus d'internet depuis hier soir, la box clignote rouge", "other", "internet"),
    ("Je n'ai plus de réseau 4G et mes appels coupent", "internet", "mobile"),
    ("Ma facture est trop élevée, on m'a prélevé 80 dinars", "internet", "billing"),
    ("Je veux changer de forfait pour une offre fibre", "other", "offer"),
    ("Mon compte a été piraté, il y a une connexion inconnue et du phishing", "billing", "security"),
])
def test_categories(text, declared, expected):
    assert classify(text, declared).category == expected


def test_negative_sentiment_raises_priority():
    r = classify("C'est inadmissible !!! Encore une coupure internet, j'en ai marre", "internet")
    assert r.sentiment == "negative" and r.priority == "high"


def test_churn_signal():
    r = classify("Je vais résilier et passer chez un concurrent si la facture n'est pas corrigée", "billing")
    assert r.churn_signal and r.priority == "high"


def test_security_is_always_critical():
    assert classify("fraude : sim swap sur ma ligne", "mobile").priority == "critical"


def test_event_flow(client):
    deliver(client, T.COMPLAINT_SUBMITTED, {"complaint_id": "R-1", "customer_id": "C0001", "zone": "Tunis",
                                            "declared_category": "internet", "description": "Internet très lent",
                                            "segment": "business"})
    evt = published(T.COMPLAINT_CLASSIFIED)[0]
    assert evt["category"] == "internet" and evt["priority"] == "high" and evt["team"] == "support-technique"
    assert evt["method"] == "rules"


def test_classify_endpoint(client):
    r = client.post("/classify", json={"description": "double facturation de l'option data"})
    assert r.status_code == 200 and r.json()["subcategory"] == "double facturation"
