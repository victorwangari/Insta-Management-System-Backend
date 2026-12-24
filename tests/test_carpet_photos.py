from datetime import date
from io import BytesIO

import pytest

from app import create_app
from app.auth import decorators
from app.extensions import db
from app.models import (
    AuditLog,
    CarpetDetails,
    CarpetItem,
    CarpetPhoto,
    Customer,
    ServiceJob,
    UserProfile,
)
from app.models.core import generate_uuid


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


def add_profile(role="owner"):
    profile = UserProfile(
        supabase_user_id="user-123",
        full_name="Test User",
        email="test@example.com",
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
    return {"Authorization": "Bearer valid-token"}


def create_carpet_item():
    customer = Customer(
        client_record_id=generate_uuid(),
        name="Test Customer",
        phone="0712345678",
        location="Nairobi",
    )
    db.session.add(customer)
    db.session.flush()

    job = ServiceJob(
        client_record_id=generate_uuid(),
        job_number="IC-TEST-0001",
        customer_id=customer.id,
        service_type="carpet",
        job_date=date.today(),
        created_by="user-123",
        amount_charged=500,
        discount_amount=0,
        final_amount=500,
    )
    db.session.add(job)
    db.session.flush()

    details = CarpetDetails(
        client_record_id=generate_uuid(),
        job_id=job.id,
    )
    db.session.add(details)
    db.session.flush()

    item = CarpetItem(
        client_record_id=generate_uuid(),
        carpet_details_id=details.id,
        item_reference="CAR-001",
        length_ft=5,
        width_ft=4,
        area_sqft=20,
        line_amount=500,
    )
    db.session.add(item)
    db.session.commit()

    return item.id


def mock_storage(monkeypatch):
    from app.routes import carpet_photos

    monkeypatch.setattr(
        carpet_photos,
        "upload_carpet_photo",
        lambda item_id, file_bytes, filename: {
            "storage_path": f"{item_id}/test-photo.jpg",
            "original_filename": filename,
            "mime_type": "image/jpeg",
        },
    )
    monkeypatch.setattr(
        carpet_photos,
        "create_carpet_photo_url",
        lambda path: f"https://example.test/signed/{path}",
    )

    deleted_paths = []
    monkeypatch.setattr(
        carpet_photos,
        "delete_carpet_photo",
        lambda path: deleted_paths.append(path),
    )

    return deleted_paths


def test_photo_routes_require_authentication(client):
    response = client.get("/api/carpet-items/missing/photos")
    assert response.status_code == 401


def test_upload_returns_404_for_unknown_carpet_item(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    headers = authenticate(monkeypatch)
    response = client.post(
        "/api/carpet-items/missing/photos",
        headers=headers,
        data={
            "file": (BytesIO(b"fake image"), "carpet.jpg"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 404


def test_upload_requires_an_image_file(app, client, monkeypatch):
    with app.app_context():
        add_profile()
        item_id = create_carpet_item()

    headers = authenticate(monkeypatch)
    response = client.post(
        f"/api/carpet-items/{item_id}/photos",
        headers=headers,
        data={"photo_type": "before"},
    )

    assert response.status_code == 400
    assert "image file is required" in response.json["error"].lower()


def test_upload_rejects_invalid_photo_type(app, client, monkeypatch):
    with app.app_context():
        add_profile()
        item_id = create_carpet_item()

    headers = authenticate(monkeypatch)
    response = client.post(
        f"/api/carpet-items/{item_id}/photos",
        headers=headers,
        data={
            "photo_type": "invalid",
            "file": (BytesIO(b"fake image"), "carpet.jpg"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert "photo type" in response.json["error"].lower()


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_owner_and_receptionist_can_upload_and_list_photos(
    app, client, monkeypatch, role
):
    with app.app_context():
        add_profile(role)
        item_id = create_carpet_item()

    deleted_paths = mock_storage(monkeypatch)
    headers = authenticate(monkeypatch)

    upload_response = client.post(
        f"/api/carpet-items/{item_id}/photos",
        headers=headers,
        data={
            "photo_type": "before",
            "file": (BytesIO(b"fake image bytes"), "carpet.jpg"),
        },
        content_type="multipart/form-data",
    )

    assert upload_response.status_code == 201
    assert upload_response.json["photo"]["photo_type"] == "before"
    assert upload_response.json["photo"]["original_filename"] == "carpet.jpg"
    assert upload_response.json["photo"]["url"].startswith(
        "https://example.test/signed/"
    )

    with app.app_context():
        photo = db.session.execute(
            db.select(CarpetPhoto).where(
                CarpetPhoto.carpet_item_id == item_id
            )
        ).scalar_one()

        audit = db.session.execute(
            db.select(AuditLog).where(
                AuditLog.action == "carpet_photo.uploaded"
            )
        ).scalar_one()

        assert photo.storage_path == f"{item_id}/test-photo.jpg"
        assert photo.uploaded_by == "user-123"
        assert audit.entity_id == photo.id

    list_response = client.get(
        f"/api/carpet-items/{item_id}/photos",
        headers=headers,
    )

    assert list_response.status_code == 200
    assert len(list_response.json["photos"]) == 1
    assert list_response.json["photos"][0]["photo_type"] == "before"
    assert deleted_paths == []


def test_list_photos_returns_404_for_unknown_item(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    headers = authenticate(monkeypatch)
    response = client.get(
        "/api/carpet-items/missing/photos",
        headers=headers,
    )

    assert response.status_code == 404


def test_storage_failure_returns_502_without_creating_photo(
    app, client, monkeypatch
):
    from app.routes import carpet_photos

    with app.app_context():
        add_profile()
        item_id = create_carpet_item()

    monkeypatch.setattr(
        carpet_photos,
        "upload_carpet_photo",
        lambda *args: (_ for _ in ()).throw(
            carpet_photos.CarpetStorageError("Storage unavailable")
        ),
    )

    headers = authenticate(monkeypatch)
    response = client.post(
        f"/api/carpet-items/{item_id}/photos",
        headers=headers,
        data={
            "file": (BytesIO(b"fake image"), "carpet.jpg"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 502

    with app.app_context():
        assert db.session.execute(
            db.select(CarpetPhoto)
        ).scalars().all() == []
