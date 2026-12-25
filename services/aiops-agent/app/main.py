"""aiops-agent : agent d'exploitation en lecture seule.

Cycle contrôlé (PDF, §6.3) : Observer -> Diagnostiquer -> Proposer -> Autoriser -> (Exécuter par un humain)
-> Vérifier -> Tracer. L'agent n'exécute JAMAIS d'action : il ne possède ni shell, ni droits d'écriture
Kubernetes (Role RBAC limité à get/list pods). Toute décision est journalisée (audit).
"""

from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, Request, Response
from prometheus_client import Counter, Gauge
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

from crmcommon import create_app, publish, settings
from crmcommon import topics as T
from crmcommon.auth import decode_token, require_roles
from crmcommon.db import Base, db

from .collectors import collect
from .engine import ALERT_TO_RUNBOOK, RUNBOOKS, detect, diagnose

WEBHOOK_TOKEN = os.getenv("ALERT_WEBHOOK_TOKEN", "")
OBSERVABILITY_ROLES = {r.strip() for r in os.getenv("OBSERVABILITY_ROLES", "admin").split(",") if r.strip()}
SERVICES = [s.strip() for s in os.getenv("WATCHED_SERVICES", "customer-service,complaint-service,ai-service,"
            "diagnostic-service,outage-service,billing-service,appointment-service,notification-service,"
            "feedback-service,analytics-service").split(",")]

INCIDENTS = Counter("crm_aiops_incidents_total", "Incidents ouverts par l'agent", ["runbook", "source"])
DECISIONS = Counter("crm_aiops_decisions_total", "Décisions humaines sur les propositions", ["decision"])
MTTR = Gauge("crm_aiops_mttr_minutes", "Temps moyen de rétablissement (min)")
MTTD = Gauge("crm_aiops_mttd_minutes", "Temps moyen de détection (min)")
OPEN = Gauge("crm_aiops_open_incidents", "Incidents d'exploitation ouverts")


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(d):
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


class Incident(Base):
    __tablename__ = "ops_incidents"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(120), index=True)
    service: Mapped[str] = mapped_column(String(40))
    runbook: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(120))
    severity: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(15))  # alertmanager | scan | simulation
    status: Mapped[str] = mapped_column(String(15), default="DIAGNOSED")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[str] = mapped_column(Text)
    summary_method: Mapped[str] = mapped_column(String(10))
    hypotheses: Mapped[str] = mapped_column(Text)
    signals: Mapped[str] = mapped_column(Text)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Proposal(Base):
    __tablename__ = "ops_proposals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey("ops_incidents.id"), index=True)
    action: Mapped[str] = mapped_column(String(200))
    command: Mapped[str] = mapped_column(Text)
    risk: Mapped[str] = mapped_column(String(10))
    prerequisites: Mapped[str] = mapped_column(Text)
    rollback: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="PROPOSED")
    decided_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Audit(Base):
    __tablename__ = "ops_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(60))
    incident_id: Mapped[str | None] = mapped_column(String(12), nullable=True)
    details: Mapped[str] = mapped_column(Text)


def audit(s, actor: str, action: str, incident_id: str | None, details: str) -> None:
    s.add(Audit(actor=actor, action=action, incident_id=incident_id, details=details, at=now()))


def refresh_kpis(s) -> None:
    rows = s.scalars(select(Incident)).all()
    resolved = [i for i in rows if i.resolved_at]
    if resolved:
        MTTR.set(sum((aware(i.resolved_at) - aware(i.started_at)).total_seconds() for i in resolved) / 60 / len(resolved))
    if rows:
        MTTD.set(sum(max(0, (aware(i.opened_at) - aware(i.started_at)).total_seconds()) for i in rows) / 60 / len(rows))
    OPEN.set(sum(1 for i in rows if i.resolved_at is None))


