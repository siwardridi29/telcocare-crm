"""appointment-service : interventions techniques et prise de rendez-vous par le client.

Affectation : le technicien de la zone le moins chargé (heuristique gloutonne).
Extension possible : OR-Tools pour optimiser les tournées sous contraintes.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from prometheus_client import Counter
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, publish
from crmcommon import topics as T
from crmcommon.auth import can_access_customer, current_user, require_roles
from crmcommon.db import Base, db

APPOINTMENTS = Counter("crm_appointments_total", "Rendez-vous techniciens", ["status"])

TECHNICIANS = [
    ("T01", "Slim Haddad", ["Tunis", "La Marsa"]), ("T02", "Hela Brahmi", ["Ariana", "La Marsa"]),
    ("T03", "Nizar Kefi", ["Ben Arous", "Tunis"]), ("T04", "Rim Zouari", ["Sfax"]),
    ("T05", "Aymen Ghodbane", ["Sousse"]), ("T06", "Leila Mrad", ["Nabeul"]),
    ("T07", "Sami Abid", ["Bizerte"]), ("T08", "Wafa Jlassi", ["Ariana", "Tunis"]),
]


def now() -> datetime:
    return datetime.now(timezone.utc)


class Technician(Base):
    __tablename__ = "technicians"
    id: Mapped[str] = mapped_column(String(4), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    zones: Mapped[str] = mapped_column(String(200))
    load: Mapped[int] = mapped_column(Integer, default=0)


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    complaint_id: Mapped[str] = mapped_column(String(12), unique=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    zone: Mapped[str] = mapped_column(String(40))
    technician_id: Mapped[str] = mapped_column(String(4))
    proposed_slots: Mapped[str] = mapped_column(Text)
    slot: Mapped[str | None] = mapped_column(String(25), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="PROPOSED", index=True)
    report: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


def seed() -> None:
    with db.session() as s:
        if s.scalar(select(func.count()).select_from(Technician)):
            return
        for tid, name, zones in TECHNICIANS:
            s.add(Technician(id=tid, name=name, zones=",".join(zones)))


def slots_for(day_offset_start: int = 1) -> list[str]:
    base = (now() + timedelta(days=day_offset_start)).replace(minute=0, second=0, microsecond=0)
    return [(base.replace(hour=h)).strftime("%Y-%m-%d %H:%M") for h in (9, 11, 14, 16)]


def to_dict(a: Appointment, tech: Technician | None = None) -> dict:
    return {"id": a.id, "complaint_id": a.complaint_id, "customer_id": a.customer_id, "zone": a.zone,
            "technician_id": a.technician_id, "technician": tech.name if tech else None,
            "proposed_slots": json.loads(a.proposed_slots), "slot": a.slot, "status": a.status, "report": a.report}


def on_diagnosis(data: dict) -> None:
    if data["result"] != "line_fault":
        return
    with db.session() as s:
        if s.scalar(select(Appointment).where(Appointment.complaint_id == data["complaint_id"])):
            return
        techs = [t for t in s.scalars(select(Technician)).all() if data["zone"] in t.zones.split(",")]
        tech = min(techs, key=lambda t: t.load) if techs else s.scalars(select(Technician)).first()
        tech.load += 1
        a = Appointment(id=f"RDV-{secrets.token_hex(3).upper()}", complaint_id=data["complaint_id"],
                        customer_id=data["customer_id"], zone=data["zone"], technician_id=tech.id,
                        proposed_slots=json.dumps(slots_for()))
        s.add(a)
        APPOINTMENTS.labels("proposed").inc()
        publish(T.APPOINTMENT_PROPOSED, {"appointment_id": a.id, "complaint_id": a.complaint_id,
                                         "customer_id": a.customer_id, "technician": tech.name,
                                         "slots": json.loads(a.proposed_slots)})


def on_linked_outage(data: dict) -> None:
    """Inutile d'envoyer un technicien chez le client si la cause est une panne de zone."""
    with db.session() as s:
        a = s.scalar(select(Appointment).where(Appointment.complaint_id == data["complaint_id"],
                                               Appointment.status.in_(["PROPOSED", "BOOKED"])))
        if a:
            a.status = "CANCELLED"
            tech = s.get(Technician, a.technician_id)
            tech.load = max(0, tech.load - 1)
            APPOINTMENTS.labels("cancelled").inc()
            publish(T.APPOINTMENT_CANCELLED, {"appointment_id": a.id, "complaint_id": a.complaint_id,
                                              "customer_id": a.customer_id,
                                              "reason": f"rattachée à la panne {data['outage_id']}"})


