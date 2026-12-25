"""customer-service : référentiel clients et fiche client 360°."""

from __future__ import annotations

import random
from datetime import datetime, timezone

from fastapi import Depends, HTTPException
from prometheus_client import Gauge
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import Boolean, DateTime, Float, Integer, String, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, invoke, settings
from crmcommon import topics as T
from crmcommon.auth import can_access_customer, current_user, require_roles
from crmcommon.db import Base, db

from .accounts import create_account, delete_account

CUSTOMERS_AT_RISK = Gauge("crm_customers_at_risk", "Clients signalés à risque de départ")

OFFERS = ["Fibre 100M", "Fibre 1G", "ADSL 20M", "Box 4G", "Mobile Smart 30Go", "Mobile Pro Illimité"]
FIRST = ["Amine", "Sarra", "Mehdi", "Ines", "Youssef", "Rania", "Omar", "Mariem", "Karim", "Nour",
         "Hamza", "Yasmine", "Walid", "Salma", "Anis", "Emna", "Bilel", "Asma", "Fares", "Olfa"]
LAST = ["Ben Ali", "Trabelsi", "Jebali", "Gharbi", "Mansouri", "Bouazizi", "Hammami", "Chaabane",
        "Ayari", "Saidi", "Khelifi", "Dridi", "Sassi", "Mejri", "Riahi", "Ferchichi"]


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(10), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(20))
    zone: Mapped[str] = mapped_column(String(40), index=True)
    offer: Mapped[str] = mapped_column(String(60))
    line_id: Mapped[str] = mapped_column(String(20))
    segment: Mapped[str] = mapped_column(String(20), default="residential")
    churn_risk: Mapped[bool] = mapped_column(Boolean, default=False)
    churn_score: Mapped[int] = mapped_column(Integer, default=0)
    credits_tnd: Mapped[float] = mapped_column(Float, default=0.0)
    data_bonus_gb: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CustomerIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr | None = None
    phone: str = Field(pattern=r"^\+?[0-9 ]{8,15}$")
    zone: str
    offer: str
    segment: str = "residential"


class RegisterIn(BaseModel):
    first_name: str = Field(min_length=2, max_length=50)
    last_name: str = Field(min_length=2, max_length=60)
    email: EmailStr
    phone: str = Field(pattern=r"^\+?[0-9 ]{8,15}$")
    zone: str
    offer: str
    username: str = Field(pattern=r"^[a-z0-9._-]{3,30}$")
    password: SecretStr = Field(max_length=128)


