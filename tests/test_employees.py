import pytest

from app import create_app
from app.auth import decorators
from app.extensions import db
from app.models import AuditLog, Employee, UserProfile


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


def create_employee(
    full_name="Jane Cleaner",
    phone="0712345678",
    employee_code=None,
    is_active=True,
):
    employee = Employee(
        full_name=full_name,
        phone=phone,
        employee_code=employee_code,
        is_active=is_active,
    )
    db.session.add(employee)
    db.session.commit()
    return employee.id


def test_employees_require_authentication(client):
    response = client.get("/api/employees")
    assert response.status_code == 401


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_both_roles_can_list_active_employees(
    app, client, monkeypatch, role
):
    with app.app_context():
        add_profile(role)
        create_employee()
        create_employee(
            full_name="Inactive Cleaner",
            phone="0722222222",
            is_active=False,
        )

    headers = authenticate(monkeypatch)
    response = client.get("/api/employees", headers=headers)

    assert response.status_code == 200
    assert len(response.json["employees"]) == 1
    assert response.json["employees"][0]["full_name"] == "Jane Cleaner"


def test_owner_can_list_inactive_employees(app, client, monkeypatch):
    with app.app_context():
        add_profile()
        create_employee()
        create_employee(
            full_name="Inactive Cleaner",
            phone="0722222222",
            is_active=False,
        )

    headers = authenticate(monkeypatch)
    response = client.get(
        "/api/employees?include_inactive=true",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json["employees"]) == 2


def test_owner_can_create_employee_and_audit_is_recorded(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    headers = authenticate(monkeypatch)
    response = client.post(
        "/api/employees",
        headers=headers,
        json={
            "full_name": "Jane Cleaner",
            "phone": "0712345678",
            "employee_code": "CLN-001",
            "email": "jane@example.com",
            "notes": "Carpet cleaning",
        },
    )

    assert response.status_code == 201
    assert response.json["employee"]["full_name"] == "Jane Cleaner"
    assert response.json["employee"]["employee_code"] == "CLN-001"
    assert response.json["employee"]["is_active"] is True

    with app.app_context():
        employee = db.session.execute(
            db.select(Employee).where(
                Employee.employee_code == "CLN-001"
            )
        ).scalar_one()

        audit = db.session.execute(
            db.select(AuditLog).where(
                AuditLog.action == "employee.created"
            )
        ).scalar_one()

        assert employee.phone == "0712345678"
        assert audit.entity_id == employee.id
        assert audit.after_data["full_name"] == "Jane Cleaner"


def test_receptionist_cannot_create_employee(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile("receptionist")

    headers = authenticate(monkeypatch)
    response = client.post(
        "/api/employees",
        headers=headers,
        json={
            "full_name": "Jane Cleaner",
            "phone": "0712345678",
        },
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"full_name": "Jane Cleaner"},
        {"phone": "0712345678"},
        {"full_name": "", "phone": "0712345678"},
        {"full_name": "Jane Cleaner", "phone": ""},
        {"full_name": "Jane Cleaner", "phone": 712345678},
        {"full_name": "J" * 151, "phone": "0712345678"},
        {
            "full_name": "Jane Cleaner",
            "phone": "0712345678",
            "is_active": False,
        },
        {
            "full_name": "Jane Cleaner",
            "phone": "0712345678",
            "unknown": "value",
        },
    ],
)
def test_employee_creation_rejects_invalid_data(
    app, client, monkeypatch, payload
):
    with app.app_context():
        add_profile()

    headers = authenticate(monkeypatch)
    response = client.post(
        "/api/employees",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 400


def test_owner_can_update_employee(app, client, monkeypatch):
    with app.app_context():
        add_profile()
        employee_id = create_employee()

    headers = authenticate(monkeypatch)
    response = client.patch(
        f"/api/employees/{employee_id}",
        headers=headers,
        json={
            "full_name": "Jane Updated",
            "phone": "0799999999",
        },
    )

    assert response.status_code == 200
    assert response.json["employee"]["full_name"] == "Jane Updated"
    assert response.json["employee"]["phone"] == "0799999999"


def test_receptionist_cannot_update_employee(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile("receptionist")
        employee_id = create_employee()

    headers = authenticate(monkeypatch)
    response = client.patch(
        f"/api/employees/{employee_id}",
        headers=headers,
        json={"full_name": "Changed Name"},
    )

    assert response.status_code == 403


def test_owner_can_deactivate_employee(app, client, monkeypatch):
    with app.app_context():
        add_profile()
        employee_id = create_employee()

    headers = authenticate(monkeypatch)
    response = client.patch(
        f"/api/employees/{employee_id}",
        headers=headers,
        json={"is_active": False},
    )

    assert response.status_code == 200
    assert response.json["employee"]["is_active"] is False

    with app.app_context():
        employee = db.session.get(Employee, employee_id)
        assert employee is not None
        assert employee.is_active is False


def test_employee_update_rejects_empty_payload(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()
        employee_id = create_employee()

    headers = authenticate(monkeypatch)
    response = client.patch(
        f"/api/employees/{employee_id}",
        headers=headers,
        json={},
    )

    assert response.status_code == 400


def test_employee_update_returns_404_for_missing_employee(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()

    headers = authenticate(monkeypatch)
    response = client.patch(
        "/api/employees/missing-id",
        headers=headers,
        json={"full_name": "Changed"},
    )

    assert response.status_code == 404


def test_duplicate_employee_code_returns_conflict(
    app, client, monkeypatch
):
    with app.app_context():
        add_profile()
        create_employee(employee_code="CLN-001")

    headers = authenticate(monkeypatch)
    response = client.post(
        "/api/employees",
        headers=headers,
        json={
            "full_name": "Another Cleaner",
            "phone": "0722222222",
            "employee_code": "CLN-001",
        },
    )

    assert response.status_code == 409
