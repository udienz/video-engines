from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from ve_api import owner_auth
from ve_api.owner_auth import OwnerAuthError, verify_access_assertion, verify_id_token


@pytest.fixture
def signing_key():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk.update(kid="test-key", use="sig", alg="RS256")
    return private, {"keys": [jwk]}


def _token(private, **overrides):
    now = datetime.now(UTC)
    claims = {
        "iss": "https://auth.example/application/o/video-engines/",
        "aud": "video-engines",
        "sub": "owner-subject",
        "nonce": "one-time-nonce",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    claims.update(overrides)
    return jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test-key"})


def test_oidc_accepts_only_signature_issuer_audience_nonce_and_owner_subject(signing_key):
    private, jwks = signing_key
    settings = SimpleNamespace(
        oidc_issuer="https://auth.example/application/o/video-engines/",
        oidc_client_id="video-engines",
        owner_subject="owner-subject",
    )

    assert (
        verify_id_token(_token(private), jwks, settings, "one-time-nonce")["sub"] == "owner-subject"
    )
    # Membership, not a hardcoded subject, is resolved by the caller from the validated token.
    assert (
        verify_id_token(_token(private, sub="another-subject"), jwks, settings, "one-time-nonce")[
            "sub"
        ]
        == "another-subject"
    )
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for token, code in (
        (_token(private, nonce="wrong"), "auth.nonce_mismatch"),
        (_token(private, iss="https://attacker.example/"), "auth.unauthorized"),
        (_token(private, aud="another-client"), "auth.unauthorized"),
        (_token(private, exp=datetime.now(UTC) - timedelta(seconds=1)), "auth.unauthorized"),
        (_token(other_key), "auth.unauthorized"),
    ):
        with pytest.raises(OwnerAuthError) as error:
            verify_id_token(token, jwks, settings, "one-time-nonce")
        assert error.value.code == code


def test_cloudflare_access_checks_issuer_audience_expiry_and_signature(signing_key):
    private, jwks = signing_key
    valid = _token(private, iss="https://team.cloudflareaccess.com", aud="access-app")
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    verify_access_assertion(valid, jwks, "https://team.cloudflareaccess.com", "access-app")
    for token in (
        _token(private, iss="https://wrong.cloudflareaccess.com", aud="access-app"),
        _token(private, iss="https://team.cloudflareaccess.com", aud="wrong-app"),
        _token(
            private,
            iss="https://team.cloudflareaccess.com",
            aud="access-app",
            exp=datetime.now(UTC) - timedelta(seconds=1),
        ),
        _token(other_key, iss="https://team.cloudflareaccess.com", aud="access-app"),
    ):
        with pytest.raises(OwnerAuthError):
            verify_access_assertion(token, jwks, "https://team.cloudflareaccess.com", "access-app")


def test_oidc_discovery_uses_fake_provider_and_rejects_mismatched_issuer(monkeypatch):
    settings = SimpleNamespace(oidc_issuer="https://auth.example/application/o/video-engines/")
    metadata = {
        "issuer": settings.oidc_issuer,
        "authorization_endpoint": "https://auth.example/authorize",
        "token_endpoint": "https://auth.example/token",
        "jwks_uri": "https://auth.example/jwks",
    }

    class FakeResponse:
        def __init__(self, value):
            self.value = value

        def raise_for_status(self):
            return None

        def json(self):
            return self.value

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def get(self, url):
            if url.endswith("openid-configuration"):
                return FakeResponse(metadata)
            return FakeResponse({"keys": [{"kid": "fake"}]})

    monkeypatch.setattr(owner_auth.httpx, "AsyncClient", lambda **_: FakeClient())
    discovered, keys = asyncio.run(owner_auth._oidc(settings))
    assert discovered == metadata
    assert keys == {"keys": [{"kid": "fake"}]}

    metadata["issuer"] = "https://attacker.example/"
    with pytest.raises(OwnerAuthError):
        asyncio.run(owner_auth._oidc(settings))

    metadata["issuer"] = settings.oidc_issuer
    metadata["jwks_uri"] = "http://auth.example/jwks"
    with pytest.raises(OwnerAuthError):
        asyncio.run(owner_auth._oidc(settings))
