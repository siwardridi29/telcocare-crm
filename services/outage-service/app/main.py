"""outage-service : détection de pannes de zone à partir des réclamations clients.

Principe : les clients sont les « capteurs ». Si OUTAGE_THRESHOLD réclamations techniques
arrivent dans la même zone en OUTAGE_WINDOW_MIN minutes, une panne de zone est déclarée,
toutes les réclamations de la fenêtre y sont rattachées et les clients de la zone sont prévenus.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from prometheus_client import Counter, Gauge
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Integer, String, Text, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, publish, settings, to_local
from crmcommon import topics as T
from crmcommon.auth import require_roles
from crmcommon.db import Base, db

THRESHOLD = int(os.getenv("OUTAGE_THRESHOLD", "5"))
SUSPECT_THRESHOLD = int(os.getenv("OUTAGE_SUSPECT_THRESHOLD", "3"))
WINDOW_MIN = int(os.getenv("OUTAGE_WINDOW_MIN", "10"))
DEFAULT_ETA_MIN = int(os.getenv("OUTAGE_DEFAULT_ETA_MIN", "120"))

ACTIVE = Gauge("crm_active_outages", "Pannes de zone actives", ["zone"])
DETECTED = Counter("crm_outages_detected_total", "Pannes détectées", ["zone", "source"])
LINKED = Counter("crm_complaints_linked_outage_total", "Réclamations rattachées à une panne")


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(d):
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


class Signal(Base):
    __tablename__ = "complaint_signals"
    complaint_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(10))
    zone: Mapped[str] = mapped_column(String(40), index=True)
    category: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    outage_id: Mapped[str | None] = mapped_column(String(12), nullable=True)


class Outage(Base):
    __tablename__ = "outages"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    zone: Mapped[str] = mapped_column(String(40), index=True)
    category: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), default="ACTIVE", index=True)
    source: Mapped[str] = mapped_column(String(10), default="auto")
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    eta: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    complaints_count: Mapped[int] = mapped_column(Integer, default=0)
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)


def to_dict(o: Outage) -> dict:
    return {
        "id": o.id, "zone": o.zone, "category": o.category, "status": o.status, "source": o.source,
        "detected_at": aware(o.detected_at).isoformat(), "eta": aware(o.eta).isoformat(),
        "resolved_at": aware(o.resolved_at).isoformat() if o.resolved_at else None,
        "complaints_count": o.complaints_count, "root_cause": o.root_cause,
    }


def active_outage(s, zone: str, category: str | None = None) -> Outage | None:
    stmt = select(Outage).where(Outage.zone == zone, Outage.status == "ACTIVE")
    if category:
        stmt = stmt.where(Outage.category == category)
    return s.scalars(stmt).first()


def refresh_gauge(s) -> None:
    for zone in T.ZONES:
        ACTIVE.labels(zone).set(s.scalar(select(func.count()).where(Outage.zone == zone, Outage.status == "ACTIVE")))


def link(sig: Signal, o: Outage) -> None:
    sig.outage_id = o.id
    o.complaints_count += 1
    LINKED.inc()
    publish(T.COMPLAINT_LINKED_OUTAGE, {
        "complaint_id": sig.complaint_id, "customer_id": sig.customer_id, "outage_id": o.id,
        "zone": o.zone, "eta": to_local(aware(o.eta)).strftime("%H:%M"),
    })


def declare(s, zone: str, category: str, source: str) -> Outage:
    o = Outage(id=f"P-{secrets.token_hex(2).upper()}", zone=zone, category=category, source=source,
               detected_at=now(), eta=now() + timedelta(minutes=DEFAULT_ETA_MIN))
    s.add(o)
    s.flush()
    DETECTED.labels(zone, source).inc()
    publish(T.OUTAGE_DETECTED, {
        "outage_id": o.id, "zone": zone, "category": category, "source": source,
        "eta": to_local(aware(o.eta)).strftime("%H:%M"), "detected_at": aware(o.detected_at).isoformat(),
    })
    return o


def on_classified(data: dict) -> None:
    if data["category"] not in T.TECHNICAL_CATEGORIES:
        return
    with db.session() as s:
        if s.get(Signal, data["complaint_id"]):
            return  # idempotence : événement déjà traité
        sig = Signal(complaint_id=data["complaint_id"], customer_id=data["customer_id"], zone=data["zone"],
                     category=data["category"], at=now())
        s.add(sig)
        s.flush()
        o = active_outage(s, sig.zone, sig.category)
        if o:
            link(sig, o)
            return
        # Corrélation par zone ET par type de service (une panne fibre n'explique pas une panne mobile)
        window = s.scalars(select(Signal).where(Signal.zone == sig.zone, Signal.category == sig.category,
                                                Signal.outage_id.is_(None),
                                                Signal.at >= now() - timedelta(minutes=WINDOW_MIN))).all()
        # Clients différents : une seule personne qui réclame cinq fois ne déclenche pas une panne
        if len({w.customer_id for w in window}) >= THRESHOLD:
            o = declare(s, sig.zone, sig.category, "auto")
            for w in window:
                link(w, o)
        refresh_gauge(s)


app = create_app(
    "outage-service",
    metadata=Base.metadata,
    description="Détection des pannes de zone par corrélation des réclamations",
    subscriptions={T.COMPLAINT_CLASSIFIED: on_classified},
)


class OutageIn(BaseModel):
    zone: str
    category: str = "internet"
    eta_minutes: int = Field(default=DEFAULT_ETA_MIN, ge=10, le=2880)


class ResolveIn(BaseModel):
    root_cause: str = Field(min_length=3, max_length=500)


@app.get("/outages", tags=["pannes"])
def list_outages(status: str | None = None, _=Depends(require_roles("agent"))):
    with db.session() as s:
        stmt = select(Outage).order_by(Outage.detected_at.desc())
        if status:
            stmt = stmt.where(Outage.status == status)
        return [to_dict(o) for o in s.scalars(stmt.limit(200)).all()]


@app.get("/outages/public", tags=["pannes"])
def public_outages():
    """Carte publique des pannes en cours (portail client, sans authentification)."""
    with db.session() as s:
        rows = s.scalars(select(Outage).where(Outage.status == "ACTIVE")).all()
        return [{"zone": o.zone, "category": o.category, "eta": to_local(aware(o.eta)).strftime("%H:%M")} for o in rows]


@app.post("/outages", status_code=201, tags=["pannes"])
def declare_manual(body: OutageIn, _=Depends(require_roles("agent"))):
    if body.zone not in T.ZONES:
        raise HTTPException(422, "Zone inconnue")
    with db.session() as s:
        if active_outage(s, body.zone, body.category):
            raise HTTPException(409, "Une panne de ce type est déjà active dans cette zone")
        o = declare(s, body.zone, body.category, "manual")
        o.eta = now() + timedelta(minutes=body.eta_minutes)
        refresh_gauge(s)
        return to_dict(o)


@app.post("/outages/{outage_id}/resolve", tags=["pannes"])
def resolve(outage_id: str, body: ResolveIn, _=Depends(require_roles("agent"))):
    with db.session() as s:
        o = s.get(Outage, outage_id)
        if not o:
            raise HTTPException(404, "Panne introuvable")
        if o.status != "ACTIVE":
            raise HTTPException(409, "Panne déjà résolue")
        o.status, o.resolved_at, o.root_cause = "RESOLVED", now(), body.root_cause
        duration = int((o.resolved_at - aware(o.detected_at)).total_seconds() // 60)
        publish(T.OUTAGE_RESOLVED, {
            "outage_id": o.id, "zone": o.zone, "category": o.category, "duration_minutes": duration,
            "complaints_count": o.complaints_count, "root_cause": body.root_cause,
        })
        refresh_gauge(s)
        return to_dict(o)


@app.post("/demo/reset", tags=["démonstration"])
def demo_reset(_=Depends(require_roles("admin"))):
    """Oublie les signalements non rattachés, pour rejouer la démonstration (DEMO_MODE uniquement)."""
    if not settings.demo_mode:
        raise HTTPException(404, "Réservé au mode démonstration")
    with db.session() as s:
        n = s.execute(delete(Signal).where(Signal.outage_id.is_(None))).rowcount
    return {"signals_cleared": n}


@app.get("/internal/zone-status", include_in_schema=False)
def zone_status(zone: str, category: str | None = None):
    with db.session() as s:
        o = active_outage(s, zone, category)
        stmt = select(func.count(Signal.customer_id.distinct())).where(Signal.zone == zone, Signal.outage_id.is_(None),
                                          Signal.at >= now() - timedelta(minutes=WINDOW_MIN))
        if category:
            stmt = stmt.where(Signal.category == category)
        recent = s.scalar(stmt)
        return {
            "zone": zone, "active_outage": to_dict(o) if o else None, "recent_customers": recent,
            "suspected": o is None and recent >= SUSPECT_THRESHOLD,
        }