app = create_app(
    "appointment-service",
    metadata=Base.metadata,
    on_startup=seed,
    description="Rendez-vous d'intervention technique",
    subscriptions={T.DIAGNOSIS_COMPLETED: on_diagnosis, T.COMPLAINT_LINKED_OUTAGE: on_linked_outage},
)


class BookIn(BaseModel):
    slot: str = Field(pattern=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")


class CompleteIn(BaseModel):
    report: str = Field(default="Connecteur remplacé, ligne testée OK", max_length=500)


@app.get("/appointments", tags=["interventions"])
def list_appointments(customer_id: str | None = None, status: str | None = None, user=Depends(current_user)):
    staff = bool(set(user["roles"]) & {"admin", "agent"})
    if not staff:
        customer_id = user.get("customer_id") if customer_id is None else customer_id
        if not customer_id or not can_access_customer(user, customer_id):
            return []
    with db.session() as s:
        stmt = select(Appointment).order_by(Appointment.created_at.desc()).limit(200)
        if customer_id:
            stmt = stmt.where(Appointment.customer_id == customer_id)
        if status:
            stmt = stmt.where(Appointment.status == status)
        return [to_dict(a, s.get(Technician, a.technician_id)) for a in s.scalars(stmt).all()]


@app.post("/appointments/{appointment_id}/book", tags=["interventions"])
def book(appointment_id: str, body: BookIn, user=Depends(current_user)):
    with db.session() as s:
        a = s.get(Appointment, appointment_id)
        if not a or not can_access_customer(user, a.customer_id):
            raise HTTPException(404, "Rendez-vous introuvable")
        if a.status != "PROPOSED":
            raise HTTPException(409, f"Rendez-vous {a.status}")
        if body.slot not in json.loads(a.proposed_slots):
            raise HTTPException(422, "Créneau non proposé")
        a.slot, a.status = body.slot, "BOOKED"
        tech = s.get(Technician, a.technician_id)
        APPOINTMENTS.labels("booked").inc()
        publish(T.APPOINTMENT_BOOKED, {"appointment_id": a.id, "complaint_id": a.complaint_id,
                                       "customer_id": a.customer_id, "technician": tech.name, "slot": a.slot})
        return to_dict(a, tech)


@app.post("/appointments/{appointment_id}/complete", tags=["interventions"])
def complete(appointment_id: str, body: CompleteIn, _=Depends(require_roles("agent"))):
    with db.session() as s:
        a = s.get(Appointment, appointment_id)
        if not a:
            raise HTTPException(404, "Rendez-vous introuvable")
        if a.status != "BOOKED":
            raise HTTPException(409, "Le rendez-vous doit être réservé")
        a.status, a.report = "COMPLETED", body.report
        tech = s.get(Technician, a.technician_id)
        tech.load = max(0, tech.load - 1)
        APPOINTMENTS.labels("completed").inc()
        publish(T.APPOINTMENT_COMPLETED, {"appointment_id": a.id, "complaint_id": a.complaint_id,
                                          "customer_id": a.customer_id, "report": body.report})
        return to_dict(a, tech)


@app.get("/technicians", tags=["interventions"])
def technicians(_=Depends(require_roles("agent"))):
    with db.session() as s:
        return [{"id": t.id, "name": t.name, "zones": t.zones.split(","), "load": t.load}
                for t in s.scalars(select(Technician)).all()]
