import pytest

from app import create_app
from app.auth import decorators
from app.extensions import db
from app.models import Customer, UserProfile, ServiceJob, AuditLog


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


def authenticate(app, monkeypatch, role="receptionist", active=True):
    with app.app_context():
        profile = UserProfile(
            supabase_user_id="user-123",
            full_name="Test User",
            email="test@example.com",
            role=role,
            is_active=active,
        )
        db.session.add(profile)
        db.session.commit()

    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        lambda token: {"sub": "user-123"},
    )

    return {"Authorization": "Bearer valid-token"}


def create_test_customer():
    customer = Customer(
        client_record_id="customer-record-1",
        name="Jane Doe",
        phone="0712345678",
        location="Gikambura",
    )
    db.session.add(customer)
    db.session.commit()
    return customer.id


def test_jobs_require_authentication(client):
    response = client.get("/api/jobs")
    assert response.status_code == 401


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_both_roles_can_create_jobs(app, client, monkeypatch, role):
    headers = authenticate(app, monkeypatch, role)

    with app.app_context():
        customer_id = create_test_customer()

    response = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "customer_id": customer_id,
            "service_type": "carpet",
            "job_date": "2026-12-24",
            "notes": "Three carpets received.",
        },
    )

    assert response.status_code == 201
    job = response.json["job"]

    assert job["job_number"].startswith("IC-20261224-")
    assert job["customer"]["name"] == "Jane Doe"
    assert job["service_type"] == "carpet"
    assert job["status"] == "open"
    assert job["invoice_status"] == "draft"

    if role == "receptionist":
        assert "amount_charged" not in job
        assert "discount_amount" not in job
        assert "final_amount" not in job
    else:
        assert job["amount_charged"] == "0.00"
        assert job["discount_amount"] == "0.00"
        assert job["final_amount"] == "0.00"

    with app.app_context():
        saved_job = db.session.execute(
            db.select(ServiceJob)
        ).scalar_one()

        audit = db.session.execute(
            db.select(AuditLog).where(
                AuditLog.entity_id == saved_job.id
            )
        ).scalar_one()

        assert saved_job.created_by == "user-123"
        assert audit.action == "job.created"
        assert audit.entity_type == "service_job"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"customer_id": "customer-1"},
        {"service_type": "carpet"},
        {"customer_id": "", "service_type": "carpet"},
        {"customer_id": "customer-1", "service_type": "unknown"},
    ],
)
def test_job_creation_rejects_invalid_required_fields(
    app, client, monkeypatch, payload
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 400


def test_job_creation_rejects_financial_and_system_fields(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "customer_id": "customer-1",
            "service_type": "carpet",
            "amount_charged": 5000,
            "status": "completed",
            "invoice_status": "approved",
            "job_number": "CUSTOM-001",
        },
    )

    assert response.status_code == 400


def test_job_creation_requires_active_customer(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "customer_id": "missing-customer",
            "service_type": "carpet",
        },
    )

    assert response.status_code == 404


def test_job_creation_rejects_invalid_date(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()

    response = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "customer_id": customer_id,
            "service_type": "carpet",
            "job_date": "24-12-2026",
        },
    )

    assert response.status_code == 400


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_list_jobs_with_role_based_financial_visibility(
    app, client, monkeypatch, role
):
    headers = authenticate(app, monkeypatch, role)

    with app.app_context():
        customer_id = create_test_customer()

    for service_type in ["carpet", "sofa", "laundry"]:
        response = client.post(
            "/api/jobs",
            headers=headers,
            json={
                "customer_id": customer_id,
                "service_type": service_type,
            },
        )
        assert response.status_code == 201

    response = client.get("/api/jobs", headers=headers)

    assert response.status_code == 200
    assert len(response.json["jobs"]) == 3
    assert response.json["pagination"]["total"] == 3

    for job in response.json["jobs"]:
        if role == "receptionist":
            assert "final_amount" not in job
        else:
            assert "final_amount" in job


def test_list_jobs_search_and_service_type_filter(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()

    for service_type in ["carpet", "sofa", "laundry"]:
        response = client.post(
            "/api/jobs",
            headers=headers,
            json={
                "customer_id": customer_id,
                "service_type": service_type,
            },
        )
        assert response.status_code == 201

    response = client.get(
        "/api/jobs?service_type=carpet",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json["pagination"]["total"] == 1
    assert response.json["jobs"][0]["service_type"] == "carpet"

    response = client.get(
        "/api/jobs?search=Jane Doe",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json["pagination"]["total"] == 3

    response = client.get(
        "/api/jobs?search=0712345678",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json["pagination"]["total"] == 3


def test_list_jobs_pagination_and_validation(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer_id = create_test_customer()

    for _ in range(3):
        response = client.post(
            "/api/jobs",
            headers=headers,
            json={
                "customer_id": customer_id,
                "service_type": "carpet",
            },
        )
        assert response.status_code == 201

    response = client.get(
        "/api/jobs?page=1&per_page=2",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json["jobs"]) == 2
    assert response.json["pagination"]["total"] == 3
    assert response.json["pagination"]["pages"] == 2

    response = client.get(
        "/api/jobs?page=2&per_page=2",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json["jobs"]) == 1

    response = client.get(
        "/api/jobs?page=0",
        headers=headers,
    )
    assert response.status_code == 400

    response = client.get(
        "/api/jobs?per_page=0",
        headers=headers,
    )
    assert response.status_code == 400

    response = client.get(
        "/api/jobs?service_type=invalid",
        headers=headers,
    )
    assert response.status_code == 400


@pytest.mark.parametrize("role", ["owner", "receptionist"])
def test_get_individual_job_with_role_based_financial_visibility(
    app, client, monkeypatch, role
):
    headers = authenticate(app, monkeypatch, role)

    with app.app_context():
        customer_id = create_test_customer()

    create_response = client.post(
        "/api/jobs",
        headers=headers,
        json={
            "customer_id": customer_id,
            "service_type": "carpet",
        },
    )

    job_id = create_response.json["job"]["id"]

    response = client.get(
        f"/api/jobs/{job_id}",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json["job"]["id"] == job_id

    if role == "receptionist":
        assert "final_amount" not in response.json["job"]
    else:
        assert "final_amount" in response.json["job"]


def test_get_nonexistent_job_returns_404(
    client, app, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.get(
        "/api/jobs/00000000-0000-0000-0000-000000000000",
        headers=headers,
    )

    assert response.status_code == 404
