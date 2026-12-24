from decimal import Decimal

import pytest

from app import create_app
from app.auth import decorators
from app.extensions import db
from app.models import (
    AuditLog,
    CarpetDetails,
    CarpetItem,
    Customer,
    Employee,
    ServiceJob,
    UserProfile,
)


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


def authenticate(app, monkeypatch, role="receptionist"):
    with app.app_context():
        profile = UserProfile(
            supabase_user_id="intake-user-123",
            full_name="Intake Test User",
            email="intake@example.com",
            role=role,
            is_active=True,
        )
        db.session.add(profile)
        db.session.commit()

    monkeypatch.setattr(
        decorators,
        "verify_supabase_token",
        lambda token: {"sub": "intake-user-123"},
    )

    return {"Authorization": "Bearer valid-token"}


def create_employee(name, phone):
    employee = Employee(
        full_name=name,
        phone=phone,
        is_active=True,
    )
    db.session.add(employee)
    db.session.commit()
    return employee.id


def carpet(length, width, **extra):
    return {
        "length_ft": length,
        "width_ft": width,
        **extra,
    }


def test_carpet_intake_creates_customer_job_and_multiple_items(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Jane Doe",
                "phone": "0712345678",
                "location": "Gikambura",
            },
            "carpets": [
                carpet("10", "12", colour="Blue"),
                carpet("8", "10", colour="Brown"),
            ],
        },
    )

    assert response.status_code == 201

    result = response.json["job"]
    assert result["customer"]["name"] == "Jane Doe"
    assert result["service_type"] == "carpet"
    assert len(result["carpets"]) == 2

    with app.app_context():
        assert db.session.query(Customer).count() == 1
        assert db.session.query(ServiceJob).count() == 1
        assert db.session.query(CarpetDetails).count() == 1
        assert db.session.query(CarpetItem).count() == 2

        job = db.session.query(ServiceJob).one()
        items = (
            db.session.query(CarpetItem)
            .order_by(CarpetItem.item_reference)
            .all()
        )

        assert job.amount_charged == Decimal("5000.00")
        assert job.discount_amount == Decimal("0.00")
        assert job.final_amount == Decimal("5000.00")

        assert [item.area_sqft for item in items] == [
            Decimal("120.00"),
            Decimal("80.00"),
        ]
        assert [item.line_amount for item in items] == [
            Decimal("3000.00"),
            Decimal("2000.00"),
        ]


def test_carpet_intake_reuses_existing_customer(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        customer = Customer(
            client_record_id="existing-intake-customer",
            name="Existing Customer",
            phone="0700000001",
            location="Kikuyu",
        )
        db.session.add(customer)
        db.session.commit()
        customer_id = customer.id

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer_id": customer_id,
            "carpets": [carpet("10", "10")],
        },
    )

    assert response.status_code == 201

    with app.app_context():
        assert db.session.query(Customer).count() == 1
        job = db.session.query(ServiceJob).one()
        assert job.customer_id == customer_id


def test_website_booking_gets_automatic_twenty_percent_discount(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Website Customer",
                "phone": "0700000002",
            },
            "website_booking_id": "WEB-BOOKING-001",
            "carpets": [
                carpet("10", "10"),
                carpet("5", "10"),
            ],
        },
    )

    assert response.status_code == 201

    with app.app_context():
        job = db.session.query(ServiceJob).one()
        items = db.session.query(CarpetItem).all()

        assert job.amount_charged == Decimal("3750.00")
        assert job.discount_amount == Decimal("750.00")
        assert job.final_amount == Decimal("3000.00")

        assert sum(
            (item.discount_allocated for item in items),
            Decimal("0.00"),
        ) == Decimal("750.00")

        assert sum(
            (item.final_line_amount for item in items),
            Decimal("0.00"),
        ) == Decimal("3000.00")

        details = db.session.query(CarpetDetails).one()
        assert details.website_booking_id == "WEB-BOOKING-001"


