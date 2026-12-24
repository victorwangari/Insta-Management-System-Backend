from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app import create_app
from app.auth import supabase_jwt
from app.auth.supabase_jwt import (
    SupabaseTokenError,
    verify_supabase_token,
)


SUPABASE_URL = "https://example.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"


@pytest.fixture
def app():
    return create_app(
        "testing",
        {
            "SUPABASE_URL": SUPABASE_URL,
            "SUPABASE_PUBLISHABLE_KEY": "test-publishable-key",
        },
    )


@pytest.fixture
def ec_keys():
    private_key = ec.generate_private_key(ec.SECP256R1())
    return private_key, private_key.public_key()


def make_es256_token(private_key, **overrides):
    now = datetime.now(timezone.utc)

    claims = {
        "sub": "user-123",
        "iss": ISSUER,
        "aud": "authenticated",
        "iat": now,
        "exp": now + timedelta(minutes=10),
        "email": "test@example.com",
    }
    claims.update(overrides)

    return jwt.encode(
        claims,
        private_key,
        algorithm="ES256",
        headers={"kid": "test-key"},
    )


def install_test_jwks(monkeypatch, public_key):
    class FakeJWKClient:
        def __init__(self, uri, timeout=5):
            assert uri == f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json"
            assert timeout == 5

        def get_signing_key_from_jwt(self, token):
            return SimpleNamespace(key=public_key)

    monkeypatch.setattr(supabase_jwt, "PyJWKClient", FakeJWKClient)


def test_valid_es256_signature_is_accepted(app, ec_keys, monkeypatch):
    private_key, public_key = ec_keys
    install_test_jwks(monkeypatch, public_key)
    token = make_es256_token(private_key)

    with app.app_context():
        claims = verify_supabase_token(token)

    assert claims["sub"] == "user-123"
    assert claims["aud"] == "authenticated"


@pytest.mark.parametrize(
    "claim_override",
    [
        {"iss": "https://wrong.supabase.co/auth/v1"},
        {"aud": "wrong-audience"},
        {
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
            "iat": datetime.now(timezone.utc) - timedelta(minutes=10),
        },
    ],
)
def test_invalid_es256_claims_are_rejected(
    app, ec_keys, monkeypatch, claim_override
):
    private_key, public_key = ec_keys
    install_test_jwks(monkeypatch, public_key)
    token = make_es256_token(private_key, **claim_override)

    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token(token)


def test_es256_token_with_wrong_signature_is_rejected(
    app, ec_keys, monkeypatch
):
    private_key, public_key = ec_keys
    another_private_key = ec.generate_private_key(ec.SECP256R1())

    install_test_jwks(monkeypatch, public_key)
    token = make_es256_token(another_private_key)

    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token(token)


def test_legacy_hs256_requires_successful_supabase_validation(
    app, monkeypatch
):
    secret = "test-only-secret-that-is-long-enough-for-hs256"
    now = datetime.now(timezone.utc)

    token = jwt.encode(
        {
            "sub": "user-123",
            "iss": ISSUER,
            "aud": "authenticated",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        secret,
        algorithm="HS256",
    )

    captured = {}

    def fake_get(url, headers, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["timeout"] = timeout
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"id": "user-123"},
        )

    monkeypatch.setattr(supabase_jwt.httpx, "get", fake_get)

    with app.app_context():
        claims = verify_supabase_token(token)

    assert claims["sub"] == "user-123"
    assert captured["url"] == f"{SUPABASE_URL}/auth/v1/user"
    assert captured["headers"]["apikey"] == "test-publishable-key"
    assert captured["headers"]["Authorization"] == f"Bearer {token}"
    assert captured["timeout"] == 5


def test_legacy_hs256_is_rejected_when_supabase_rejects_token(
    app, monkeypatch
):
    secret = "test-only-secret-that-is-long-enough-for-hs256"
    now = datetime.now(timezone.utc)

    token = jwt.encode(
        {
            "sub": "user-123",
            "iss": ISSUER,
            "aud": "authenticated",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        secret,
        algorithm="HS256",
    )

    monkeypatch.setattr(
        supabase_jwt.httpx,
        "get",
        lambda *args, **kwargs: SimpleNamespace(
            status_code=401,
            json=lambda: {},
        ),
    )

    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token(token)


def test_legacy_hs256_rejects_mismatched_supabase_identity(
    app, monkeypatch
):
    secret = "test-only-secret-that-is-long-enough-for-hs256"
    now = datetime.now(timezone.utc)

    token = jwt.encode(
        {
            "sub": "user-123",
            "iss": ISSUER,
            "aud": "authenticated",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        secret,
        algorithm="HS256",
    )

    monkeypatch.setattr(
        supabase_jwt.httpx,
        "get",
        lambda *args, **kwargs: SimpleNamespace(
            status_code=200,
            json=lambda: {"id": "different-user"},
        ),
    )

    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token(token)
