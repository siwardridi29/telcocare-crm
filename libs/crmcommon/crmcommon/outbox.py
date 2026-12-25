"""Fiabilité des événements : outbox transactionnelle (émission) et inbox (réception).

Problème : écrire en base PUIS publier dans Kafka, ce sont deux systèmes. Si l'un des deux échoue,
la base et les événements ne racontent plus la même histoire.

Solution : l'événement est écrit dans la table ``outbox_events`` DANS la même transaction que la
donnée métier. Il est envoyé juste après le commit ; en cas d'échec, un relais le renvoie.
La livraison est donc « au moins une fois » : côté réception, la table ``processed_events``
écarte les doublons (même ``event_id``).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from prometheus_client import Gauge
from sqlalchemy import JSON, DateTime, Integer, String, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from . import events
from .config import settings
from .db import Base, db

log = logging.getLogger(__name__)

PENDING = Gauge("crm_outbox_pending", "Événements enregistrés mais pas encore envoyés à Kafka", ["crm_service"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(40), unique=True)
    topic: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    event_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    consumer: Mapped[str] = mapped_column(String(40), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


def dispatch(event_ids: list[str] | None = None) -> int:
    """Envoie les événements en attente, dans l'ordre. Sans ``event_ids`` : ceux qui attendent depuis 5 s."""
    sent = 0
    with db.new_session() as s:
        stmt = select(OutboxEvent).where(OutboxEvent.sent_at.is_(None)).order_by(OutboxEvent.seq)
        if event_ids is not None:
            stmt = stmt.where(OutboxEvent.event_id.in_(event_ids))
        else:
            stmt = stmt.where(OutboxEvent.created_at < _now() - timedelta(seconds=5)).limit(100)
        # SKIP LOCKED : deux réplicas du même service n'envoient pas le même événement
        for row in s.scalars(stmt.with_for_update(skip_locked=True)).all():
            try:
                events.deliver(row.topic, row.payload)
            except Exception:
                log.warning("Envoi de %s reporté : le relais réessaiera", row.topic)
                break
            row.sent_at = _now()
            sent += 1
    return sent


def purge() -> None:
    with db.new_session() as s:
        s.execute(delete(OutboxEvent).where(OutboxEvent.sent_at < _now() - timedelta(days=1)))
        s.execute(delete(ProcessedEvent).where(ProcessedEvent.at < _now() - timedelta(days=7)))


class Relay:
    """Fil d'exécution qui renvoie les événements restés en attente (sidecar ou Kafka indisponible)."""

    def __init__(self, interval: float = 5.0):
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        rounds = 0
        while not self._stop.wait(self.interval):
            try:
                dispatch()
                with db.new_session() as s:
                    n = s.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.sent_at.is_(None)))
                PENDING.labels(settings.service_name).set(n or 0)
                rounds += 1
                if rounds % 720 == 0:
                    purge()
            except Exception:
                log.exception("Relais outbox : nouvelle tentative au prochain passage")

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="outbox-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=6)
