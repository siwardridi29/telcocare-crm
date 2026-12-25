"""Classification explicable des réclamations (règles pondérées + lexique de sentiment).

Choix volontaire : un modèle à règles est explicable (on sait pourquoi une réclamation
est classée), testable, et ne nécessite ni GPU ni données d'entraînement. Un LLM peut
être branché en option (voir llm.py) ; les règles restent le filet de sécurité.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

KEYWORDS: dict[str, dict[str, float]] = {
    "internet": {"internet": 3, "wifi": 3, "fibre": 3, "adsl": 3, "box": 2, "modem": 2, "routeur": 2,
                 "connexion": 2, "debit": 2, "lent": 1.5, "coupure": 1.5, "deconnecte": 2, "ping": 1},
    "mobile": {"mobile": 2, "reseau": 2, "4g": 3, "5g": 3, "appel": 2, "sms": 2, "signal": 2,
               "barre": 1, "couverture": 3, "telephone": 1.5, "puce": 2, "sim": 2, "roaming": 1},
    "billing": {"facture": 3, "facturation": 3, "paiement": 2, "preleve": 2.5, "montant": 2, "tnd": 1.5,
                "dinars": 1.5, "rembourse": 2, "frais": 2, "cher": 1, "double": 1, "recharge": 1.5},
    "offer": {"offre": 3, "forfait": 2.5, "abonnement": 2, "changer": 1, "promotion": 2, "option": 1.5,
              "migration": 2, "upgrade": 2},
    "security": {"pirate": 4, "piratage": 4, "fraude": 4, "usurpation": 4, "suspect": 3, "hack": 4,
                 "phishing": 4, "arnaque": 3, "mot de passe": 2, "connexion inconnue": 4,
                 "pas moi": 3, "vole": 3, "carte sim dupliquee": 4, "sim swap": 4},
}
NEGATIVE = {"inadmissible": 3, "scandaleux": 3, "honte": 3, "inacceptable": 3, "marre": 2.5, "nul": 2,
            "furieux": 3, "colere": 2.5, "jamais": 1, "encore": 1, "toujours": 1, "depuis": 1,
            "probleme": 1, "impossible": 1.5, "urgent": 1.5, "catastrophe": 3, "degoute": 3, "ras le bol": 3,
            "pire": 2.5, "deception": 2, "decu": 2, "perdu": 1.5, "teletravail": 1, "!!": 1.5}
POSITIVE = {"merci": 2, "satisfait": 2, "rapide": 1, "bien": 1, "super": 2, "parfait": 2, "bravo": 2}
CHURN = {"resilier": 4, "resiliation": 4, "quitter": 3, "concurrent": 3, "ooredoo": 3, "orange": 2,
         "tunisie telecom": 3, "changer d'operateur": 4, "partir": 2}
SUBCATEGORIES = {
    "internet": [("lent", "débit faible"), ("debit", "débit faible"), ("coupure", "coupure"),
                 ("plus d'internet", "coupure"), ("pas d'internet", "coupure"), ("wifi", "wifi")],
    "mobile": [("appel", "appels"), ("sms", "sms"), ("4g", "data mobile"), ("couverture", "couverture")],
    "billing": [("double", "double facturation"), ("frais", "frais contestés"), ("montant", "montant contesté")],
}
TEAMS = {"internet": "support-technique", "mobile": "support-technique", "billing": "facturation",
         "offer": "commercial", "security": "securite-soc", "other": "service-client"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def _score(text: str, lexicon: dict[str, float]) -> tuple[float, list[str]]:
    total, hits = 0.0, []
    for word, weight in lexicon.items():
        if re.search(rf"(?<!\w){re.escape(word)}", text):
            total += weight
            hits.append(word)
    return total, hits


@dataclass
class Classification:
    category: str
    subcategory: str
    sentiment: str
    sentiment_score: float
    priority: str
    team: str
    confidence: float
    churn_signal: bool
    keywords: list[str] = field(default_factory=list)
    method: str = "rules"

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def classify(description: str, declared_category: str | None = None, segment: str | None = None) -> Classification:
    text = normalize(description)
    scores: dict[str, float] = {}
    keywords: list[str] = []
    for cat, lex in KEYWORDS.items():
        s, hits = _score(text, lex)
        scores[cat] = s
        keywords += hits
    # La catégorie déclarée par le client est un indice, pas une vérité
    if declared_category in scores:
        scores[declared_category] += 2.0
    best = max(scores, key=scores.get)
    total = sum(scores.values())
    category = best if scores[best] > 0 else (declared_category or "other")
    confidence = round(scores[best] / total, 2) if total else 0.3
    # La sécurité l'emporte dès qu'un signal fort apparaît
    if scores["security"] >= 4:
        category, confidence = "security", max(confidence, 0.8)

    neg, neg_hits = _score(text, NEGATIVE)
    neg += description.count("!") * 0.3
    pos, _ = _score(text, POSITIVE)
    churn_score, churn_hits = _score(text, CHURN)
    raw = pos - neg - churn_score * 0.5
    sentiment_score = max(-1.0, min(1.0, raw / 6))
    sentiment = "negative" if sentiment_score <= -0.25 else "positive" if sentiment_score >= 0.25 else "neutral"

    sub = "général"
    for needle, label in SUBCATEGORIES.get(category, []):
        if needle in text:
            sub = label
            break

    if category == "security":
        priority = "critical"
    elif churn_score >= 3 or (sentiment == "negative" and category in ("internet", "mobile")):
        priority = "high"
    elif segment == "business" and category in ("internet", "mobile"):
        priority = "high"
    elif category in ("offer", "other"):
        priority = "low"
    else:
        priority = "medium"

    return Classification(
        category=category, subcategory=sub, sentiment=sentiment, sentiment_score=round(sentiment_score, 2),
        priority=priority, team=TEAMS[category], confidence=confidence, churn_signal=churn_score >= 3,
        keywords=sorted(set(keywords + neg_hits + churn_hits)),
    )
