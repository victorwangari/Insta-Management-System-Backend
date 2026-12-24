from types import SimpleNamespace

import pytest

from app import create_app
from app.auth import decorators
from app.extensions import db
from app.models import AuditLog, UserProfile
from app.routes import users


@pytest.fixture
def app():
    application = create_app("testing", {
        "SUPABASE_URL": "https://example.supabase.co",
        "SUPABASE_SECRET_KEY": "test-secret",
    })

    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def add_profile(role="owner"):
    profile = UserProfile(
        supabase_user_id="user-123",
        full_name="Test User",
        email="owner@example.com",
        role=role,
        is_active=True,
    )
    db.session.add(profile)
    db.session.commit()
    return profile


def authenticate(monkeypatch):
    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        lambda token: {"sub": "user-123"},
    )


class FakeAdmin:
    def __init__(self):
        self.invited_emails = []
        self.deleted_ids = []

    def invite_user_by_email(self, email):
        self.invited_emails.append(email)
        return SimpleNamespace(
            user=SimpleNamespace(id="new-user-456")
        )

    def delete_user(self, user_id):
        self.deleted_ids.append(user_id)


class FakeSupabase:
    def __init__(self):
        self.auth = SimpleNamespace(admin=FakeAdmin())


def setup_supabase(monkeypatch):
    fake = FakeSupabase()
    monkeypatch.setattr(users, "create_client", lambda *args: fake)
    return fake


def test_owner_can_list_users(app, client, monkeypatch):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)

    response = client.get(
        "/api/users",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 200
    assert len(response.json["users"]) == 1
    assert response.json["users"][0]["role"] == "owner"


def test_receptionist_cannot_list_users(app, client, monkeypatch):
    with app.app_context():
        add_profile(role="receptionist")

    authenticate(monkeypatch)

    response = client.get(
        "/api/users",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 403


def test_owner_can_invite_receptionist(app, client, monkeypatch):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)
    fake = setup_supabase(monkeypatch)

    response = client.post(
        "/api/users",
        json={
            "full_name": "New Receptionist",
            "email": "NEW@example.com",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 201
    assert response.json["user"]["role"] == "receptionist"
    assert response.json["user"]["email"] == "new@example.com"
    assert fake.auth.admin.invited_emails == ["new@example.com"]

    with app.app_context():
        profile = db.session.execute(
            db.select(UserProfile).where(
                UserProfile.supabase_user_id == "new-user-456"
            )
        ).scalar_one()

        audit = db.session.execute(
            db.select(AuditLog).where(
                AuditLog.action == "user.created"
            )
        ).scalar_one()

        assert profile.role == "receptionist"
        assert audit.after_data["role"] == "receptionist"


def test_receptionist_cannot_invite_users(app, client, monkeypatch):
    with app.app_context():
        add_profile(role="receptionist")

    authenticate(monkeypatch)

    response = client.post(
        "/api/users",
        json={
            "full_name": "Another User",
            "email": "another@example.com",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 403


def test_user_creation_rejects_role_assignment(app, client, monkeypatch):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)

    response = client.post(
        "/api/users",
        json={
            "full_name": "Another User",
            "email": "another@example.com",
            "role": "owner",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"full_name": "", "email": "valid@example.com"},
        {"full_name": "Test", "email": "invalid-email"},
        {"full_name": "A" * 151, "email": "valid@example.com"},
    ],
)
def test_user_creation_rejects_invalid_data(
    app, client, monkeypatch, payload
):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)

    response = client.post(
        "/api/users",
        json=payload,
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 400


def test_user_creation_rejects_duplicate_email(app, client, monkeypatch):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)
    fake = setup_supabase(monkeypatch)

    response = client.post(
        "/api/users",
        json={
            "full_name": "Duplicate User",
            "email": "OWNER@example.com",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 409
    assert fake.auth.admin.invited_emails == []


def test_user_creation_handles_supabase_invitation_failure(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)

    def fail_invitation(*args):
        raise RuntimeError("Invitation failed")

    fake = FakeSupabase()
    fake.auth.admin.invite_user_by_email = fail_invitation
    monkeypatch.setattr(users, "create_client", lambda *args: fake)

    response = client.post(
        "/api/users",
        json={
            "full_name": "New Receptionist",
            "email": "new@example.com",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 502


def test_user_creation_requires_supabase_configuration(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    app.config["SUPABASE_SECRET_KEY"] = ""
    authenticate(monkeypatch)

    response = client.post(
        "/api/users",
        json={
            "full_name": "New Receptionist",
            "email": "new@example.com",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 503


def test_user_creation_cleans_up_invitation_if_database_commit_fails(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    authenticate(monkeypatch)
    fake = setup_supabase(monkeypatch)

    def fail_commit():
        raise RuntimeError("Simulated database failure")

    monkeypatch.setattr(db.session, "commit", fail_commit)

    response = client.post(
        "/api/users",
        json={
            "full_name": "New Receptionist",
            "email": "new@example.com",
        },
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 500
    assert fake.auth.admin.deleted_ids == ["new-user-456"]

    with app.app_context():
        profile = db.session.execute(
            db.select(UserProfile).where(
                UserProfile.email == "new@example.com"
            )
        ).scalar_one_or_none()

        assert profile is None
