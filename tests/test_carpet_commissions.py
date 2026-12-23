from datetime import date
from decimal import Decimal

import pytest

from app import create_app
from app.extensions import db
import app.models

from app.models.core import Customer, Employee, ServiceJob
from app.models.finance import Commission
from app.models.services import CarpetDetails, CarpetItem
from app.services.carpet_pricing import allocate_carpet_job_discount
from app.services.carpet_commissions import create_carpet_commissions_for_job


@pytest.fixture
def commission_setup():
    app = create_app("testing")

    with app.app_context():
        db.create_all()

        customer = Customer(
            client_record_id="commission-customer-001",
            name="Commission Test Customer",
            phone="0700000200",
        )
        db.session.add(customer)
        db.session.flush()

        employees = [
            Employee(
                employee_code=f"CC-00{index}",
                full_name=f"Cleaner {index}",
                phone=f"071000000{index}",
            )
            for index in range(1, 4)
        ]
        db.session.add_all(employees)
        db.session.flush()

        job = ServiceJob(
            client_record_id="commission-job-001",
            job_number="IC-COMMISSION-001",
            customer_id=customer.id,
            service_type="carpet",
            job_date=date(2026, 12, 23),
            amount_charged=Decimal("4075.00"),
            discount_amount=Decimal("815.00"),
            final_amount=Decimal("3260.00"),
            created_by="test-owner",
            invoice_status="approved",
            approved_by="test-owner",
        )
        db.session.add(job)
        db.session.flush()

        details = CarpetDetails(
            client_record_id="commission-details-001",
            job_id=job.id,
        )
        db.session.add(details)
        db.session.flush()

        items = [
            CarpetItem(
                client_record_id=f"commission-item-{index}",
                carpet_details_id=details.id,
                item_reference=f"CARPET-{index}",
                length_ft=Decimal("10.00"),
                width_ft=Decimal("10.00"),
                area_sqft=Decimal("100.00"),
                unit_price_per_sqft=Decimal("25.00"),
                line_amount=Decimal(amount),
                assigned_employee_id=employees[index - 1].id,
            )
            for index, amount in enumerate(
                ("1200.00", "875.00", "2000.00"),
                start=1,
            )
        ]

        db.session.add_all(items)
        db.session.commit()

        allocate_carpet_job_discount(job_id=job.id)
        db.session.commit()

        yield {
            "job": job,
            "items": items,
            "employees": employees,
        }

        db.session.remove()
        db.drop_all()


def test_creates_correct_commission_for_each_carpet(commission_setup):
    setup = commission_setup

    commissions = create_carpet_commissions_for_job(
        job_id=setup["job"].id,
        recorded_by="test-owner",
    )

    assert len(commissions) == 3

    assert [row.amount for row in commissions] == [
        Decimal("96.00"),
        Decimal("70.00"),
        Decimal("160.00"),
    ]

    assert [row.calculation_basis for row in commissions] == [
        Decimal("960.00"),
        Decimal("700.00"),
        Decimal("1600.00"),
    ]

    assert [row.employee_id for row in commissions] == [
        employee.id for employee in setup["employees"]
    ]

    assert [row.carpet_item_id for row in commissions] == [
        item.id for item in setup["items"]
    ]

    assert all(row.commission_type == "percentage" for row in commissions)
    assert all(row.rate_percent == Decimal("10.0000") for row in commissions)

    assert sum(
        (row.amount for row in commissions),
        Decimal("0.00"),
    ) == Decimal("326.00")

    assert db.session.query(Commission).count() == 3


def test_commission_rounding_matches_ten_percent_of_job_total(
    commission_setup,
):
    setup = commission_setup
    job = setup["job"]

    # Clear the previous allocation before lowering line amounts.
    for item in setup["items"]:
        item.discount_allocated = Decimal("0.00")
        item.final_line_amount = None

    db.session.flush()

    for item in setup["items"]:
        item.line_amount = Decimal("100.00")

    job.amount_charged = Decimal("300.00")
    job.discount_amount = Decimal("100.00")
    job.final_amount = Decimal("200.00")
    db.session.flush()

    allocate_carpet_job_discount(job_id=job.id)
    db.session.commit()

    commissions = create_carpet_commissions_for_job(
        job_id=job.id,
        recorded_by="test-owner",
    )

    amounts = [row.amount for row in commissions]

    assert amounts == [
        Decimal("6.66"),
        Decimal("6.67"),
        Decimal("6.67"),
    ]

    assert sum(amounts, Decimal("0.00")) == Decimal("20.00")
    assert sum(
        (item.final_line_amount for item in setup["items"]),
        Decimal("0.00"),
    ) == Decimal("200.00")


def test_rejects_carpet_without_assigned_cleaner(commission_setup):
    setup = commission_setup
    setup["items"][1].assigned_employee_id = None
    db.session.flush()

    with pytest.raises(ValueError, match="Assign a cleaner"):
        create_carpet_commissions_for_job(
            job_id=setup["job"].id,
            recorded_by="test-owner",
        )

    assert db.session.query(Commission).count() == 0


def test_rejects_commission_before_owner_approval(commission_setup):
    job = commission_setup["job"]
    job.invoice_status = "pending_approval"
    db.session.flush()

    with pytest.raises(ValueError, match="owner approval"):
        create_carpet_commissions_for_job(
            job_id=job.id,
            recorded_by="test-owner",
        )

    assert db.session.query(Commission).count() == 0


def test_repeated_batch_call_does_not_duplicate_commissions(
    commission_setup,
):
    job = commission_setup["job"]

    first = create_carpet_commissions_for_job(
        job_id=job.id,
        recorded_by="test-owner",
    )

    second = create_carpet_commissions_for_job(
        job_id=job.id,
        recorded_by="test-owner",
    )

    assert len(first) == 3
    assert len(second) == 3

    assert [row.id for row in first] == [row.id for row in second]
    assert db.session.query(Commission).count() == 3


def test_rejects_partially_existing_commission_batch(commission_setup):
    setup = commission_setup
    item = setup["items"][0]

    existing = Commission(
        client_record_id="existing-carpet-commission-001",
        job_id=setup["job"].id,
        employee_id=item.assigned_employee_id,
        carpet_item_id=item.id,
        commission_type="percentage",
        calculation_basis=Decimal("960.00"),
        rate_percent=Decimal("10.0000"),
        amount=Decimal("96.00"),
        earned_at=setup["job"].created_at,
        recorded_by="test-owner",
    )
    db.session.add(existing)
    db.session.commit()

    with pytest.raises(ValueError, match="partial carpet commission batch"):
        create_carpet_commissions_for_job(
            job_id=setup["job"].id,
            recorded_by="test-owner",
        )

    assert db.session.query(Commission).count() == 1
