"""billing-service : vérification automatique des factures contestées et émission d'avoirs."""

from __future__ import annotations

import random
import secrets
from datetime import datetime, timezone

from fastapi import Depends, HTTPException
from prometheus_client import Counter
from sqlalchemy import DateTime, Float, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, publish, settings, to_local
from crmcommon import topics as T
from crmcommon.auth import can_access_customer, current_user, require_roles
from crmcommon.db import Base, db

CREDITS = Counter("crm_credits_issued_total", "Avoirs émis automatiquement")
CREDIT_AMOUNT = Counter("crm_credits_amount_tnd_total", "Montant cumulé des avoirs (TND)")
CHECKS = Counter("crm_invoice_checks_total", "Vérifications de facture", ["outcome"])

ANOMALIES = [
    ("Frais de roaming facturés sans déplacement à l'étranger", 18.5),
    ("Option « Data+ 10 Go » facturée deux fois", 12.0),
    ("Frais de résiliation appliqués par erreur", 35.0),
    ("Promotion fidélité non appliquée", 9.9),
]


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = mapped_column(String(14), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    period: Mapped[str] = mapped_column(String(7))
    subscription_tnd: Mapped[float] = mapped_column(Float)
    options_tnd: Mapped[float] = mapped_column(Float)
    anomaly_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    anomaly_tnd: Mapped[float] = mapped_column(Float, default=0.0)

    @property
    def total(self) -> float:
        return round(self.subscription_tnd + self.options_tnd + self.anomaly_tnd, 3)


class Credit(Base):
    __tablename__ = "credits"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(10), index=True)
    complaint_id: Mapped[str] = mapped_column(String(12), unique=True)
    invoice_id: Mapped[str] = mapped_column(String(14))
    amount_tnd: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


def seed() -> None:
    with db.session() as s:
        if s.scalar(select(func.count()).select_from(Invoice)):
            return
        rnd = random.Random(7)
        period = datetime.now(timezone.utc).strftime("%Y-%m")
        for i in range(1, 241):
            label, amount = (rnd.choice(ANOMALIES) if i % 3 == 0 else (None, 0.0))
            s.add(Invoice(id=f"F-{period.replace('-', '')}-{i:04d}", customer_id=f"C{i:04d}", period=period,
                          subscription_tnd=rnd.choice([29.9, 45.0, 59.0, 79.0]),
                          options_tnd=rnd.choice([0.0, 5.0, 10.0]), anomaly_label=label, anomaly_tnd=amount))


def inv_dict(i: Invoice) -> dict:
    return {"id": i.id, "customer_id": i.customer_id, "period": i.period, "subscription_tnd": i.subscription_tnd,
            "options_tnd": i.options_tnd, "extra_tnd": i.anomaly_tnd, "total_tnd": i.total}


def on_classified(data: dict) -> None:
    if data["category"] != "billing":
        return
    with db.session() as s:
        if s.scalar(select(Credit).where(Credit.complaint_id == data["complaint_id"])):
            return
        inv = s.scalars(select(Invoice).where(Invoice.customer_id == data["customer_id"])
                        .order_by(Invoice.period.desc())).first()
        if inv is None:
            CHECKS.labels("no_invoice").inc()
            publish(T.BILLING_EXPLAINED, {"complaint_id": data["complaint_id"], "customer_id": data["customer_id"],
                                          "summary": "aucune facture trouvée sur la période."})
            return
        if inv.anomaly_label:
            credit = Credit(id=f"AV-{secrets.token_hex(3).upper()}", customer_id=inv.customer_id,
                            complaint_id=data["complaint_id"], invoice_id=inv.id, amount_tnd=inv.anomaly_tnd,
                            reason=inv.anomaly_label)
            s.add(credit)
            inv.anomaly_label, inv.anomaly_tnd = None, 0.0  # facture corrigée
            CHECKS.labels("anomaly").inc()
            CREDITS.inc()
            CREDIT_AMOUNT.inc(credit.amount_tnd)
            publish(T.BILLING_CREDIT_ISSUED, {
                "complaint_id": data["complaint_id"], "customer_id": credit.customer_id, "credit_id": credit.id,
                "invoice_id": inv.id, "amount_tnd": credit.amount_tnd, "reason": credit.reason,
            })
        else:
            CHECKS.labels("ok").inc()
            publish(T.BILLING_EXPLAINED, {
                "complaint_id": data["complaint_id"], "customer_id": inv.customer_id, "invoice_id": inv.id,
                "summary": f"facture {inv.id} = abonnement {inv.subscription_tnd} TND + options "
                           f"{inv.options_tnd} TND, total {inv.total} TND.",
            })


app = create_app(
    "billing-service",
    metadata=Base.metadata,
    on_startup=seed,
    description="Contrôle automatique des factures contestées, émission d'avoirs",
    subscriptions={T.COMPLAINT_CLASSIFIED: on_classified},
)


@app.post("/demo/anomaly/{customer_id}", tags=["démonstration"])
def demo_anomaly(customer_id: str, _=Depends(require_roles("admin"))):
    """Remet une erreur sur la dernière facture, pour rejouer la démonstration (DEMO_MODE uniquement)."""
    if not settings.demo_mode:
        raise HTTPException(404, "Réservé au mode démonstration")
    with db.session() as s:
        inv = s.scalars(select(Invoice).where(Invoice.customer_id == customer_id)
                        .order_by(Invoice.period.desc())).first()
        if not inv:
            raise HTTPException(404, "Aucune facture")
        inv.anomaly_label, inv.anomaly_tnd = ANOMALIES[0]
        return inv_dict(inv)


@app.get("/invoices", tags=["facturation"])
def invoices(customer_id: str, user=Depends(current_user)):
    if not can_access_customer(user, customer_id):
        return []
    with db.session() as s:
        return [inv_dict(i) for i in s.scalars(select(Invoice).where(Invoice.customer_id == customer_id)).all()]


@app.get("/credits", tags=["facturation"])
def credits(customer_id: str | None = None, user=Depends(current_user)):
    with db.session() as s:
        stmt = select(Credit).order_by(Credit.at.desc()).limit(200)
        if customer_id:
            if not can_access_customer(user, customer_id):
                return []
            stmt = stmt.where(Credit.customer_id == customer_id)
        elif not set(user["roles"]) & {"admin", "agent"}:
            return []
        return [{"id": c.id, "customer_id": c.customer_id, "complaint_id": c.complaint_id, "amount_tnd": c.amount_tnd,
                 "reason": c.reason, "at": to_local(c.at).isoformat()} for c in s.scalars(stmt).all()]
