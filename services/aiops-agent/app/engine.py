"""Moteur de diagnostic : signaux observés + runbooks -> hypothèses explicables + actions proposées."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import httpx
import yaml

log = logging.getLogger(__name__)
RUNBOOKS = yaml.safe_load((Path(__file__).parent / "runbooks.yaml").read_text(encoding="utf-8"))

ALERT_TO_RUNBOOK = {
    "CrmServiceDown": "ServiceDown", "CrmServiceStopped": "ServiceDown", "CrmPodCrashLooping": "ServiceDown",
    "CrmHighErrorRate": "HighErrorRate", "CrmHighLatencyP95": "HighLatency",
    "CrmEventConsumerErrors": "EventConsumerErrors", "CrmComplaintSpike": "ComplaintSpike",
    "FalcoSuspiciousShell": "SecurityRuntimeAlert", "FalcoAlert": "SecurityRuntimeAlert",
}


def _holds(condition: str, s: dict) -> bool:
    if condition == "always":
        return True
    if condition in s:
        return bool(s[condition])
    try:
        key, op, val = condition.split()
        actual = s.get(key)
        if actual is None:
            return False
        return actual > float(val) if op == ">" else actual < float(val)
    except ValueError:
        return False


def diagnose(runbook_key: str, signals: dict, context: dict | None = None) -> dict:
    rb = RUNBOOKS[runbook_key]
    ctx = {"service": signals.get("service", "?"), "pod": (context or {}).get("pod", "<pod>")}
    hypotheses = [h["cause"] for h in rb["hypotheses"] if _holds(h["when"], signals)]
    # « always » sert de repli : on ne le garde que s'il est seul
    specific = [h["cause"] for h in rb["hypotheses"] if h["when"] != "always" and _holds(h["when"], signals)]
    if specific:
        hypotheses = specific
    actions = [{**a, "command": a["command"].format(**ctx), "rollback": a["rollback"].format(**ctx)} for a in rb["actions"]]
    summary = template_summary(rb["title"], signals, hypotheses)
    llm_summary = llm_summarize(rb["title"], signals, hypotheses, actions)
    return {"runbook": runbook_key, "title": rb["title"], "severity": rb["severity"],
            "hypotheses": hypotheses, "actions": actions, "summary": llm_summary or summary,
            "summary_method": "llm" if llm_summary else "template"}


def _fmt(v, pct=False, unit=""):
    if v is None:
        return "n/d"
    return f"{v * 100:.1f} %" if pct else f"{v:.2f}{unit}"


def template_summary(title: str, s: dict, hypotheses: list[str]) -> str:
    parts = [f"{title} sur {s.get('service')}."]
    metrics = []
    if s.get("up") == 0:
        metrics.append("cible Prometheus DOWN")
    if s.get("error_ratio") is not None:
        metrics.append(f"erreurs 5xx {_fmt(s['error_ratio'], pct=True)}")
    if s.get("p95_latency_s") is not None:
        metrics.append(f"latence p95 {_fmt(s['p95_latency_s'], unit=' s')}")
    if s.get("restarts"):
        metrics.append(f"{int(s['restarts'])} redémarrage(s) en 15 min")
    if s.get("cpu_ratio") is not None:
        metrics.append(f"CPU {_fmt(s['cpu_ratio'], pct=True)} de la limite")
    if s.get("recent_errors"):
        metrics.append(f"{s['recent_errors']} log(s) d'erreur récents")
    if metrics:
        parts.append("Signaux : " + ", ".join(metrics) + ".")
    if hypotheses:
        parts.append("Cause la plus probable : " + hypotheses[0])
    parts.append("Aucune action n'a été exécutée : validation humaine requise.")
    return " ".join(parts)


def llm_summarize(title: str, signals: dict, hypotheses: list[str], actions: list[dict]) -> str | None:
    """Résumé en langage naturel par un LLM (optionnel). Le LLM ne reçoit aucun outil d'exécution."""
    url = os.getenv("LLM_API_URL")
    if not url:
        return None
    payload = {k: v for k, v in signals.items() if k not in ("pods",)}
    prompt = (
        "Tu es un assistant SRE en lecture seule. Résume l'incident en 4 phrases maximum, en français, "
        "pour un opérateur : impact, cause probable, action recommandée (parmi la liste) et risque. "
        "N'invente aucune donnée.\n"
        f"Incident : {title}\nSignaux : {json.dumps(payload, ensure_ascii=False, default=str)[:3000]}\n"
        f"Hypothèses : {hypotheses}\nActions autorisées : {[a['action'] for a in actions]}"
    )
    try:
        r = httpx.post(f"{url.rstrip('/')}/chat/completions",
                       headers={"Authorization": f"Bearer {os.getenv('LLM_API_KEY', '')}"},
                       json={"model": os.getenv("LLM_MODEL", "llama3.1"), "temperature": 0.1,
                             "messages": [{"role": "user", "content": prompt}]}, timeout=15.0)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        log.warning("Résumé LLM indisponible : %s", exc)
        return None


def detect(signals: dict) -> list[str]:
    """Détection proactive (scan périodique) : quels runbooks s'appliquent ?"""
    found = []
    if signals.get("up") == 0:
        found.append("ServiceDown")
    if (signals.get("error_ratio") or 0) > 0.05:
        found.append("HighErrorRate")
    if (signals.get("p95_latency_s") or 0) > 1.0:
        found.append("HighLatency")
    if (signals.get("consumer_errors_per_s") or 0) > 0.05:
        found.append("EventConsumerErrors")
    return found