def open_incident(service: str, runbook: str, source: str, signals: dict, started_at: datetime | None = None,
                  context: dict | None = None) -> dict | None:
    fingerprint = f"{runbook}:{service}"
    with db.session() as s:
        existing = s.scalar(select(Incident).where(Incident.fingerprint == fingerprint,
                                                   Incident.resolved_at.is_(None)))
        if existing:
            return None  # déduplication : un seul incident ouvert par (runbook, service)
        result = diagnose(runbook, signals, context)
        inc = Incident(
            id=f"OPS-{secrets.token_hex(2).upper()}", fingerprint=fingerprint, service=service, runbook=runbook,
            title=result["title"], severity=result["severity"], source=source,
            started_at=started_at or now(), opened_at=now(), summary=result["summary"],
            summary_method=result["summary_method"], hypotheses=json.dumps(result["hypotheses"], ensure_ascii=False),
            signals=json.dumps(signals, ensure_ascii=False, default=str),
        )
        s.add(inc)
        s.flush()
        for a in result["actions"]:
            s.add(Proposal(incident_id=inc.id, action=a["action"], command=a["command"], risk=a["risk"],
                           prerequisites=a["prerequisites"], rollback=a["rollback"]))
        audit(s, "aiops-agent", "incident_opened", inc.id, f"{runbook} sur {service} ({source})")
        INCIDENTS.labels(runbook, source).inc()
        s.flush()
        refresh_kpis(s)
        publish(T.OPS_INCIDENT_OPENED, {"incident_id": inc.id, "service": service, "runbook": runbook,
                                        "severity": inc.severity, "summary": inc.summary})
        return incident_dict(s, inc)


def incident_dict(s, inc: Incident) -> dict:
    proposals = s.scalars(select(Proposal).where(Proposal.incident_id == inc.id).order_by(Proposal.id)).all()
    return {
        "id": inc.id, "service": inc.service, "runbook": inc.runbook, "title": inc.title, "severity": inc.severity,
        "source": inc.source, "status": inc.status, "started_at": aware(inc.started_at).isoformat(),
        "opened_at": aware(inc.opened_at).isoformat(),
        "resolved_at": aware(inc.resolved_at).isoformat() if inc.resolved_at else None,
        "summary": inc.summary, "summary_method": inc.summary_method, "hypotheses": json.loads(inc.hypotheses),
        "signals": json.loads(inc.signals), "resolution_note": inc.resolution_note,
        "proposals": [{"id": p.id, "action": p.action, "command": p.command, "risk": p.risk,
                       "prerequisites": p.prerequisites, "rollback": p.rollback, "status": p.status,
                       "decided_by": p.decided_by} for p in proposals],
    }


app = create_app("aiops-agent", metadata=Base.metadata,
                 description="Agent AIOps en lecture seule : détection, diagnostic, propositions validées par un humain")


# ---------------- Passerelle d'observabilité (nginx auth_request) ----------------
@app.get("/authz/observability", include_in_schema=False)
def authz_observability(request: Request):
    """Appelé par nginx avant chaque requête vers Grafana, Prometheus, Alertmanager, Kafka UI.
    Le jeton OIDC est lu dans le cookie « tc_at » (déposé par le frontend) ou l'en-tête Authorization."""
    if not settings.auth_enabled:
        return Response(status_code=204)
    token = request.cookies.get("tc_at") or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token:
        return Response(status_code=401)
    try:
        user = decode_token(token)
    except Exception:
        return Response(status_code=401)
    if not OBSERVABILITY_ROLES.intersection(user.get("roles", [])):
        return Response(status_code=403)
    return Response(status_code=204, headers={"X-Auth-User": user.get("preferred_username") or ""})


# ---------------- Entrées : Alertmanager, scan périodique, simulation ----------------
@app.post("/alerts", tags=["aiops"])
def alertmanager_webhook(payload: dict, authorization: str | None = Header(default=None)):
    if WEBHOOK_TOKEN and authorization != f"Bearer {WEBHOOK_TOKEN}":
        raise HTTPException(401, "Jeton webhook invalide")
    opened = []
    for alert in payload.get("alerts", []):
        if alert.get("status") != "firing":
            continue
        labels = alert.get("labels", {})
        runbook = ALERT_TO_RUNBOOK.get(labels.get("alertname", ""))
        if not runbook:
            continue
        service = labels.get("crm_service") or labels.get("service") or labels.get("container") or "inconnu"
        started = alert.get("startsAt")
        started_at = datetime.fromisoformat(started.replace("Z", "+00:00")) if started else None
        inc = open_incident(service, runbook, "alertmanager", collect(service), started_at,
                            {"pod": labels.get("pod", "<pod>")})
        if inc:
            opened.append(inc["id"])
    return {"opened": opened}


