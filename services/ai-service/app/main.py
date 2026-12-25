"""ai-service : classification, analyse de sentiment et priorisation des réclamations."""

from __future__ import annotations

from fastapi import Depends
from prometheus_client import Counter
from pydantic import BaseModel, Field

from crmcommon import create_app, publish
from crmcommon import topics as T
from crmcommon.auth import require_roles

from . import llm
from .classifier import TEAMS, classify

CLASSIFIED = Counter("crm_ai_classifications_total", "Réclamations classées", ["category", "sentiment", "method"])
CORRECTED = Counter("crm_ai_category_corrections_total", "Catégorie déclarée corrigée par l'IA")


def analyse(description: str, declared: str | None, segment: str | None) -> dict:
    result = classify(description, declared, segment)
    refined = llm.refine(description)
    if refined:
        result.category = refined["category"]
        result.team = TEAMS[result.category]
        result.sentiment = refined.get("sentiment", result.sentiment)
        result.method = "llm+rules"
        if result.category == "security":
            result.priority = "critical"
    return result.as_dict()


def on_submitted(data: dict) -> None:
    result = analyse(data["description"], data.get("declared_category"), data.get("segment"))
    CLASSIFIED.labels(result["category"], result["sentiment"], result["method"]).inc()
    if result["category"] != data.get("declared_category"):
        CORRECTED.inc()
    publish(T.COMPLAINT_CLASSIFIED, {
        "complaint_id": data["complaint_id"], "customer_id": data["customer_id"], "zone": data["zone"],
        "line_id": data.get("line_id"), "declared_category": data.get("declared_category"), **result,
    })


app = create_app(
    "ai-service",
    description="Classification explicable, sentiment et priorité des réclamations",
    subscriptions={T.COMPLAINT_SUBMITTED: on_submitted},
)


class ClassifyIn(BaseModel):
    description: str = Field(min_length=3, max_length=2000)
    declared_category: str | None = None
    segment: str | None = None


@app.post("/classify", tags=["ia"])
def classify_endpoint(body: ClassifyIn, _=Depends(require_roles("agent"))):
    """Tester le classifieur sans déposer de réclamation (démo, mise au point)."""
    return analyse(body.description, body.declared_category, body.segment)
