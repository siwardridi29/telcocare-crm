"""analytics-service : projection des événements Kafka en indicateurs (CQRS côté lecture)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import Depends
from sqlalchemy import DateTime, Float, Integer, String, func, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, to_local
from crmcommon import topics as T
from crmcommon.auth import require_roles
from crmcommon.db import Base, db

TRACKED = [T.COMPLAINT_SUBMITTED, T.COMPLAINT_CLASSIFIED, T.COMPLAINT_RESOLVED, T.COMPLAINT_ESCALATED,
           T.DIAGNOSIS_COMPLETED, T.OUTAGE_DETECTED, T.OUTAGE_RESOLVED, T.BILLING_CREDIT_ISSUED,
           T.APPOINTMENT_BOOKED, T.FEEDBACK_RECEIVED, T.COMPENSATION_ISSUED, T.CHURN_RISK_DETECTED]


def now() -> datetime:
    return datetime.now(timezone.utc)


class Fact(Base):
    __tablename__ = "facts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(40), unique=True)
    topic: Mapped[str] = mapped_column(String(40), index=True)
    zone: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    category: Mapped[str | None] = mapped_column(String(20), nullable=True)
    label: Mapped[str | None] = mapped_column(String(30), nullable=True)  # sentiment, mode, résultat...
    value: Mapped[float] = mapped_column(Float, default=0)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


def make_handler(topic: str):
    def handler(d: dict) -> None:
        label = d.get("sentiment") or d.get("mode") or d.get("result") or d.get("priority")
        value = d.get("resolution_seconds") or d.get("amount_tnd") or d.get("rating") or d.get("data_bonus_gb") \
            or d.get("duration_minutes") or d.get("score") or 0
        with db.session() as s:
            if d.get("event_id") and s.scalar(select(Fact.id).where(Fact.event_id == d["event_id"])):
                return
            s.add(Fact(event_id=d.get("event_id") or f"{topic}-{now().timestamp()}", topic=topic, zone=d.get("zone"),
                       category=d.get("category") or d.get("declared_category"),
                       label=str(label) if label else None, value=float(value)))
    return handler


app = create_app(
    "analytics-service",
    metadata=Base.metadata,
    description="Indicateurs métier calculés à partir du flux d'événements",
    subscriptions={t: make_handler(t) for t in TRACKED},
)


@app.get("/kpis", tags=["indicateurs"])
def kpis(hours: int = 24, _=Depends(require_roles("admin"))):
    since = now() - timedelta(hours=hours)
    with db.session() as s:
        def count(topic, **filters):
            stmt = select(func.count()).where(Fact.topic == topic, Fact.at >= since)
            for k, v in filters.items():
                stmt = stmt.where(getattr(Fact, k) == v)
            return s.scalar(stmt) or 0

        submitted = count(T.COMPLAINT_SUBMITTED)
        resolved = count(T.COMPLAINT_RESOLVED)
        auto = count(T.COMPLAINT_RESOLVED, label="auto")
        avg_res = s.scalar(select(func.avg(Fact.value)).where(Fact.topic == T.COMPLAINT_RESOLVED, Fact.at >= since))
        avg_rating = s.scalar(select(func.avg(Fact.value)).where(Fact.topic == T.FEEDBACK_RECEIVED, Fact.at >= since))
        by_zone = dict(s.execute(select(Fact.zone, func.count()).where(Fact.topic == T.COMPLAINT_SUBMITTED,
                                                                       Fact.at >= since).group_by(Fact.zone)).all())
        by_cat = dict(s.execute(select(Fact.category, func.count()).where(Fact.topic == T.COMPLAINT_CLASSIFIED,
                                                                          Fact.at >= since)
                                .group_by(Fact.category)).all())
        sentiment = dict(s.execute(select(Fact.label, func.count()).where(Fact.topic == T.COMPLAINT_CLASSIFIED,
                                                                          Fact.at >= since)
                                   .group_by(Fact.label)).all())
        diag = dict(s.execute(select(Fact.label, func.count()).where(Fact.topic == T.DIAGNOSIS_COMPLETED,
                                                                     Fact.at >= since).group_by(Fact.label)).all())
        credits = s.scalar(select(func.sum(Fact.value)).where(Fact.topic == T.BILLING_CREDIT_ISSUED, Fact.at >= since))
        return {
            "window_hours": hours,
            "complaints_submitted": submitted,
            "complaints_resolved": resolved,
            "auto_resolution_rate": round(auto / resolved, 3) if resolved else 0.0,
            "avg_resolution_minutes": round(avg_res / 60, 1) if avg_res is not None else None,
            "escalations": count(T.COMPLAINT_ESCALATED),
            "outages_detected": count(T.OUTAGE_DETECTED),
            "outages_resolved": count(T.OUTAGE_RESOLVED),
            "credits_tnd": round(credits or 0, 2),
            "appointments_booked": count(T.APPOINTMENT_BOOKED),
            "csat_average": round(avg_rating, 2) if avg_rating is not None else None,
            "compensations": count(T.COMPENSATION_ISSUED),
            "churn_alerts": count(T.CHURN_RISK_DETECTED),
            "complaints_by_zone": by_zone,
            "complaints_by_category": by_cat,
            "sentiment": sentiment,
            "diagnosis_results": diag,
        }


@app.get("/kpis/timeline", tags=["indicateurs"])
def timeline(hours: int = 24, _=Depends(require_roles("admin"))):
    since = now() - timedelta(hours=hours)
    with db.session() as s:
        rows = s.scalars(select(Fact).where(Fact.topic == T.COMPLAINT_SUBMITTED, Fact.at >= since)).all()
    buckets: dict[str, int] = {}
    for f in rows:
        key = to_local(f.at).strftime("%Y-%m-%d %H:00")
        buckets[key] = buckets.get(key, 0) + 1
    return [{"hour": k, "complaints": v} for k, v in sorted(buckets.items())]