@app.post("/falco", tags=["aiops"])
def falco_webhook(event: dict, authorization: str | None = Header(default=None)):
    """Événements Falcosidekick (sécurité runtime) -> incident SecurityRuntimeAlert."""
    if WEBHOOK_TOKEN and authorization != f"Bearer {WEBHOOK_TOKEN}":
        raise HTTPException(401, "Jeton webhook invalide")
    fields = event.get("output_fields", {})
    pod = fields.get("k8s.pod.name") or "<pod>"
    parts = pod.split("-")
    service = "-".join(parts[:-2]) if len(parts) > 2 else (fields.get("container.name") or "inconnu")
    signals = {"service": service, "falco_rule": event.get("rule"), "falco_priority": event.get("priority"),
               "falco_output": event.get("output"), "pod": pod, "up": 1}
    inc = open_incident(service, "SecurityRuntimeAlert", "falco", signals, context={"pod": pod})
    return {"opened": [inc["id"]] if inc else []}


@app.post("/internal/jobs/scan", include_in_schema=False)
def scan():
    """CronJob (toutes les 5 min) : détection proactive, en plus des alertes Prometheus."""
    opened = []
    for service in SERVICES:
        signals = collect(service)
        for runbook in detect(signals):
            inc = open_incident(service, runbook, "scan", signals)
            if inc:
                opened.append(inc["id"])
    return {"scanned": len(SERVICES), "opened": opened}


@app.post("/scan", tags=["aiops"])
def scan_now(_=Depends(require_roles("admin"))):
    """Déclenchement manuel du scan depuis la console (normalement lancé par le CronJob)."""
    return scan()


SIMULATIONS = {
    "ServiceDown": {"up": 0, "restarts": 4, "memory_ratio": 0.97, "recent_errors": 2,
                    "recent_logs": ['{"level": "ERROR", "msg": "MemoryError while loading batch"}',
                                    '{"level": "CRITICAL", "msg": "worker exited"}']},
    "HighErrorRate": {"up": 1, "error_ratio": 0.23, "db_down": True, "recent_errors": 3,
                      "recent_logs": ['{"level": "ERROR", "msg": "OperationalError: connection refused (postgres:5432)"}']},
    "HighLatency": {"up": 1, "p95_latency_s": 2.4, "cpu_ratio": 0.93, "error_ratio": 0.01},
    "EventConsumerErrors": {"up": 1, "consumer_errors_per_s": 0.4, "recent_errors": 1,
                            "recent_logs": ['{"level": "ERROR", "msg": "KeyError: \'zone\' in complaint.classified"}']},
    "ComplaintSpike": {"up": 1, "complaint_rate_per_min": 45, "active_outages": 1},
    "SecurityRuntimeAlert": {"up": 1, "falco_rule": "Terminal shell in container"},
}


class SimulationIn(BaseModel):
    runbook: str = Field(description="ServiceDown | HighErrorRate | HighLatency | EventConsumerErrors | "
                                     "ComplaintSpike | SecurityRuntimeAlert")
    service: str = "notification-service"


@app.post("/simulate", tags=["aiops"])
def simulate(body: SimulationIn, user=Depends(require_roles("admin"))):
    """Incident à partir de données simulées (démonstration, exercices du cours)."""
    if body.runbook not in SIMULATIONS:
        raise HTTPException(422, f"Runbook inconnu : {list(SIMULATIONS)}")
    signals = {"service": body.service, **SIMULATIONS[body.runbook], "simulated": True}
    inc = open_incident(body.service, body.runbook, "simulation", signals, context={"pod": f"{body.service}-7d9f8-abcde"})
    if not inc:
        raise HTTPException(409, "Un incident identique est déjà ouvert")
    return inc


