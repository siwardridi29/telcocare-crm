"""Accès PostgreSQL (une base par microservice) avec SQLAlchemy 2."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import settings

log = logging.getLogger(__name__)
current_session: ContextVar[Session | None] = ContextVar("current_session", default=None)


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self) -> None:
        self.engine: Engine | None = None
        self.SessionLocal: sessionmaker | None = None

    def resolve_url(self) -> str:
        if settings.database_url:
            return settings.database_url
        if settings.dapr_enabled and settings.db_secret_name:
            # Secret lu via Dapr (le service n'a pas besoin d'accès direct à l'API Kubernetes)
            from .invoke import get_secret

            for attempt in range(10):
                try:
                    return get_secret(settings.db_secret_name)["DATABASE_URL"]
                except Exception:
                    log.warning("Secret %s indisponible (tentative %d)", settings.db_secret_name, attempt + 1)
                    time.sleep(2)
        return "sqlite+pysqlite:///:memory:"

    def init(self, metadata) -> None:
        url = self.resolve_url()
        if url.startswith("sqlite"):
            # En mémoire : une seule connexion partagée. Fichier (dev-local) : une connexion par fil.
            extra = {"poolclass": StaticPool} if ":memory:" in url else {}
            self.engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30}, **extra)
        else:
            self.engine = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)
        for attempt in range(15):
            try:
                metadata.create_all(self.engine)
                break
            except Exception:
                log.warning("Base de données indisponible (tentative %d)", attempt + 1)
                time.sleep(2)
        else:
            raise RuntimeError("Base de données inaccessible")
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

    @contextmanager
    def new_session(self) -> Iterator[Session]:
        """Transaction indépendante."""
        assert self.SessionLocal is not None, "Database.init() non appelé"
        s = self.SessionLocal()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Transaction métier : une session ouverte dans une autre la rejoint (tout ou rien),
        et les événements publiés partent après le commit."""
        outer = current_session.get()
        if outer is not None:
            yield outer
            outer.flush()
            return
        event_ids: list[str] = []
        with self.new_session() as s:
            token = current_session.set(s)
            try:
                yield s
                event_ids = s.info.get("outbox", [])
            finally:
                current_session.reset(token)
        if event_ids:
            from .outbox import dispatch

            try:
                dispatch(event_ids)
            except Exception:
                log.exception("Envoi immédiat impossible : le relais outbox prendra la suite")

    def ping(self) -> bool:
        if self.engine is None:
            return False
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False


db = Database()
