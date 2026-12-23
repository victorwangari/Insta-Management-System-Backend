from datetime import date
from decimal import Decimal

import pytest

from app import create_app
from app.extensions import db
import app.models

from app.models.core import Customer, Employee, ServiceJob, JobCleaner, utc_now
from app.models.finance import Commission, CommissionAdjustment
from app.services.payments import record_payment, reverse_payment
from app.services.commissions import (
    reconcile_commission_adjustments_for_payment,
)


@pytest.fixture
def integration_setup():
    app = create_app("testing")

    with app.app_context():
        db.create_all()

        customer = Customer(
            client_record_id="integration-customer-001",
            name="Integration Test Customer",
            phone="0700000011",
        )

        employee = Employee(
            full_name="Integration Test Cleaner",
            phone="0700000012",
        )

        db.session.add_all([customer, employee])
        db.session.flush()

        job = ServiceJob(
            client_record_id="integration-job-001",
            job_number="IC-INT-001",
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
            reference="INTEGRATION-MPESA-001",
        )

        commission = Commission(
            client_record_id="integration-commission-001",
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
            "job": job,
            "payment": payment,
            "commission": commission,
        }

        db.session.rollback()
        db.session.remove()
        db.drop_all()


def test_partial_reversal_automatically_adjusts_commission(
    integration_setup,
):
    setup = integration_setup

    reversal = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="300.00",
        reversed_by="test-owner",
        reason="Partial customer refund",
    )

    adjustments = CommissionAdjustment.query.filter_by(
        reversal_payment_id=reversal.id
    ).all()

    assert len(adjustments) == 1
    assert adjustments[0].amount == Decimal("90.00")

    # Original commission remains unchanged.
    assert setup["commission"].amount == Decimal("300.00")


def test_multiple_partial_reversals_accumulate_correctly(
    integration_setup,
):
    setup = integration_setup

    first = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="200.00",
        reversed_by="test-owner",
        reason="First partial refund",
    )

    second = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="300.00",
        reversed_by="test-owner",
        reason="Second partial refund",
    )

    first_adjustment = CommissionAdjustment.query.filter_by(
        reversal_payment_id=first.id
    ).one()

    second_adjustment = CommissionAdjustment.query.filter_by(
        reversal_payment_id=second.id
    ).one()

    assert first_adjustment.amount == Decimal("60.00")
    assert second_adjustment.amount == Decimal("90.00")

    total_adjustments = (
        db.session.query(db.func.sum(CommissionAdjustment.amount))
        .filter(
            CommissionAdjustment.commission_id
            == setup["commission"].id
        )
        .scalar()
    )

    assert total_adjustments == Decimal("150.00")


def test_full_reversal_adjusts_entire_commission(
    integration_setup,
):
    setup = integration_setup

    reversal = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="1000.00",
        reversed_by="test-owner",
        reason="Full customer refund",
    )

    adjustment = CommissionAdjustment.query.filter_by(
        reversal_payment_id=reversal.id
    ).one()

    assert adjustment.amount == Decimal("300.00")

    # Historical commission is not overwritten.
    assert setup["commission"].amount == Decimal("300.00")


def test_reconcile_reversals_created_before_commission(
    integration_setup,
):
    setup = integration_setup

    # Simulate a commission that has not yet been generated.
    old_commission = setup["commission"]
    employee_id = old_commission.employee_id

    db.session.delete(old_commission)
    db.session.flush()

    first = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="200.00",
        reversed_by="test-owner",
        reason="First refund before commission creation",
    )

    second = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="300.00",
        reversed_by="test-owner",
        reason="Second refund before commission creation",
    )

    # Generate the commission after both reversals.
    late_commission = Commission(
        client_record_id="integration-late-commission-001",
        job_id=setup["job"].id,
        employee_id=employee_id,
        source_payment_id=setup["payment"].id,
        commission_type="percentage",
        calculation_basis=Decimal("1000.00"),
        rate_percent=Decimal("30.0000"),
        amount=Decimal("300.00"),
        earned_at=utc_now(),
        recorded_by="test-owner",
    )

    db.session.add(late_commission)
    db.session.flush()

    adjustments = reconcile_commission_adjustments_for_payment(
        original_payment_id=setup["payment"].id,
        recorded_by="test-owner",
    )

    assert len(adjustments) == 2

    saved_adjustments = {
        item.reversal_payment_id: item.amount
        for item in CommissionAdjustment.query.filter_by(
            commission_id=late_commission.id
        ).all()
    }

    assert saved_adjustments[first.id] == Decimal("60.00")
    assert saved_adjustments[second.id] == Decimal("90.00")

    assert sum(saved_adjustments.values()) == Decimal("150.00")

    # Reconciliation must be idempotent.
    repeated = reconcile_commission_adjustments_for_payment(
        original_payment_id=setup["payment"].id,
        recorded_by="test-owner",
    )

    assert repeated == []


def test_create_commission_automatically_reconciles_old_reversals(
    integration_setup,
):
    from app.services.commissions import create_commission

    setup = integration_setup

    # Create a reversal before this employee's commission exists.
    reversal = reverse_payment(
        original_payment_id=setup["payment"].id,
        amount="100.00",
        reversed_by="test-owner",
        reason="Refund before commission creation",
    )

    employee = Employee(
        full_name="Late Commission Cleaner",
        phone="0700000099",
    )
    db.session.add(employee)
    db.session.flush()

    db.session.add(
        JobCleaner(
            job_id=setup["job"].id,
            employee_id=employee.id,
        )
    )
    db.session.flush()

    commission = create_commission(
        job_id=setup["job"].id,
        employee_id=employee.id,
        commission_type="percentage",
        calculation_basis="1000.00",
        rate_percent="30.0000",
        source_payment_id=setup["payment"].id,
        recorded_by="test-owner",
    )

    assert commission.amount == Decimal("300.00")

    adjustment = CommissionAdjustment.query.filter_by(
        commission_id=commission.id,
        reversal_payment_id=reversal.id,
    ).one()

    assert adjustment.amount == Decimal("30.00")

    # Creating the commission again is not part of reconciliation;
    # repeating reconciliation itself must remain idempotent.
    repeated = reconcile_commission_adjustments_for_payment(
        original_payment_id=setup["payment"].id,
        recorded_by="test-owner",
    )

    assert repeated == []
