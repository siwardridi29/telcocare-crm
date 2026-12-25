"""Comptes de connexion des clients, créés dans Keycloak par son API d'administration.

Le microservice utilise un compte technique (client « telcocare-registration ») qui a seulement le droit de gérer
les utilisateurs. Le mot de passe est transmis à Keycloak et n'est jamais enregistré ni journalisé ici.
"""

from __future__ import annotations

import logging
import os

import httpx
from fastapi import HTTPException

from crmcommon import settings

log = logging.getLogger(__name__)
CLIENT_ID = "telcocare-registration"
UNAVAILABLE = "Création de compte momentanément indisponible. Réessayez dans quelques minutes."


def _client() -> httpx.Client:
    """Client HTTP déjà authentifié comme compte technique."""
    try:
        r = httpx.post(f"{settings.keycloak_url}/realms/{settings.keycloak_realm}/protocol/openid-connect/token", timeout=10,
                       data={"grant_type": "client_credentials", "client_id": CLIENT_ID,
                             "client_secret": os.getenv("REGISTRATION_CLIENT_SECRET", "")})
        r.raise_for_status()
    except httpx.HTTPError as exc:
        log.error("Compte technique Keycloak refusé ou injoignable : %s", exc)
        raise HTTPException(503, UNAVAILABLE) from exc
    return httpx.Client(base_url=f"{settings.keycloak_url}/admin/realms/{settings.keycloak_realm}", timeout=10,
                        headers={"Authorization": f"Bearer {r.json()['access_token']}"})


def create_account(*, username: str, password: str, first_name: str, last_name: str, email: str, customer_id: str) -> str:
    """Crée le compte et renvoie son identifiant Keycloak. Le groupe « clients » donne uniquement le rôle client."""
    with _client() as kc:
        try:
            r = kc.post("/users", json={
                "username": username, "email": email, "firstName": first_name, "lastName": last_name, "enabled": True,
                "attributes": {"customer_id": [customer_id]}, "groups": ["clients"],
                "credentials": [{"type": "password", "value": password, "temporary": False}],
            })
        except httpx.HTTPError as exc:
            log.error("Keycloak injoignable : %s", exc)
            raise HTTPException(503, UNAVAILABLE) from exc
    if r.status_code == 201:
        return r.headers["Location"].rsplit("/", 1)[-1]
    if r.status_code == 409:
        raise HTTPException(409, "Cet identifiant ou cet e-mail est déjà utilisé.")
    if r.status_code == 400:
        raise HTTPException(422, "Informations refusées. Vérifiez le mot de passe : 10 caractères minimum, avec une majuscule, "
                                 "un chiffre et un caractère spécial, et différent de l'identifiant.")
    log.error("Création de compte refusée par Keycloak : HTTP %s", r.status_code)
    raise HTTPException(503, UNAVAILABLE)


def delete_account(user_id: str) -> None:
    """Annule la création si la fiche client n'a pas pu être enregistrée."""
    try:
        with _client() as kc:
            kc.delete(f"/users/{user_id}").raise_for_status()
    except (httpx.HTTPError, HTTPException):
        log.exception("Compte Keycloak %s à supprimer à la main", user_id)