def to_dict(c: Customer) -> dict:
    return {
        "id": c.id, "full_name": c.full_name, "email": c.email, "phone": c.phone, "zone": c.zone,
        "offer": c.offer, "line_id": c.line_id, "segment": c.segment, "churn_risk": c.churn_risk,
        "churn_score": c.churn_score, "credits_tnd": round(c.credits_tnd, 3),
        "data_bonus_gb": c.data_bonus_gb, "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def seed() -> None:
    """Jeu de données de démonstration : 240 clients répartis sur 8 zones."""
    with db.session() as s:
        if s.scalar(select(func.count()).select_from(Customer)):
            return
        rnd = random.Random(42)
        named = {12: ("Sarra", "Trabelsi"), 45: ("Mehdi", "Gharbi")}  # comptes client1 / client2 du realm Keycloak
        for i in range(1, 241):
            first, last = rnd.choice(FIRST), rnd.choice(LAST)
            first, last = named.get(i, (first, last))
            zone = T.ZONES[(i - 1) % len(T.ZONES)]
            s.add(Customer(
                id=f"C{i:04d}",
                full_name=f"{first} {last}",
                email=f"{first.lower()}.{last.lower().replace(' ', '')}{i}@example.tn",
                phone=f"+216 {rnd.randint(20, 99)} {rnd.randint(100, 999)} {rnd.randint(100, 999)}",
                zone=zone,
                offer=rnd.choice(OFFERS),
                line_id=f"L-{zone.replace(' ', '')[:3].upper()}-{i:05d}",
                segment="business" if i % 9 == 0 else "residential",
            ))


def check_zone(zone: str) -> None:
    if zone not in T.ZONES:
        raise HTTPException(422, f"Zone inconnue. Zones : {', '.join(T.ZONES)}")


def add_customer(s, full_name: str, email: str, phone: str, zone: str, offer: str, segment: str = "residential") -> Customer:
    """Ajoute une fiche avec le numéro client suivant."""
    n = int((s.scalar(select(func.max(Customer.id))) or "C0000")[1:]) + 1
    c = Customer(id=f"C{n:04d}", full_name=full_name, email=email, phone=phone, zone=zone, offer=offer, segment=segment,
                 line_id=f"L-{zone.replace(' ', '')[:3].upper()}-{n:05d}")
    s.add(c)
    try:
        s.flush()
    except IntegrityError as exc:  # deux inscriptions au même instant
        raise HTTPException(409, "Une autre inscription est en cours. Réessayez.") from exc
    return c


def on_churn(data: dict) -> None:
    with db.session() as s:
        c = s.get(Customer, data["customer_id"])
        if c:
            c.churn_risk = True
            c.churn_score = int(data.get("score", 0))
        CUSTOMERS_AT_RISK.set(s.scalar(select(func.count()).where(Customer.churn_risk.is_(True))) or 0)


def on_credit(data: dict) -> None:
    with db.session() as s:
        c = s.get(Customer, data["customer_id"])
        if c:
            c.credits_tnd += float(data.get("amount_tnd", 0))


def on_compensation(data: dict) -> None:
    with db.session() as s:
        c = s.get(Customer, data["customer_id"])
        if c:
            c.data_bonus_gb += int(data.get("data_bonus_gb", 0))


app = create_app(
    "customer-service",
    metadata=Base.metadata,
    on_startup=seed,
    description="Référentiel clients, fiche 360°, crédits et risque de départ",
    subscriptions={
        T.CHURN_RISK_DETECTED: on_churn,
        T.BILLING_CREDIT_ISSUED: on_credit,
        T.COMPENSATION_ISSUED: on_compensation,
    },
)


# ---------------- API publique (via frontend / ingress) ----------------
@app.get("/customers", tags=["clients"])
def list_customers(zone: str | None = None, at_risk: bool | None = None, q: str | None = None,
                   limit: int = 50, _=Depends(require_roles("agent"))):
    with db.session() as s:
        stmt = select(Customer)
        if zone:
            stmt = stmt.where(Customer.zone == zone)
        if at_risk is not None:
            stmt = stmt.where(Customer.churn_risk.is_(at_risk))
        if q:
            stmt = stmt.where(Customer.full_name.ilike(f"%{q}%") | Customer.id.ilike(f"%{q}%"))
        rows = s.scalars(stmt.order_by(Customer.id).limit(min(limit, 500))).all()
        return [to_dict(c) for c in rows]


@app.get("/customers/{customer_id}", tags=["clients"])
def get_customer(customer_id: str, user=Depends(current_user)):
    if not can_access_customer(user, customer_id):
        raise HTTPException(403, "Accès refusé")
    with db.session() as s:
        c = s.get(Customer, customer_id)
        if not c:
            raise HTTPException(404, "Client introuvable")
        return to_dict(c)


@app.post("/customers", status_code=201, tags=["clients"])
def create_customer(body: CustomerIn, _=Depends(require_roles("admin"))):
    check_zone(body.zone)
    with db.session() as s:
        return to_dict(add_customer(s, body.full_name, body.email or "", body.phone, body.zone, body.offer, body.segment))


@app.post("/register", status_code=201, tags=["clients"])
def register(body: RegisterIn):
    """Inscription d'un client (route publique) : fiche dans PostgreSQL et compte de connexion dans Keycloak.
    Les deux sont créés ensemble, ou aucun."""
    check_zone(body.zone)
    if body.offer not in OFFERS:
        raise HTTPException(422, f"Offre inconnue. Offres : {', '.join(OFFERS)}")
    account_id = None
    try:
        with db.session() as s:
            first, last = body.first_name.strip(), body.last_name.strip()
            c = add_customer(s, f"{first} {last}", body.email, body.phone, body.zone, body.offer)
            if settings.auth_enabled:
                account_id = create_account(username=body.username, password=body.password.get_secret_value(),
                                            email=body.email, first_name=first, last_name=last, customer_id=c.id)
            result = {"customer_id": c.id, "full_name": c.full_name, "username": body.username}
    except Exception:
        if account_id:
            delete_account(account_id)
        raise
    return result


@app.get("/customers/{customer_id}/360", tags=["clients"])
def customer_360(customer_id: str, _=Depends(require_roles("agent"))):
    """Vue 360° : agrège les données d'autres services via Dapr service invocation."""
    customer = get_customer(customer_id, user={"roles": ["admin"]})
    view = {"customer": customer, "complaints": [], "surveys": [], "partial": False}
    for key, app_id, path in (
        ("complaints", "complaint", f"internal/complaints?customer_id={customer_id}"),
        ("surveys", "feedback", f"internal/surveys?customer_id={customer_id}"),
    ):
        try:
            view[key] = invoke(app_id, path)
        except Exception:
            view["partial"] = True  # dégradation gracieuse si un service est indisponible
    return view


@app.get("/zones", tags=["clients"])
def zones():
    with db.session() as s:
        rows = s.execute(select(Customer.zone, func.count()).group_by(Customer.zone)).all()
        return [{"zone": z, "customers": n} for z, n in rows]


# ---------------- API interne (Dapr invocation uniquement, bloquée à l'ingress) ----------------
@app.get("/internal/customers/{customer_id}", include_in_schema=False)
def internal_customer(customer_id: str):
    return get_customer(customer_id, user={"roles": ["admin"]})


@app.get("/internal/customers-by-zone/{zone}", include_in_schema=False)
def internal_by_zone(zone: str):
    with db.session() as s:
        rows = s.scalars(select(Customer).where(Customer.zone == zone)).all()
        return [{"id": c.id, "phone": c.phone, "email": c.email, "full_name": c.full_name} for c in rows]
