"""Authentification OAuth2/OIDC (Keycloak) et autorisation par rôles (RBAC applicatif).

Rôles du royaume « telcocare » :
- client : déposer et suivre ses propres réclamations
- agent  : traiter les réclamations et les pannes, voir la fiche client 360°
- admin  : pilotage, supervision technique et sécurité (possède aussi les droits de l'agent)
"""

from __future__ import annotations

import logging
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import settings

log = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False)
_jwk_client: jwt.PyJWKClient | None = None

DEMO_USER = {"sub": "demo", "preferred_username": "demo", "roles": ["admin"], "customer_id": None}


def _signing_key(token: str) -> Any:
    """Clé publique Keycloak qui a signé le jeton (mise en cache 10 min par PyJWKClient)."""
    global _jwk_client
    if _jwk_client is None:
        url = f"{settings.keycloak_url}/realms/{settings.keycloak_realm}/protocol/openid-connect/certs"
        _jwk_client = jwt.PyJWKClient(url, lifespan=600, timeout=5)
    return _jwk_client.get_signing_key_from_jwt(token).key


def decode_token(token: str) -> dict[str, Any]:
    # Signature et expiration vérifiées ; l'audience ne l'est pas (un seul client applicatif)
    claims = jwt.decode(token, _signing_key(token), algorithms=["RS256"], leeway=10,
                        options={"verify_aud": False, "require": ["exp"]})
    roles = claims.get("realm_access", {}).get("roles", [])
    return {
        "sub": claims.get("sub"),
        "preferred_username": claims.get("preferred_username"),
        "roles": roles,
        "customer_id": claims.get("customer_id"),
    }


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict[str, Any]:
    if not settings.auth_enabled:
        return DEMO_USER
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton manquant")
    try:
        return decode_token(creds.credentials)
    except Exception as exc:
        log.warning("Jeton refusé : %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton invalide") from exc


def require_roles(*roles: str):
    """Dépendance FastAPI : l'utilisateur doit posséder au moins un des rôles (admin passe partout)."""

    def checker(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        user_roles = set(user.get("roles", []))
        if "admin" in user_roles or user_roles.intersection(roles):
            return user
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Rôle insuffisant")

    return checker


def can_access_customer(user: dict[str, Any], customer_id: str) -> bool:
    """Un client ne voit que ses propres données ; le personnel voit tout."""
    roles = set(user.get("roles", []))
    if roles.intersection({"admin", "agent"}):
        return True
    return user.get("customer_id") == customer_id
