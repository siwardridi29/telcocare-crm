"""diagnostic-service : diagnostic automatique des réclamations techniques.

1. Vérifie l'état de la zone auprès d'outage-service (panne connue ou suspectée).
2. Sinon, lance un test de ligne (simulé ici ; en production : API OSS/NMS de l'opérateur).
3. Tente une correction à distance (resynchronisation, redémarrage de la box).
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Depends, HTTPException
from prometheus_client import Counter
from sqlalchemy import DateTime, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, invoke, publish, to_local
from crmcommon import topics as T
from crmcommon.auth import require_roles
from crmcommon.db import Base, db

RESULTS = Counter("crm_diagnostics_total", "Diagnostics automatiques", ["result"])


class Diagnostic(Base):
    __tablename__ = "diagnostics"
    complaint_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    zone: Mapped[str] = mapped_column(String(40))
    result: Mapped[str] = mapped_column(String(20))
    details: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


def line_test(line_id: str, category: str) -> tuple[str, str]:
    """Test de ligne SIMULÉ. Le résultat dépend du dernier chiffre de la ligne : la démonstration est
    donc reproductible. En production, cet appel interrogerait l'équipement réseau de l'opérateur."""
    digit = int(line_id[-1]) if line_id and line_id[-1].isdigit() else 9
    if digit <= 3:
        return "line_fault", "Test de ligne : atténuation anormale (défaut physique probable). " \
                             "Un technicien doit intervenir, choisissez un créneau."
    if digit <= 7:
        action = "resynchronisation de la ligne et redémarrage de la box" if category == "internet" \
            else "réinitialisation du profil réseau de la carte SIM"
        return "self_fixed", f"Diagnostic à distance : désynchronisation détectée, corrigée par {action}. " \
                             "Merci de vérifier votre service."
    return "no_fault", "Test de ligne normal. Un conseiller va vous contacter pour approfondir."


def run(data: dict) -> dict:
    zone, category = data["zone"], data["category"]
    try:
        status = invoke("outage", f"internal/zone-status?zone={zone}&category={category}")
    except Exception:
        status = {"active_outage": None, "suspected": False}
    if status.get("active_outage"):
        o = status["active_outage"]
        return {"result": "known_outage", "outage_id": o["id"],
                "details": f"Panne en cours dans la zone {zone}, rétablissement estimé à {to_local(o['eta']):%H:%M}."}
    if status.get("suspected"):
        return {"result": "suspected_outage",
                "details": f"Plusieurs clients de {zone} signalent le même problème : vérification réseau en cours."}
    result, details = line_test(data.get("line_id") or data["customer_id"], category)
    return {"result": result, "details": details}


def on_classified(data: dict) -> None:
    if data["category"] not in T.TECHNICAL_CATEGORIES:
        return
    with db.session() as s:
        if s.get(Diagnostic, data["complaint_id"]):
            return
        outcome = run(data)
        s.add(Diagnostic(complaint_id=data["complaint_id"], customer_id=data["customer_id"], zone=data["zone"],
                         result=outcome["result"], details=outcome["details"]))
        RESULTS.labels(outcome["result"]).inc()
        publish(T.DIAGNOSIS_COMPLETED, {
            "complaint_id": data["complaint_id"], "customer_id": data["customer_id"], "zone": data["zone"],
            "category": data["category"], **outcome,
        })


app = create_app(
    "diagnostic-service",
    metadata=Base.metadata,
    description="Diagnostic automatique (zone, test de ligne, correction à distance)",
    subscriptions={T.COMPLAINT_CLASSIFIED: on_classified},
)


@app.get("/diagnostics/{complaint_id}", tags=["diagnostic"])
def get_diagnostic(complaint_id: str, _=Depends(require_roles("agent"))):
    with db.session() as s:
        d = s.get(Diagnostic, complaint_id)
        if not d:
            raise HTTPException(404, "Aucun diagnostic")
        return {"complaint_id": d.complaint_id, "result": d.result, "details": d.details, "at": to_local(d.at).isoformat()}


@app.get("/diagnostics", tags=["diagnostic"])
def list_diagnostics(customer_id: str | None = None, _=Depends(require_roles("agent"))):
    with db.session() as s:
        stmt = select(Diagnostic).order_by(Diagnostic.at.desc()).limit(100)
        if customer_id:
            stmt = stmt.where(Diagnostic.customer_id == customer_id)
        return [{"complaint_id": d.complaint_id, "zone": d.zone, "result": d.result, "details": d.details}
                for d in s.scalars(stmt).all()]
