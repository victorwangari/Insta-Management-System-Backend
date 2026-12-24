import pytest

from app import create_app
from app.auth import decorators
from app.extensions import db
from app.models import Customer, UserProfile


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


def authenticate(app, monkeypatch, role="receptionist", active=True):
    with app.app_context():
        add_profile(role=role, active=active)

    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        lambda token: {"sub": "user-123"},
    )

    return {"Authorization": "Bearer valid-token"}


def create_test_customer(name="Jane Doe", phone="0712345678"):
    customer = Customer(
        client_record_id=f"record-{phone}",
        name=name,
        phone=phone,
    )
    db.session.add(customer)
    db.session.commit()
    return customer.id


def test_customers_require_authentication(client):
    response = client.get("/api/customers")
    assert response.status_code == 401


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_both_roles_can_create_customer(app, client, monkeypatch, role):
    headers = authenticate(app, monkeypatch, role)

    response = client.post(
        "/api/customers",
        headers=headers,
        json={
            "name": "Jane Doe",
            "phone": "0712345678",
            "email": "jane@example.com",
            "location": "Gikambura",
        },
    )

    assert response.status_code == 201
    assert response.json["customer"]["name"] == "Jane Doe"
    assert response.json["customer"]["phone"] == "0712345678"
    assert response.json["customer"]["is_active"] is True


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "Jane Doe"},
        {"phone": "0712345678"},
        {"name": "", "phone": "0712345678"},
        {"name": "Jane Doe", "phone": ""},
    ],
)
def test_customer_creation_requires_name_and_phone(
    app, client, monkeypatch, payload
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/customers",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 400


def test_customer_creation_rejects_unknown_fields(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/customers",
        headers=headers,
        json={
            "name": "Jane Doe",
            "phone": "0712345678",
            "is_active": False,
        },
    )

    assert response.status_code == 400


def test_customer_creation_rejects_invalid_field_types(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/customers",
        headers=headers,
        json={
            "name": "Jane Doe",
            "phone": 712345678,
        },
    )

    assert response.status_code == 400


def test_customer_creation_rejects_overlong_fields(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/customers",
        headers=headers,
        json={
            "name": "J" * 151,
            "phone": "0712345678",
        },
    )

    assert response.status_code == 400


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_both_roles_can_list_customers(app, client, monkeypatch, role):
    headers = authenticate(app, monkeypatch, role)

    with app.app_context():
        create_test_customer()

    response = client.get("/api/customers", headers=headers)

    assert response.status_code == 200
    assert response.json["pagination"]["total"] == 1
    assert response.json["customers"][0]["name"] == "Jane Doe"


def test_customer_search_matches_name_and_phone(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        create_test_customer("Jane Doe", "0712345678")
        create_test_customer("John Smith", "0722222222")

    by_name = client.get(
        "/api/customers?search=Jane",
        headers=headers,
    )
    by_phone = client.get(
        "/api/customers?search=072222",
        headers=headers,
    )

    assert by_name.status_code == 200
    assert by_name.json["pagination"]["total"] == 1
    assert by_name.json["customers"][0]["name"] == "Jane Doe"

    assert by_phone.status_code == 200
    assert by_phone.json["pagination"]["total"] == 1
    assert by_phone.json["customers"][0]["name"] == "John Smith"


def test_customer_pagination(app, client, monkeypatch):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        for index in range(3):
            create_test_customer(
                name=f"Customer {index}",
                phone=f"070000000{index}",
            )

    response = client.get(
        "/api/customers?page=1&per_page=2",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json["customers"]) == 2
    assert response.json["pagination"]["total"] == 3
    assert response.json["pagination"]["pages"] == 2


def test_customer_list_rejects_invalid_pagination(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.get(
        "/api/customers?page=0",
        headers=headers,
    )

    assert response.status_code == 400


def test_get_customer_returns_404_for_missing_customer(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.get(
        "/api/customers/nonexistent",
        headers=headers,
    )

    assert response.status_code == 404


def test_customer_can_be_updated(app, client, monkeypatch):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()

    response = client.patch(
        f"/api/customers/{customer_id}",
        headers=headers,
        json={
            "name": "Jane Updated",
            "location": "Kikuyu",
        },
    )

    assert response.status_code == 200
    assert response.json["customer"]["name"] == "Jane Updated"
    assert response.json["customer"]["location"] == "Kikuyu"


def test_customer_update_rejects_unknown_fields(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()

    response = client.patch(
        f"/api/customers/{customer_id}",
        headers=headers,
        json={"client_record_id": "changed"},
    )

    assert response.status_code == 400


def test_customer_can_be_deactivated_without_deleting_record(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()

    response = client.delete(
        f"/api/customers/{customer_id}",
        headers=headers,
    )

    assert response.status_code == 200

    listing = client.get("/api/customers", headers=headers)
    assert listing.json["pagination"]["total"] == 0

    detail = client.get(
        f"/api/customers/{customer_id}",
        headers=headers,
    )

    assert detail.status_code == 200
    assert detail.json["customer"]["is_active"] is False


def test_inactive_customer_cannot_be_updated(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()
        customer = db.session.get(Customer, customer_id)
        customer.is_active = False
        db.session.commit()

    response = client.patch(
        f"/api/customers/{customer_id}",
        headers=headers,
        json={"name": "Changed"},
    )

    assert response.status_code == 409


def test_inactive_profile_cannot_access_customers(
    app, client, monkeypatch
):
    headers = authenticate(
        app, monkeypatch, active=False
    )

    response = client.get("/api/customers", headers=headers)

    assert response.status_code == 403
