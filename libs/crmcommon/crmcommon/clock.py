"""Heure locale pour les textes lus par les clients (le stockage et les API restent en UTC)."""

from datetime import datetime, timedelta, timezone

# Tunisie : UTC+1 toute l'année, sans changement d'heure
LOCAL = timezone(timedelta(hours=1), "Africa/Tunis")


def to_local(at: datetime | str) -> datetime:
    if isinstance(at, str):
        at = datetime.fromisoformat(at.replace("Z", "+00:00"))
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(LOCAL)