# ---------------- Console d'exploitation ----------------
@app.get("/incidents", tags=["aiops"])
def list_incidents(open_only: bool = False, _=Depends(require_roles("admin"))):
    with db.session() as s:
        stmt = select(Incident).order_by(Incident.opened_at.desc()).limit(100)
        if open_only:
            stmt = stmt.where(Incident.resolved_at.is_(None))
        return [incident_dict(s, i) for i in s.scalars(stmt).all()]


@app.get("/incidents/{incident_id}", tags=["aiops"])
def get_incident(incident_id: str, _=Depends(require_roles("admin"))):
    with db.session() as s:
        inc = s.get(Incident, incident_id)
        if not inc:
            raise HTTPException(404, "Incident introuvable")
        return incident_dict(s, inc)


class DecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


@app.post("/incidents/{incident_id}/proposals/{proposal_id}/{decision}", tags=["aiops"])
def decide(incident_id: str, proposal_id: int, decision: str, body: DecisionIn | None = None,
           user=Depends(require_roles("admin"))):
    """Autoriser ou refuser une action. L'agent n'exécute rien : l'opérateur lance la commande lui-même
    (ou via un pipeline d'automatisation aux privilèges limités)."""
    if decision not in ("approve", "reject"):
        raise HTTPException(422, "decision = approve | reject")
    with db.session() as s:
        p = s.get(Proposal, proposal_id)
        inc = s.get(Incident, incident_id)
        if not p or not inc or p.incident_id != incident_id:
            raise HTTPException(404, "Proposition introuvable")
        if p.status != "PROPOSED":
            raise HTTPException(409, "Décision déjà prise")
        actor = user.get("preferred_username") or user.get("sub") or "inconnu"
        p.status = "APPROVED" if decision == "approve" else "REJECTED"
        p.decided_by, p.decided_at = actor, now()
        if decision == "approve":
            inc.status = "ACTION_APPROVED"
        DECISIONS.labels(decision).inc()
        audit(s, actor, f"proposal_{decision}", incident_id,
              f"{p.action} | risque {p.risk} | {(body.comment if body else '') or ''}")
        return {"proposal_id": p.id, "status": p.status, "decided_by": actor,
                "next_step": f"Exécuter manuellement puis vérifier les SLI : {p.command}" if decision == "approve" else None}


class ResolveIn(BaseModel):
    note: str = Field(min_length=3, max_length=1000)


@app.post("/incidents/{incident_id}/resolve", tags=["aiops"])
def resolve_incident(incident_id: str, body: ResolveIn, user=Depends(require_roles("admin"))):
    with db.session() as s:
        inc = s.get(Incident, incident_id)
        if not inc:
            raise HTTPException(404, "Incident introuvable")
        if inc.resolved_at:
            raise HTTPException(409, "Déjà résolu")
        verification = collect(inc.service) if inc.source != "simulation" else {"simulated": True}
        inc.status, inc.resolved_at, inc.resolution_note = "RESOLVED", now(), body.note
        actor = user.get("preferred_username") or "inconnu"
        audit(s, actor, "incident_resolved", incident_id,
              f"{body.note} | vérification post-action : {json.dumps(verification, default=str)[:500]}")
        s.flush()
        refresh_kpis(s)
        return incident_dict(s, inc)


@app.get("/audit", tags=["aiops"])
def audit_log(limit: int = 100, _=Depends(require_roles("admin"))):
    with db.session() as s:
        rows = s.scalars(select(Audit).order_by(Audit.id.desc()).limit(min(limit, 500))).all()
        return [{"at": aware(a.at).isoformat(), "actor": a.actor, "action": a.action, "incident_id": a.incident_id,
                 "details": a.details} for a in rows]


@app.get("/kpis", tags=["aiops"])
def ops_kpis(_=Depends(require_roles("admin"))):
    with db.session() as s:
        refresh_kpis(s)
        total = s.scalar(select(func.count()).select_from(Incident)) or 0
        return {"incidents_total": total, "open": OPEN._value.get(), "mttr_minutes": round(MTTR._value.get(), 1),
                "mttd_minutes": round(MTTD._value.get(), 1), "runbooks": list(RUNBOOKS)}
