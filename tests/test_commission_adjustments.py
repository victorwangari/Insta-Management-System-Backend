from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
import app.models

from app.models.core import Customer, Employee, ServiceJob, utc_now
from app.models.finance import (
    Commission,
    CommissionAdjustment,
)
from app.services.payments import record_payment, reverse_payment


@pytest.fixture
def commission_setup():
    app = create_app("testing")

    with app.app_context():
        db.create_all()

        customer = Customer(
            client_record_id="adjustment-customer-001",
            name="Adjustment Test Customer",
            phone="0700000001",
        )
        employee = Employee(
            full_name="Test Cleaner",
            phone="0700000002",
        )

        db.session.add_all([customer, employee])
        db.session.flush()

        job = ServiceJob(
            client_record_id="adjustment-job-001",
            job_number="IC-ADJ-001",
            customer_id=customer.id,
            service_type="car_wash",
            job_date=date(2026, 12, 23),
            amount_charged=Decimal("1000.00"),
            discount_amount=Decimal("0.00"),
            final_amount=Decimal("1000.00"),
            created_by="test-owner",
        )
        db.session.add(job)
        db.session.flush()

        payment = record_payment(
            job_id=job.id,
            amount="1000.00",
            method="mpesa",
            received_by="test-owner",
            reference="ADJ-MPESA-001",
        )
        db.session.commit()

        reversal = reverse_payment(
            original_payment_id=payment.id,
            amount="300.00",
            reversed_by="test-owner",
            reason="Partial customer refund",
        )
        db.session.commit()

        commission = Commission(
            client_record_id="adjustment-commission-001",
            job_id=job.id,
            employee_id=employee.id,
            source_payment_id=payment.id,
            commission_type="percentage",
            calculation_basis=Decimal("1000.00"),
            rate_percent=Decimal("30.0000"),
            amount=Decimal("300.00"),
            earned_at=utc_now(),
            recorded_by="test-owner",
        )
        db.session.add(commission)
        db.session.commit()

        yield {
            "commission": commission,
            "employee": employee,
            "reversal": reversal,
        }

        db.session.remove()
        db.drop_all()


def make_adjustment(setup, amount="90.00"):
    adjustment = CommissionAdjustment(
        client_record_id="adjustment-record-001",
        commission_id=setup["commission"].id,
        employee_id=setup["employee"].id,
        reversal_payment_id=setup["reversal"].id,
        amount=Decimal(amount),
        reason="Commission adjustment following payment reversal",
        recorded_by="test-owner",
    )

    db.session.add(adjustment)
    return adjustment


def test_record_valid_commission_adjustment(commission_setup):
    adjustment = make_adjustment(commission_setup)
    db.session.commit()

    saved = db.session.get(CommissionAdjustment, adjustment.id)

    assert saved is not None
    assert saved.amount == Decimal("90.00")
    assert saved.commission_id == commission_setup["commission"].id
    assert saved.employee_id == commission_setup["employee"].id
    assert saved.reversal_payment_id == commission_setup["reversal"].id


def test_reject_duplicate_adjustment_for_same_reversal(commission_setup):
    make_adjustment(commission_setup)
    db.session.commit()

    duplicate = CommissionAdjustment(
        client_record_id="adjustment-record-002",
        commission_id=commission_setup["commission"].id,
        employee_id=commission_setup["employee"].id,
        reversal_payment_id=commission_setup["reversal"].id,
        amount=Decimal("90.00"),
        reason="Duplicate adjustment",
        recorded_by="test-owner",
    )

    db.session.add(duplicate)

    with pytest.raises(IntegrityError):
        db.session.flush()

    db.session.rollback()


@pytest.mark.parametrize("amount", ["0.00", "-10.00"])
def test_reject_non_positive_adjustment_amount(commission_setup, amount):
    make_adjustment(commission_setup, amount)

    with pytest.raises(IntegrityError):
        db.session.flush()

    db.session.rollback()


def test_adjustment_does_not_modify_original_commission(commission_setup):
    original = commission_setup["commission"]
    original_amount = original.amount

    make_adjustment(commission_setup, "90.00")
    db.session.commit()

    saved_commission = db.session.get(Commission, original.id)

    assert saved_commission.amount == original_amount
    assert saved_commission.amount == Decimal("300.00")
