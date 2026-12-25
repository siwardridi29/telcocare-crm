"""feedback-service : satisfaction (CSAT), compensations automatiques et détection du risque de départ."""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from prometheus_client import Counter, Gauge
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, DateTime, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, invoke, publish
from crmcommon import topics as T
from crmcommon.auth import can_access_customer, current_user, require_roles
from crmcommon.db import Base, db

CHURN_THRESHOLD = int(os.getenv("CHURN_THRESHOLD", "60"))
OUTAGE_COMPENSATION_MIN = int(os.getenv("OUTAGE_COMPENSATION_MIN", "60"))

CSAT = Gauge("crm_csat_average", "Satisfaction moyenne (1 à 5)")
RATINGS = Counter("crm_feedback_ratings_total", "Notes de satisfaction reçues", ["rating"])
COMPENSATIONS = Counter("crm_compensations_issued_total", "Compensations accordées", ["reason"])
CHURN = Counter("crm_churn_risk_detected_total", "Clients détectés à risque de départ")


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(d):
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


class Survey(Base):
    __tablename__ = "surveys"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    complaint_id: Mapped[str] = mapped_column(String(12), unique=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CustomerSignal(Base):
    """Historique utilisé pour le score de risque de départ."""
    __tablename__ = "customer_signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # complaint | negative | churn_words | escalated | low_rating
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Compensation(Base):
    __tablename__ = "compensations"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    complaint_id: Mapped[str | None] = mapped_column(String(12), nullable=True)
    related_id: Mapped[str] = mapped_column(String(14))
    data_bonus_gb: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChurnFlag(Base):
    __tablename__ = "churn_flags"
    customer_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    score: Mapped[int] = mapped_column(Integer)
    reasons: Mapped[str] = mapped_column(Text)
    flagged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    handled: Mapped[bool] = mapped_column(Boolean, default=False)


WEIGHTS = {"complaint": 15, "negative": 15, "churn_words": 30, "escalated": 15, "low_rating": 25}
LABELS = {"complaint": "réclamations répétées", "negative": "ton négatif", "churn_words": "intention de résilier",
          "escalated": "délai non respecté", "low_rating": "mauvaise note de satisfaction"}


def churn_score(s, customer_id: str) -> tuple[int, list[str]]:
    since = now() - timedelta(days=30)
    rows = s.execute(select(CustomerSignal.kind, func.count()).where(
        CustomerSignal.customer_id == customer_id, CustomerSignal.at >= since).group_by(CustomerSignal.kind)).all()
    counts = dict(rows)
    score = 0
    for kind, n in counts.items():
        effective = max(0, n - 1) if kind == "complaint" else n  # la 1re réclamation est « normale »
        score += WEIGHTS.get(kind, 0) * effective
    reasons = [LABELS[k] for k, n in counts.items() if (n > 1 if k == "complaint" else n > 0)]
    return min(score, 100), reasons


def evaluate(s, customer_id: str) -> None:
    score, reasons = churn_score(s, customer_id)
    if score < CHURN_THRESHOLD:
        return
    flag = s.get(ChurnFlag, customer_id)
    if flag and not flag.handled and aware(flag.flagged_at) > now() - timedelta(days=7):
        flag.score = score
        return  # déjà signalé récemment : pas de spam vers l'équipe fidélisation
    if flag:
        flag.score, flag.reasons, flag.flagged_at, flag.handled = score, ", ".join(reasons), now(), False
    else:
        s.add(ChurnFlag(customer_id=customer_id, score=score, reasons=", ".join(reasons)))
    CHURN.inc()
    publish(T.CHURN_RISK_DETECTED, {"customer_id": customer_id, "score": score, "reasons": reasons})


def signal(s, customer_id: str, *kinds: str) -> None:
    for k in kinds:
        s.add(CustomerSignal(customer_id=customer_id, kind=k, at=now()))
    s.flush()
    evaluate(s, customer_id)


def compensate(s, customer_id: str, gb: int, reason: str, related_id: str, complaint_id: str | None) -> None:
    exists = s.scalar(select(Compensation).where(Compensation.customer_id == customer_id,
                                                 Compensation.related_id == related_id))
    if exists:
        return
    comp = Compensation(id=f"GC-{secrets.token_hex(3).upper()}", customer_id=customer_id,
                        complaint_id=complaint_id, related_id=related_id, data_bonus_gb=gb, reason=reason)
    s.add(comp)
    COMPENSATIONS.labels("sla" if complaint_id else "outage").inc()
    publish(T.COMPENSATION_ISSUED, {"compensation_id": comp.id, "customer_id": customer_id,
                                    "complaint_id": complaint_id, "data_bonus_gb": gb, "reason": reason})


# ---------------- Événements ----------------
def on_classified(data: dict) -> None:
    kinds = ["complaint"]
    if data.get("sentiment") == "negative":
        kinds.append("negative")
    if data.get("churn_signal"):
        kinds.append("churn_words")
    with db.session() as s:
        signal(s, data["customer_id"], *kinds)


def on_resolved(data: dict) -> None:
    with db.session() as s:
        if not s.scalar(select(Survey).where(Survey.complaint_id == data["complaint_id"])):
            s.add(Survey(id=f"S-{secrets.token_hex(3).upper()}", complaint_id=data["complaint_id"],
                         customer_id=data["customer_id"]))


def on_escalated(data: dict) -> None:
    with db.session() as s:
        compensate(s, data["customer_id"], 2, "délai de traitement dépassé", data["complaint_id"], data["complaint_id"])
        signal(s, data["customer_id"], "escalated")


def on_outage_resolved(data: dict) -> None:
    """Compensation automatique de tous les clients de la zone si la panne a été longue."""
    if data["duration_minutes"] < OUTAGE_COMPENSATION_MIN:
        return
    gb = 5 if data["duration_minutes"] < 240 else 10
    try:
        customers = invoke("customer", f"internal/customers-by-zone/{data['zone']}")
    except Exception:
        customers = []
    with db.session() as s:
        for c in customers:
            compensate(s, c["id"], gb, f"panne {data['outage_id']} de {data['duration_minutes']} min",
                       data["outage_id"], None)


app = create_app(
    "feedback-service",
    metadata=Base.metadata,
    description="Satisfaction client, compensations et risque de départ",
    subscriptions={
        T.COMPLAINT_CLASSIFIED: on_classified,
        T.COMPLAINT_RESOLVED: on_resolved,
        T.COMPLAINT_ESCALATED: on_escalated,
        T.OUTAGE_RESOLVED: on_outage_resolved,
    },
)


class FeedbackIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


def survey_dict(sv: Survey) -> dict:
    return {"id": sv.id, "complaint_id": sv.complaint_id, "customer_id": sv.customer_id, "rating": sv.rating,
            "comment": sv.comment, "answered": sv.rating is not None, "created_at": aware(sv.created_at).isoformat()}


@app.get("/surveys", tags=["satisfaction"])
def surveys(customer_id: str, user=Depends(current_user)):
    if not can_access_customer(user, customer_id):
        return []
    with db.session() as s:
        return [survey_dict(x) for x in s.scalars(select(Survey).where(Survey.customer_id == customer_id)
                                                  .order_by(Survey.created_at.desc())).all()]


@app.post("/surveys/{survey_id}", tags=["satisfaction"])
def answer(survey_id: str, body: FeedbackIn, user=Depends(current_user)):
    with db.session() as s:
        sv = s.get(Survey, survey_id)
        if not sv or not can_access_customer(user, sv.customer_id):
            raise HTTPException(404, "Enquête introuvable")
        if sv.rating is not None:
            raise HTTPException(409, "Déjà répondu")
        sv.rating, sv.comment, sv.answered_at = body.rating, body.comment, now()
        RATINGS.labels(str(body.rating)).inc()
        s.flush()
        CSAT.set(s.scalar(select(func.avg(Survey.rating)).where(Survey.rating.is_not(None))) or 0)
        publish(T.FEEDBACK_RECEIVED, {"survey_id": sv.id, "complaint_id": sv.complaint_id,
                                      "customer_id": sv.customer_id, "rating": body.rating})
        if body.rating <= 2:
            signal(s, sv.customer_id, "low_rating")
        return survey_dict(sv)


@app.get("/churn/at-risk", tags=["fidélisation"])
def at_risk(_=Depends(require_roles("agent"))):
    with db.session() as s:
        rows = s.scalars(select(ChurnFlag).where(ChurnFlag.handled.is_(False)).order_by(ChurnFlag.score.desc())).all()
        return [{"customer_id": f.customer_id, "score": f.score, "reasons": f.reasons.split(", "),
                 "flagged_at": aware(f.flagged_at).isoformat()} for f in rows]


@app.post("/churn/{customer_id}/handled", tags=["fidélisation"])
def mark_handled(customer_id: str, _=Depends(require_roles("agent"))):
    with db.session() as s:
        f = s.get(ChurnFlag, customer_id)
        if not f:
            raise HTTPException(404, "Aucun signalement")
        f.handled = True
        return {"customer_id": customer_id, "handled": True}


@app.get("/stats", tags=["satisfaction"])
def stats(_=Depends(require_roles("agent"))):
    with db.session() as s:
        answered = s.scalar(select(func.count()).where(Survey.rating.is_not(None))) or 0
        avg = s.scalar(select(func.avg(Survey.rating)).where(Survey.rating.is_not(None)))
        satisfied = s.scalar(select(func.count()).where(Survey.rating >= 4)) or 0
        return {
            "surveys_sent": s.scalar(select(func.count()).select_from(Survey)) or 0, "surveys_answered": answered,
            "csat_average": round(float(avg), 2) if avg else None,
            "csat_percent": round(100 * satisfied / answered, 1) if answered else None,
            "compensations": s.scalar(select(func.count()).select_from(Compensation)) or 0,
            "data_bonus_gb": s.scalar(select(func.sum(Compensation.data_bonus_gb))) or 0,
            "customers_at_risk": s.scalar(select(func.count()).where(ChurnFlag.handled.is_(False))) or 0,
        }


@app.get("/internal/surveys", include_in_schema=False)
def internal_surveys(customer_id: str):
    return surveys(customer_id, user={"roles": ["admin"]})


@app.post("/internal/jobs/churn-recompute", include_in_schema=False)
def churn_recompute():
    """CronJob quotidien : recalcule le score des clients actifs sur 30 jours."""
    with db.session() as s:
        ids = s.scalars(select(CustomerSignal.customer_id).where(
            CustomerSignal.at >= now() - timedelta(days=30)).distinct()).all()
        for cid in ids:
            evaluate(s, cid)
        return {"evaluated": len(ids)}
