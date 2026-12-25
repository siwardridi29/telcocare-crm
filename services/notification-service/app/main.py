"""notification-service : messages SMS / e-mail / push vers les clients et les équipes.

L'envoi réel est simulé (journalisé). En production : binding Dapr de sortie
(Twilio, SMTP, SendGrid...) déclaré comme composant, sans changer le code métier.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

import httpx
from fastapi import Depends
from prometheus_client import Counter
from sqlalchemy import DateTime, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, invoke, settings, to_local
from crmcommon import topics as T
from crmcommon.auth import can_access_customer, current_user, require_roles
from crmcommon.db import Base, db

SENT = Counter("crm_notifications_sent_total", "Notifications envoyées", ["channel", "template"])
OUTPUT_BINDING = os.getenv("NOTIFY_BINDING", "")  # ex. « smtp » si un binding Dapr est déclaré


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recipient: Mapped[str] = mapped_column(String(30), index=True)  # C0001 ou team:<équipe>
    channel: Mapped[str] = mapped_column(String(10))
    template: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    related_id: Mapped[str | None] = mapped_column(String(14), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


def send(recipient: str, template: str, message: str, related_id: str | None = None, channel: str = "sms") -> None:
    with db.session() as s:
        s.add(Notification(recipient=recipient, channel=channel, template=template, message=message,
                           related_id=related_id))
    SENT.labels(channel, template).inc()
    if OUTPUT_BINDING and settings.dapr_enabled:
        try:
            httpx.post(f"{settings.dapr_base}/bindings/{OUTPUT_BINDING}",
                       json={"operation": "create", "data": message, "metadata": {"recipient": recipient}},
                       timeout=5.0)
        except Exception:
            logging.getLogger(__name__).warning("Binding de sortie %s indisponible", OUTPUT_BINDING)


def notify_zone(zone: str, template: str, message: str, related_id: str) -> int:
    try:
        customers = invoke("customer", f"internal/customers-by-zone/{zone}")
    except Exception:
        customers = []
    with db.session() as s:
        for c in customers:
            s.add(Notification(recipient=c["id"], channel="sms", template=template, message=message,
                               related_id=related_id))
    SENT.labels("sms", template).inc(len(customers))
    return len(customers)


HANDLERS = {
    T.COMPLAINT_SUBMITTED: lambda d: send(d["customer_id"], "ack",
        f"TelcoCare : votre réclamation {d['complaint_id']} est enregistrée. Suivi en temps réel sur votre espace.",
        d["complaint_id"]),
    T.DIAGNOSIS_COMPLETED: lambda d: send(d["customer_id"], f"diag_{d['result']}",
        f"Réclamation {d['complaint_id']} : {d['details']}", d["complaint_id"]),
    T.OUTAGE_DETECTED: lambda d: notify_zone(d["zone"], "outage_detected",
        f"TelcoCare : incident réseau en cours à {d['zone']}. Nos équipes interviennent, "
        f"rétablissement estimé vers {d['eta']}. Inutile de nous contacter.", d["outage_id"]),
    T.OUTAGE_RESOLVED: lambda d: notify_zone(d["zone"], "outage_resolved",
        f"TelcoCare : le service est rétabli à {d['zone']}. Merci de votre patience.", d["outage_id"]),
    T.BILLING_CREDIT_ISSUED: lambda d: send(d["customer_id"], "credit",
        f"Avoir de {d['amount_tnd']} TND appliqué sur votre prochaine facture : {d['reason']}.",
        d["complaint_id"], "email"),
    T.APPOINTMENT_PROPOSED: lambda d: send(d["customer_id"], "appointment_proposed",
        f"Choisissez un créneau d'intervention ({d['technician']}) dans votre espace client.", d["complaint_id"]),
    T.APPOINTMENT_BOOKED: lambda d: send(d["customer_id"], "appointment_booked",
        f"Rendez-vous confirmé le {d['slot']} avec {d['technician']}.", d["complaint_id"]),
    T.APPOINTMENT_CANCELLED: lambda d: send(d["customer_id"], "appointment_cancelled",
        f"Intervention annulée : {d['reason']}. Le service sera rétabli sans visite.", d["complaint_id"]),
    T.COMPLAINT_RESOLVED: lambda d: send(d["customer_id"], "resolved",
        f"Réclamation {d['complaint_id']} résolue. Donnez votre avis en 10 secondes dans votre espace.",
        d["complaint_id"]),
    T.COMPLAINT_ESCALATED: lambda d: (
        send(d["customer_id"], "escalated_customer",
             "Nous sommes désolés du délai : votre dossier est pris en charge en priorité.", d["complaint_id"]),
        send("team:agents", "escalated_team",
             f"Délai dépassé de {d['overdue_minutes']} min sur {d['complaint_id']}.",
             d["complaint_id"], "push"),
    ),
    T.COMPENSATION_ISSUED: lambda d: send(d["customer_id"], "compensation",
        f"Geste commercial : {d['data_bonus_gb']} Go offerts ({d['reason']}).", d.get("complaint_id")),
    T.CHURN_RISK_DETECTED: lambda d: send("team:agents", "churn_alert",
        f"Client {d['customer_id']} à risque de départ (score {d['score']}) : {', '.join(d['reasons'])}.",
        d["customer_id"], "push"),
}

app = create_app(
    "notification-service",
    metadata=Base.metadata,
    description="Notifications SMS, e-mail et push",
    subscriptions=HANDLERS,
)


def _dict(n: Notification) -> dict:
    return {"id": n.id, "recipient": n.recipient, "channel": n.channel, "template": n.template,
            "message": n.message, "related_id": n.related_id, "at": to_local(n.at).isoformat()}


@app.get("/notifications", tags=["notifications"])
def for_customer(customer_id: str, user=Depends(current_user)):
    if not can_access_customer(user, customer_id):
        return []
    with db.session() as s:
        rows = s.scalars(select(Notification).where(Notification.recipient == customer_id)
                         .order_by(Notification.id.desc()).limit(50)).all()
        return [_dict(n) for n in rows]


@app.get("/notifications/recent", tags=["notifications"])
def recent(limit: int = 50, _=Depends(require_roles("agent"))):
    with db.session() as s:
        rows = s.scalars(select(Notification).order_by(Notification.id.desc()).limit(min(limit, 200))).all()
        return [_dict(n) for n in rows]
