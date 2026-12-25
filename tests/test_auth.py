"""Vérification des jetons Keycloak : signature, expiration, rôles et cloisonnement des clients."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from crmcommon import auth

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def keycloak_key(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())


def token(key=KEY, exp=300, role="client", customer="C0012"):
    return jwt.encode({"sub": "u", "preferred_username": "client1", "realm_access": {"roles": [role]},
                       "customer_id": customer, "aud": "account", "exp": time.time() + exp}, key, algorithm="RS256")


def test_valid_token():
    user = auth.decode_token(token())
    assert user["roles"] == ["client"] and user["customer_id"] == "C0012"
    assert auth.can_access_customer(user, "C0012") and not auth.can_access_customer(user, "C0045")


def test_forged_or_expired_token_rejected():
    with pytest.raises(jwt.InvalidSignatureError):
        auth.decode_token(token(key=OTHER))
    with pytest.raises(jwt.ExpiredSignatureError):
        auth.decode_token(token(exp=-60))
    with pytest.raises(jwt.InvalidTokenError):
        auth.decode_token(jwt.encode({"sub": "u", "exp": time.time() + 60}, None, algorithm="none"))


def test_role_check():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        auth.require_roles("admin")(auth.decode_token(token()))
    assert e.value.status_code == 403
    assert auth.require_roles("agent")(auth.decode_token(token(role="admin")))
