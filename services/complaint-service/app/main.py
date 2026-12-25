"""complaint-service : dépôt et cycle de vie des réclamations clients.

Ce service est le propriétaire de l'état d'une réclamation. Les autres services
publient des faits (diagnostic, avoir, panne...) et ce service décide du statut.

Statuts :
  SUBMITTED -> CLASSIFIED -> (AUTO_RESOLVED | LINKED_OUTAGE | UNDER_INVESTIGATION |
  TECHNICIAN_REQUIRED -> TECHNICIAN_SCHEDULED | AWAITING_AGENT | SECURITY_REVIEW) -> RESOLVED
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import Depends, HTTPException
from prometheus_client import Counter, Histogram
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column, relationship

from crmcommon import create_app, delete_state, get_state, invoke, publish, save_state
from crmcommon import topics as T
from crmcommon.auth import can_access_customer, current_user, require_roles
from crmcommon.db import Base, db

SUBMITTED = Counter("crm_complaints_submitted_total", "Réclamations déposées", ["category", "channel"])
RESOLVED = Counter("crm_complaints_resolved_total", "Réclamations résolues", ["mode", "category"])
ESCALATED = Counter("crm_complaints_escalated_total", "Réclamations escaladées (SLA dépassé)", ["priority"])
RESOLUTION_TIME = Histogram(
    "crm_complaint_resolution_seconds", "Délai de résolution d'une réclamation", ["mode"],
    buckets=(10, 60, 300, 900, 3600, 4 * 3600, 24 * 3600, 72 * 3600),
)

CATEGORIES = {"internet", "mobile", "billing", "offer", "security", "other"}
CATEGORY_FR = {"internet": "internet", "mobile": "mobile", "billing": "facture",
               "offer": "offre", "security": "sécurité", "other": "autre demande"}
PRIORITY_FR = {"critical": "critique", "high": "haute", "medium": "moyenne", "low": "basse"}
CHANNELS = {"web", "mobile_app", "chatbot", "sms", "call_center"}
SLA_HOURS = {"critical": 4, "high": 24, "medium": 48, "low": 72}
OPEN_STATUSES = {"SUBMITTED", "CLASSIFIED", "LINKED_OUTAGE", "UNDER_INVESTIGATION", "TECHNICIAN_REQUIRED",
                 "TECHNICIAN_SCHEDULED", "AWAITING_AGENT", "SECURITY_REVIEW"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(d: datetime | None) -> datetime | None:
    if d is not None and d.tzinfo is None:
        return d.replace(tzinfo=timezone.utc)
    return d


class Complaint(Base):
    __tablename__ = "complaints"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    zone: Mapped[str] = mapped_column(String(40), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    declared_category: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(20), nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(10), nullable=True)
    priority: Mapped[str] = mapped_column(String(10), default="medium")
    team: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(25), default="SUBMITTED", index=True)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    outage_id: Mapped[str | None] = mapped_column(String(12), nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution_mode: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timeline: Mapped[list[Step]] = relationship(back_populates="complaint", order_by="Step.id",
                                                  cascade="all, delete-orphan", lazy="selectin")


class Step(Base):
    __tablename__ = "complaint_timeline"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    complaint_id: Mapped[str] = mapped_column(ForeignKey("complaints.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(25))
    message: Mapped[str] = mapped_column(Text)
    complaint: Mapped[Complaint] = relationship(back_populates="timeline")


class ComplaintIn(BaseModel):
    customer_id: str = Field(pattern=r"^C\d{4}$")
    category: str = Field(description="internet | mobile | billing | offer | security | other")
    channel: str = "web"
    description: str = Field(min_length=10, max_length=2000)


class DraftIn(BaseModel):
    category: str | None = Field(default=None, max_length=20)
    description: str = Field(default="", max_length=2000)


class ResolveIn(BaseModel):
    resolution: str = Field(min_length=5, max_length=1000)


def to_dict(c: Complaint, with_timeline: bool = True) -> dict:
    d = {
        "id": c.id, "customer_id": c.customer_id, "zone": c.zone, "channel": c.channel,
        "declared_category": c.declared_category, "description": c.description, "category": c.category,
        "sentiment": c.sentiment, "priority": c.priority, "team": c.team, "status": c.status,
        "escalated": c.escalated, "outage_id": c.outage_id, "resolution": c.resolution,
        "resolution_mode": c.resolution_mode,
        "created_at": aware(c.created_at).isoformat(), "due_at": aware(c.due_at).isoformat(),
        "resolved_at": aware(c.resolved_at).isoformat() if c.resolved_at else None,
    }
    if with_timeline:
        d["timeline"] = [{"at": aware(s.at).isoformat(), "status": s.status, "message": s.message} for s in c.timeline]
    return d


def add_step(c: Complaint, status: str, message: str) -> None:
    c.status = status
    c.timeline.append(Step(status=status, message=message, at=now()))


def resolve(c: Complaint, resolution: str, mode: str) -> None:
    """Clôture la réclamation et publie complaint.resolved (une seule fois)."""
    if c.status == "RESOLVED":
        return
    c.resolution, c.resolution_mode, c.resolved_at = resolution, mode, now()
    add_step(c, "RESOLVED", resolution)
    elapsed = (c.resolved_at - aware(c.created_at)).total_seconds()
    RESOLVED.labels(mode, c.category or c.declared_category).inc()
    RESOLUTION_TIME.labels(mode).observe(elapsed)
    publish(T.COMPLAINT_RESOLVED, {
        "complaint_id": c.id, "customer_id": c.customer_id, "zone": c.zone,
        "category": c.category or c.declared_category, "mode": mode,
        "resolution": resolution, "resolution_seconds": int(elapsed), "escalated": c.escalated,
    })


# ---------------- Réactions aux événements ----------------
def on_classified(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if not c or c.category:
            return
        c.category, c.sentiment = data["category"], data["sentiment"]
        c.priority, c.team = data["priority"], data["team"]
        c.due_at = aware(c.created_at) + timedelta(hours=SLA_HOURS.get(c.priority, 48))
        if c.status != "SUBMITTED":
            return  # un autre service a été plus rapide : on complète l'analyse sans revenir en arrière
        if c.category == "security":
            add_step(c, "SECURITY_REVIEW", "Signalement transmis à l'équipe sécurité (priorité critique).")
        elif c.category in ("offer", "other"):
            add_step(c, "AWAITING_AGENT", f"Réclamation analysée ({CATEGORY_FR.get(c.category, c.category)}), "
                                         "prise en charge par un conseiller.")
        else:
            add_step(c, "CLASSIFIED", f"Analyse IA : {CATEGORY_FR.get(c.category, c.category)}, "
                                    f"priorité {PRIORITY_FR.get(c.priority, c.priority)}.")


def on_diagnosis(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if not c or c.status not in OPEN_STATUSES or c.status == "LINKED_OUTAGE":
            return
        result = data["result"]
        if result == "self_fixed":
            add_step(c, "AUTO_RESOLVED", data.get("details", "Problème corrigé à distance."))
            resolve(c, data.get("details", "Problème corrigé à distance."), "auto")
        elif result == "known_outage":
            c.outage_id = data.get("outage_id")
            add_step(c, "LINKED_OUTAGE", data.get("details", "Panne connue dans votre zone."))
        elif result == "suspected_outage":
            add_step(c, "UNDER_INVESTIGATION", data.get("details", "Plusieurs signalements dans votre zone."))
        elif result == "line_fault":
            add_step(c, "TECHNICIAN_REQUIRED", data.get("details", "Défaut de ligne : intervention nécessaire."))
        else:
            add_step(c, "AWAITING_AGENT", data.get("details", "Aucun défaut détecté, un conseiller va vous contacter."))


def on_linked_outage(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if not c or c.status == "RESOLVED":
            return
        c.outage_id = data["outage_id"]
        add_step(c, "LINKED_OUTAGE", f"Rattachée à la panne {data['outage_id']} ({data.get('zone')}). "
                                     f"Rétablissement estimé : {data.get('eta', 'en cours d’évaluation')}.")


def on_outage_resolved(data: dict) -> None:
    with db.session() as s:
        rows = s.scalars(select(Complaint).where(Complaint.outage_id == data["outage_id"],
                                                 Complaint.status != "RESOLVED")).all()
        for c in rows:
            resolve(c, f"Panne {data['outage_id']} réparée : service rétabli.", "outage")


def on_credit(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if c:
            resolve(c, f"Erreur de facturation confirmée : avoir de {data['amount_tnd']} TND ({data['reason']}).", "auto")


def on_billing_explained(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if c:
            resolve(c, "Facture vérifiée, aucune anomalie : " + data.get("summary", ""), "auto")


def on_appointment_booked(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if c and c.status != "RESOLVED":
            add_step(c, "TECHNICIAN_SCHEDULED", f"Intervention de {data['technician']} le {data['slot']}.")


def on_appointment_completed(data: dict) -> None:
    with db.session() as s:
        c = s.get(Complaint, data["complaint_id"])
        if c:
            resolve(c, f"Intervention terminée : {data.get('report', 'ligne réparée')}.", "technician")


app = create_app(
    "complaint-service",
    metadata=Base.metadata,
    description="Dépôt, suivi et cycle de vie des réclamations clients",
    subscriptions={
        T.COMPLAINT_CLASSIFIED: on_classified,
        T.DIAGNOSIS_COMPLETED: on_diagnosis,
        T.COMPLAINT_LINKED_OUTAGE: on_linked_outage,
        T.OUTAGE_RESOLVED: on_outage_resolved,
        T.BILLING_CREDIT_ISSUED: on_credit,
        T.BILLING_EXPLAINED: on_billing_explained,
        T.APPOINTMENT_BOOKED: on_appointment_booked,
        T.APPOINTMENT_COMPLETED: on_appointment_completed,
    },
)


def find_customer(customer_id: str) -> dict:
    """Fiche client via Dapr invocation ; si customer-service est arrêté, dernière copie connue (Redis, 1 h)."""
    key = f"customer:{customer_id}"
    try:
        customer = invoke("customer", f"internal/customers/{customer_id}")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(404, "Client introuvable") from exc
        customer = None
    except Exception:
        customer = None
    if customer:
        save_state(key, {k: customer.get(k) for k in ("zone", "line_id", "segment")}, ttl_seconds=3600)
        return customer
    cached = get_state(key)
    if cached:
        return cached
    raise HTTPException(503, "Référentiel client indisponible, réessayez")


# ---------------- API publique ----------------
@app.post("/complaints", status_code=201, tags=["réclamations"])
def submit(body: ComplaintIn, user=Depends(current_user)):
    if body.category not in CATEGORIES:
        raise HTTPException(422, f"Catégorie invalide : {sorted(CATEGORIES)}")
    if body.channel not in CHANNELS:
        raise HTTPException(422, f"Canal invalide : {sorted(CHANNELS)}")
    if not can_access_customer(user, body.customer_id):
        raise HTTPException(403, "Vous ne pouvez déposer une réclamation que pour votre compte")
    customer = find_customer(body.customer_id)
    with db.session() as s:
        c = Complaint(
            id=f"R-{secrets.token_hex(3).upper()}", customer_id=body.customer_id, zone=customer["zone"],
            channel=body.channel, declared_category=body.category, description=body.description.strip(),
            created_at=now(), due_at=now() + timedelta(hours=48),
        )
        add_step(c, "SUBMITTED", "Réclamation reçue. Analyse automatique en cours.")
        s.add(c)
        s.flush()
        SUBMITTED.labels(body.category, body.channel).inc()
        publish(T.COMPLAINT_SUBMITTED, {
            "complaint_id": c.id, "customer_id": c.customer_id, "zone": c.zone, "channel": c.channel,
            "declared_category": c.declared_category, "description": c.description,
            "line_id": customer.get("line_id"), "segment": customer.get("segment"),
        })
        result = to_dict(c)
    delete_state(f"draft:{body.customer_id}")
    return result


@app.get("/drafts/{customer_id}", tags=["brouillons"])
def get_draft(customer_id: str, user=Depends(current_user)):
    """Brouillon de réclamation (Dapr State + Redis) : commencé sur un appareil, repris sur un autre."""
    if not can_access_customer(user, customer_id):
        raise HTTPException(403, "Accès refusé")
    return get_state(f"draft:{customer_id}") or {"category": None, "description": ""}


@app.put("/drafts/{customer_id}", tags=["brouillons"])
def put_draft(customer_id: str, body: DraftIn, user=Depends(current_user)):
    if not can_access_customer(user, customer_id):
        raise HTTPException(403, "Accès refusé")
    return {"saved": save_state(f"draft:{customer_id}", body.model_dump(), ttl_seconds=24 * 3600)}


@app.get("/complaints/{complaint_id}", tags=["réclamations"])
def get_one(complaint_id: str, user=Depends(current_user)):
    with db.session() as s:
        c = s.get(Complaint, complaint_id)
        if not c:
            raise HTTPException(404, "Réclamation introuvable")
        if not can_access_customer(user, c.customer_id):
            raise HTTPException(403, "Accès refusé")
        return to_dict(c)


@app.get("/complaints", tags=["réclamations"])
def search(customer_id: str | None = None, status: str | None = None, zone: str | None = None,
           category: str | None = None, open_only: bool = False, limit: int = 100, user=Depends(current_user)):
    if customer_id is None and not set(user["roles"]) & {"admin", "agent"}:
        customer_id = user.get("customer_id") or "-"
    if customer_id and not can_access_customer(user, customer_id):
        raise HTTPException(403, "Accès refusé")
    with db.session() as s:
        stmt = select(Complaint)
        if customer_id:
            stmt = stmt.where(Complaint.customer_id == customer_id)
        if status:
            stmt = stmt.where(Complaint.status == status)
        if zone:
            stmt = stmt.where(Complaint.zone == zone)
        if category:
            stmt = stmt.where(Complaint.category == category)
        if open_only:
            stmt = stmt.where(Complaint.status.in_(OPEN_STATUSES))
        rows = s.scalars(stmt.order_by(Complaint.created_at.desc()).limit(min(limit, 500))).all()
        return [to_dict(c, with_timeline=False) for c in rows]


@app.post("/complaints/{complaint_id}/resolve", tags=["réclamations"])
def resolve_manually(complaint_id: str, body: ResolveIn, user=Depends(require_roles("agent"))):
    with db.session() as s:
        c = s.get(Complaint, complaint_id)
        if not c:
            raise HTTPException(404, "Réclamation introuvable")
        if c.status == "RESOLVED":
            raise HTTPException(409, "Déjà résolue")
        resolve(c, f"{body.resolution} (conseiller : {user.get('preferred_username')})", "agent")
        return to_dict(c)


@app.get("/stats", tags=["statistiques"])
def stats(_=Depends(require_roles("agent"))):
    with db.session() as s:
        by_status = dict(s.execute(select(Complaint.status, func.count()).group_by(Complaint.status)).all())
        by_cat = dict(s.execute(select(Complaint.declared_category, func.count())
                                .group_by(Complaint.declared_category)).all())
        by_zone = dict(s.execute(select(Complaint.zone, func.count()).group_by(Complaint.zone)).all())
        by_mode = dict(s.execute(select(Complaint.resolution_mode, func.count())
                                 .where(Complaint.resolution_mode.is_not(None))
                                 .group_by(Complaint.resolution_mode)).all())
        total = sum(by_status.values())
        resolved = sum(by_mode.values())
        return {
            "total": total, "open": sum(v for k, v in by_status.items() if k in OPEN_STATUSES),
            "resolved": resolved, "escalated": s.scalar(select(func.count()).where(Complaint.escalated.is_(True))),
            "auto_resolution_rate": round(by_mode.get("auto", 0) / resolved, 3) if resolved else 0.0,
            "by_status": by_status, "by_category": by_cat, "by_zone": by_zone, "by_resolution_mode": by_mode,
        }


# ---------------- API interne ----------------
@app.get("/internal/complaints", include_in_schema=False)
def internal_list(customer_id: str):
    return search(customer_id=customer_id, user={"roles": ["admin"]})


@app.post("/internal/jobs/sla-check", include_in_schema=False)
def sla_check():
    """Appelé par le CronJob Kubernetes : escalade les réclamations hors délai."""
    escalated = []
    with db.session() as s:
        rows = s.scalars(select(Complaint).where(Complaint.status.in_(OPEN_STATUSES),
                                                 Complaint.escalated.is_(False))).all()
        for c in rows:
            due = aware(c.due_at)
            if due < now():
                c.escalated = True
                c.timeline.append(Step(status=c.status, at=now(),
                                       message="Délai dépassé : réclamation signalée comme prioritaire."))
                ESCALATED.labels(c.priority).inc()
                publish(T.COMPLAINT_ESCALATED, {
                    "complaint_id": c.id, "customer_id": c.customer_id, "zone": c.zone, "priority": c.priority,
                    "overdue_minutes": int((now() - due).total_seconds() // 60),
                })
                escalated.append(c.id)
    return {"escalated": escalated, "count": len(escalated)}
