import pytest

from app import create_app
from app.auth import decorators
from app.auth.supabase_jwt import SupabaseTokenError
from app.extensions import db
from app.models import UserProfile


@pytest.fixture
def app():
    application = create_app("testing")

    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def add_profile(role="receptionist", active=True):
    profile = UserProfile(
        supabase_user_id="user-123",
        full_name="Test User",
        email="test@example.com",
        role=role,
        is_active=active,
    )
    db.session.add(profile)
    db.session.commit()
    return profile


def mock_valid_token(monkeypatch):
    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        lambda token: {"sub": "user-123"},
    )


def test_auth_me_requires_authorization_header(client):
    response = client.get("/api/auth/me")

    assert response.status_code == 401


def test_auth_me_rejects_malformed_authorization_header(client):
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Basic test-token"},
    )

    assert response.status_code == 401


def test_auth_me_rejects_invalid_supabase_token(client, monkeypatch):
    def reject_token(token):
        raise SupabaseTokenError("Invalid token")

    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        reject_token,
    )

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer invalid-token"},
    )

    assert response.status_code == 401


def test_auth_me_rejects_user_without_profile(client, monkeypatch):
    mock_valid_token(monkeypatch)

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 403


def test_auth_me_rejects_inactive_profile(app, client, monkeypatch):
    with app.app_context():
        add_profile(active=False)

    mock_valid_token(monkeypatch)

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 403


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_auth_me_returns_active_user_profile(
    app, client, monkeypatch, role
):
    with app.app_context():
        profile_id = add_profile(role=role).id

    mock_valid_token(monkeypatch)

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 200
    assert response.json["id"] == profile_id
    assert response.json["supabase_user_id"] == "user-123"
    assert response.json["full_name"] == "Test User"
    assert response.json["email"] == "test@example.com"
    assert response.json["role"] == role
    assert response.json["is_active"] is True