def test_carpet_intake_accepts_different_cleaners_per_carpet(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    with app.app_context():
        cleaner_one = create_employee("Cleaner One", "0711000001")
        cleaner_two = create_employee("Cleaner Two", "0711000002")

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Cleaner Assignment Customer",
                "phone": "0700000003",
            },
            "carpets": [
                carpet("10", "10", assigned_employee_id=cleaner_one),
                carpet("8", "10", assigned_employee_id=cleaner_two),
            ],
        },
    )

    assert response.status_code == 201

    with app.app_context():
        items = (
            db.session.query(CarpetItem)
            .order_by(CarpetItem.item_reference)
            .all()
        )

        assert [item.assigned_employee_id for item in items] == [
            cleaner_one,
            cleaner_two,
        ]


def test_receptionist_does_not_receive_financial_fields(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Receptionist Customer",
                "phone": "0700000004",
            },
            "carpets": [carpet("10", "10")],
        },
    )

    assert response.status_code == 201

    job = response.json["job"]
    assert "amount_charged" not in job
    assert "discount_amount" not in job
    assert "final_amount" not in job

    assert "line_amount" not in job["carpets"][0]
    assert "discount_allocated" not in job["carpets"][0]
    assert "final_line_amount" not in job["carpets"][0]


def test_owner_can_see_financial_fields(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch, role="owner")

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Owner Customer",
                "phone": "0700000005",
            },
            "carpets": [carpet("10", "10")],
        },
    )

    assert response.status_code == 201

    job = response.json["job"]
    assert job["amount_charged"] == "2500.00"
    assert job["discount_amount"] == "0.00"
    assert job["final_amount"] == "2500.00"
    assert job["carpets"][0]["line_amount"] == "2500.00"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"customer": {"name": "Jane"}, "carpets": [carpet("10", "10")]},
        {"customer": {"name": "Jane", "phone": "0712345678"}, "carpets": []},
        {"customer": {"name": "Jane", "phone": "0712345678"}, "carpets": "invalid"},
        {"customer": {"name": "Jane", "phone": "0712345678"}, "carpets": [carpet("0", "10")]},
        {"customer": {"name": "Jane", "phone": "0712345678"}, "carpets": [carpet("-2", "10")]},
        {"customer": {"name": "Jane", "phone": "0712345678"}, "carpets": [carpet("abc", "10")]},
        {"customer": {"name": "Jane", "phone": "0712345678"}, "carpets": [carpet("10", "NaN")]},
    ],
)
def test_carpet_intake_rejects_invalid_payloads(
    app, client, monkeypatch, payload
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 400

    with app.app_context():
        assert db.session.query(ServiceJob).count() == 0


def test_carpet_intake_rejects_client_supplied_prices(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Forged Price Customer",
                "phone": "0700000006",
            },
            "carpets": [
                carpet("10", "10", line_amount=1, unit_price_per_sqft=0),
            ],
        },
    )

    assert response.status_code == 400


def test_carpet_intake_rejects_unknown_cleaner(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Unknown Cleaner Customer",
                "phone": "0700000007",
            },
            "carpets": [
                carpet("10", "10", assigned_employee_id="missing-cleaner"),
            ],
        },
    )

    assert response.status_code == 400


def test_carpet_intake_records_audit_log(
    app, client, monkeypatch
):
    headers = authenticate(app, monkeypatch)

    response = client.post(
        "/api/jobs/carpet-intake",
        headers=headers,
        json={
            "customer": {
                "name": "Audit Customer",
                "phone": "0700000008",
            },
            "carpets": [carpet("10", "10")],
        },
    )

    assert response.status_code == 201

    with app.app_context():
        job = db.session.query(ServiceJob).one()
        audit = db.session.query(AuditLog).filter_by(
            entity_id=job.id,
            action="job.created",
        ).one()

        assert audit.entity_type == "service_job"
        assert job.created_by == "intake-user-123"
