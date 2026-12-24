import pytest

from app import create_app
from app.auth.decorators import require_role
from app.auth import decorators
from app.extensions import db
from app.models import UserProfile


@pytest.fixture
def app():
    application = create_app("testing")

    @application.get("/api/test/owner-only")
    @require_role("owner")
    def owner_only():
        return {"message": "Owner access granted"}, 200

    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def add_profile(role):
    profile = UserProfile(
        supabase_user_id="user-123",
        full_name="Test User",
        email="test@example.com",
        role=role,
        is_active=True,
    )
    db.session.add(profile)
    db.session.commit()


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [
        ("owner", 200),
        ("receptionist", 403),
    ],
)
def test_owner_only_endpoint_enforces_role(
    app, client, monkeypatch, role, expected_status
):
    with app.app_context():
        add_profile(role)

    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        lambda token: {"sub": "user-123"},
    )

    response = client.get(
        "/api/test/owner-only",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == expected_status
