import jwt
import pytest

from app import create_app
from app.auth import supabase_jwt
from app.auth.supabase_jwt import (
    SupabaseTokenError,
    verify_supabase_token,
)


@pytest.fixture
def app():
    return create_app(
        "testing",
        {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-publishable-key",
        },
    )


def test_missing_token_is_rejected(app):
    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token("")


def test_malformed_token_is_rejected(app):
    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token("not-a-valid-jwt")


def test_unsupported_algorithm_is_rejected(app):
    token = jwt.encode(
        {"sub": "test-user"},
        "test-secret",
        algorithm="HS384",
    )

    with app.app_context():
        with pytest.raises(SupabaseTokenError):
            verify_supabase_token(token)


def test_es256_token_uses_es256_verifier(app, monkeypatch):
    expected = {"sub": "test-user", "role": "authenticated"}

    monkeypatch.setattr(
        supabase_jwt,
        "_verify_es256_token",
        lambda token: expected,
    )

    token = jwt.encode(
        {"sub": "test-user"},
        "test-secret",
        algorithm="HS256",
    )

    # Change only the JWT header to exercise ES256 dispatch.
    header, payload, signature = token.split(".")
    import base64
    import json

    header_data = json.loads(
        base64.urlsafe_b64decode(header + "=" * (-len(header) % 4))
    )
    header_data["alg"] = "ES256"

    encoded_header = base64.urlsafe_b64encode(
        json.dumps(header_data, separators=(",", ":")).encode()
    ).decode().rstrip("=")

    forged_dispatch_token = ".".join(
        [encoded_header, payload, signature]
    )

    with app.app_context():
        assert verify_supabase_token(forged_dispatch_token) == expected


def test_hs256_token_uses_legacy_verifier(app, monkeypatch):
    expected = {"sub": "test-user", "role": "authenticated"}

    monkeypatch.setattr(
        supabase_jwt,
        "_verify_legacy_hs256_token",
        lambda token: expected,
    )

    token = jwt.encode(
        {"sub": "test-user"},
        "test-secret",
        algorithm="HS256",
    )

    with app.app_context():
        assert verify_supabase_token(token) == expected
