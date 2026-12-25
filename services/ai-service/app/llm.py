"""Option : affiner la classification avec un LLM compatible OpenAI (Ollama, vLLM, API cloud).

Activé uniquement si LLM_API_URL est défini. Le LLM ne fait que proposer une catégorie ;
le résultat est validé (catégories autorisées) et les règles restent la référence en cas d'échec.
"""

from __future__ import annotations

import json
import logging
import os

import httpx

log = logging.getLogger(__name__)
ALLOWED = {"internet", "mobile", "billing", "offer", "security", "other"}

PROMPT = (
    "Tu classes des réclamations d'un opérateur télécom tunisien. Réponds UNIQUEMENT en JSON "
    '{"category": "internet|mobile|billing|offer|security|other", "sentiment": "negative|neutral|positive"}. '
    "Réclamation : "
)


def enabled() -> bool:
    return bool(os.getenv("LLM_API_URL"))


def refine(description: str) -> dict | None:
    if not enabled():
        return None
    try:
        resp = httpx.post(
            f"{os.environ['LLM_API_URL'].rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {os.getenv('LLM_API_KEY', '')}"},
            json={
                "model": os.getenv("LLM_MODEL", "llama3.1"),
                "temperature": 0,
                "messages": [{"role": "user", "content": PROMPT + description[:1500]}],
            },
            timeout=float(os.getenv("LLM_TIMEOUT", "8")),
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        result = json.loads(content[content.find("{"): content.rfind("}") + 1])
        if result.get("category") in ALLOWED:
            return result
    except Exception as exc:
        log.warning("LLM indisponible, classification par règles : %s", exc)
    return None
