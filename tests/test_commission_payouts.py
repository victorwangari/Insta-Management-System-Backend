from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import create_app
from app.extensions import db
import app.models

from app.models.core import Customer, Employee, JobCleaner, ServiceJob, utc_now
from app.models.finance import (
    Commission,
    CommissionAdjustment,
    CommissionPayout,
    CommissionPayoutAllocation,
)
from app.services.commission_payouts import (
    get_employee_commission_balance,
    record_commission_payout,
)
from app.services.payments import record_payment, reverse_payment
from app.services.commissions import create_commission


@pytest.fixture
def payout_setup():
    app = create_app("testing")

    with app.app_context():
        db.create_all()

        customer = Customer(
            client_record_id="payout-customer-001",
            name="Payout Test Customer",
            phone="0700000010",
        )
        employee = Employee(
            full_name="Payout Test Cleaner",
            phone="0700000011",
        )
        other_employee = Employee(
            full_name="Other Test Cleaner",
            phone="0700000012",
        )

        db.session.add_all([customer, employee, other_employee])
        db.session.flush()

        job = ServiceJob(
            client_record_id="payout-job-001",
            job_number="IC-PAY-001",
            customer_id=customer.id,
            service_type="car_wash",
            job_date=date(2026, 12, 23),
            amount_charged=Decimal("1000.00"),
            discount_amount=Decimal("0.00"),
            final_amount=Decimal("1000.00"),
            created_by="test-owner",
        )
        db.session.add(job)
        db.session.commit()

        yield {
            "customer": customer,
            "employee": employee,
            "other_employee": other_employee,
            "job": job,
        }

        db.session.remove()
        db.drop_all()


def add_commission(setup, amount, suffix, earned_at=None):
    commission = Commission(
        client_record_id=f"payout-commission-{suffix}",
        job_id=setup["job"].id,
        employee_id=setup["employee"].id,
        commission_type="manual",
        calculation_basis=Decimal(str(amount)),
        amount=Decimal(str(amount)),
        earned_at=earned_at or utc_now(),
        recorded_by="test-owner",
    )
    db.session.add(commission)
    db.session.flush()
    return commission


def make_payout(setup, amount, payout_number="PAY-001"):
    return record_commission_payout(
        employee_id=setup["employee"].id,
        payout_number=payout_number,
        amount=amount,
        method="mpesa",
        recorded_by="test-owner",
        reference="TEST-MPESA-001",
    )


def test_employee_balance_without_commissions(payout_setup):
    balance = get_employee_commission_balance(
        employee_id=payout_setup["employee"].id
    )

    assert balance["earned"] == Decimal("0.00")
    assert balance["adjustments"] == Decimal("0.00")
    assert balance["paid"] == Decimal("0.00")
    assert balance["balance"] == Decimal("0.00")
    assert balance["available"] == Decimal("0.00")
    assert balance["deficit"] == Decimal("0.00")


def test_fifo_payout_allocation(payout_setup):
    first = add_commission(
        payout_setup, "100.00", "fifo-001",
        utc_now() - timedelta(days=2),
    )
    second = add_commission(
        payout_setup, "200.00", "fifo-002",
        utc_now() - timedelta(days=1),
    )
    db.session.commit()

    payout = make_payout(payout_setup, "150.00")
    db.session.commit()

    allocations = (
        CommissionPayoutAllocation.query
        .filter_by(payout_id=payout.id)
        .all()
    )
    allocated = {
        item.commission_id: item.amount
        for item in allocations
    }

    assert allocated[first.id] == Decimal("100.00")
    assert allocated[second.id] == Decimal("50.00")

    balance = get_employee_commission_balance(
        employee_id=payout_setup["employee"].id
    )
    assert balance["earned"] == Decimal("300.00")
    assert balance["paid"] == Decimal("150.00")
    assert balance["balance"] == Decimal("150.00")


def test_partial_payouts_reduce_balance_incrementally(payout_setup):
    commission = add_commission(
        payout_setup, "200.00", "partial-001"
    )
    db.session.commit()

    first_payout = make_payout(
        payout_setup, "60.00", "PAY-PARTIAL-001"
    )
    db.session.commit()

    second_payout = make_payout(
        payout_setup, "40.00", "PAY-PARTIAL-002"
    )
    db.session.commit()

    allocations = CommissionPayoutAllocation.query.filter_by(
        commission_id=commission.id
    ).all()

    assert sum(
        (item.amount for item in allocations),
        Decimal("0.00"),
    ) == Decimal("100.00")

    balance = get_employee_commission_balance(
        employee_id=payout_setup["employee"].id
    )
    assert balance["paid"] == Decimal("100.00")
    assert balance["available"] == Decimal("100.00")


def test_payout_cannot_exceed_available_balance(payout_setup):
    add_commission(payout_setup, "100.00", "overpay-001")
    db.session.commit()

    with pytest.raises(ValueError, match="exceeds available"):
        make_payout(payout_setup, "100.01")

    assert CommissionPayout.query.count() == 0
    assert CommissionPayoutAllocation.query.count() == 0


def test_duplicate_payout_number_is_rejected(payout_setup):
    add_commission(payout_setup, "300.00", "duplicate-001")
    db.session.commit()

    make_payout(payout_setup, "50.00", "PAY-DUPLICATE-001")
    db.session.commit()

    with pytest.raises(ValueError, match="already been recorded"):
        make_payout(payout_setup, "50.00", "PAY-DUPLICATE-001")

    assert CommissionPayout.query.count() == 1


def test_payout_rejects_employee_without_commissions(payout_setup):
    with pytest.raises(ValueError, match="no available commission"):
        record_commission_payout(
            employee_id=payout_setup["other_employee"].id,
            payout_number="PAY-NONE-001",
            amount="10.00",
            method="cash",
            recorded_by="test-owner",
        )

    assert CommissionPayout.query.count() == 0


def test_reversal_deficit_reduces_future_payout(payout_setup):
    employee_id = payout_setup["employee"].id

    original_commission = add_commission(
        payout_setup, "100.00", "deficit-old"
    )
    db.session.commit()

    # The original commission is paid in full.
    original_payout = make_payout(
        payout_setup, "100.00", "PAY-DEFICIT-OLD"
    )
    db.session.commit()

    # Record a real payment reversal.
    payment = record_payment(
        job_id=payout_setup["job"].id,
        amount="100.00",
        method="mpesa",
        received_by="test-owner",
        reference="DEFICIT-ORIGINAL-PAYMENT",
    )
    db.session.commit()

    reversal = reverse_payment(
        original_payment_id=payment.id,
        amount="30.00",
        reversed_by="test-owner",
        reason="Test commission deficit",
    )
    db.session.commit()

    # The commission has already been paid, so this adjustment
    # creates a carried-forward employee deficit.
    adjustment = CommissionAdjustment(
        client_record_id="payout-deficit-adjustment-001",
        commission_id=original_commission.id,
        employee_id=employee_id,
        reversal_payment_id=reversal.id,
        amount=Decimal("30.00"),
        reason="Commission adjustment after reversal",
        recorded_by="test-owner",
    )
    db.session.add(adjustment)

    future_commission = add_commission(
        payout_setup, "100.00", "deficit-new"
    )
    db.session.commit()

    balance = get_employee_commission_balance(
        employee_id=employee_id
    )

    assert balance["earned"] == Decimal("200.00")
    assert balance["adjustments"] == Decimal("30.00")
    assert balance["paid"] == Decimal("100.00")
    assert balance["balance"] == Decimal("70.00")
    assert balance["available"] == Decimal("70.00")
    assert balance["deficit"] == Decimal("0.00")

    # Only the net amount after recovering the deficit is payable.
    future_payout = make_payout(
        payout_setup, "70.00", "PAY-DEFICIT-NEW"
    )
    db.session.commit()

    allocation = CommissionPayoutAllocation.query.filter_by(
        payout_id=future_payout.id,
        commission_id=future_commission.id,
    ).one()

    assert allocation.amount == Decimal("70.00")

    # Historical payout and commission remain unchanged.
    saved_original_payout = db.session.get(
        CommissionPayout, original_payout.id
    )
    saved_original_commission = db.session.get(
        Commission, original_commission.id
    )

    assert saved_original_payout.amount == Decimal("100.00")
    assert saved_original_commission.amount == Decimal("100.00")

    final_balance = get_employee_commission_balance(
        employee_id=employee_id
    )
    assert final_balance["balance"] == Decimal("0.00")
    assert final_balance["available"] == Decimal("0.00")


def test_invalid_payout_amounts_are_rejected(payout_setup):
    add_commission(payout_setup, "100.00", "invalid-amount-001")
    db.session.commit()

    for invalid_amount in ("0.00", "-10.00", "10.001", "not-a-number"):
        with pytest.raises(ValueError):
            make_payout(
                payout_setup,
                invalid_amount,
                f"PAY-INVALID-{invalid_amount}",
            )

    assert CommissionPayout.query.count() == 0


def test_payout_method_must_be_supported(payout_setup):
    add_commission(payout_setup, "100.00", "invalid-method-001")
    db.session.commit()

    with pytest.raises(ValueError, match="Unsupported payout method"):
        record_commission_payout(
            employee_id=payout_setup["employee"].id,
            payout_number="PAY-INVALID-METHOD",
            amount="50.00",
            method="crypto",
            recorded_by="test-owner",
        )

    assert CommissionPayout.query.count() == 0

def test_real_reversal_creates_deficit_and_recovers_from_future_commission(
    payout_setup,
):
    employee_id = payout_setup["employee"].id
    job_id = payout_setup["job"].id

    # Assign exactly one cleaner to the car-wash job.
    db.session.add(
        JobCleaner(
            job_id=job_id,
            employee_id=employee_id,
        )
    )
    db.session.commit()

    # Record the original successful payment.
    original_payment = record_payment(
        job_id=job_id,
        amount="100.00",
        method="mpesa",
        received_by="test-owner",
        reference="REAL-REVERSAL-ORIGINAL",
    )
    db.session.commit()

    # Create the actual 30% car-wash commission.
    original_commission = create_commission(
        job_id=job_id,
        employee_id=employee_id,
        commission_type="percentage",
        calculation_basis="100.00",
        rate_percent="30",
        source_payment_id=original_payment.id,
        recorded_by="test-owner",
    )
    db.session.commit()

    assert original_commission.amount == Decimal("30.00")

    # Pay the original commission in full.
    original_payout = make_payout(
        payout_setup,
        "30.00",
        "PAY-REAL-REVERSAL-ORIGINAL",
    )
    db.session.commit()

    # Reverse 30% of the original customer payment.
    reversal = reverse_payment(
        original_payment_id=original_payment.id,
        amount="30.00",
        reversed_by="test-owner",
        reason="Real commission reversal integration test",
    )
    db.session.commit()

    # The service must create the KSh 9 adjustment automatically.
    adjustment = CommissionAdjustment.query.filter_by(
        commission_id=original_commission.id,
        reversal_payment_id=reversal.id,
    ).one()

    assert adjustment.amount == Decimal("9.00")

    balance = get_employee_commission_balance(
        employee_id=employee_id
    )

    assert balance["earned"] == Decimal("30.00")
    assert balance["adjustments"] == Decimal("9.00")
    assert balance["paid"] == Decimal("30.00")
    assert balance["balance"] == Decimal("-9.00")
    assert balance["available"] == Decimal("0.00")
    assert balance["deficit"] == Decimal("9.00")

    # A later successful payment earns another KSh 30 commission.
    future_payment = record_payment(
        job_id=job_id,
        amount="100.00",
        method="mpesa",
        received_by="test-owner",
        reference="REAL-REVERSAL-FUTURE",
    )
    db.session.commit()

    future_commission = create_commission(
        job_id=job_id,
        employee_id=employee_id,
        commission_type="percentage",
        calculation_basis="100.00",
        rate_percent="30",
        source_payment_id=future_payment.id,
        recorded_by="test-owner",
    )
    db.session.commit()

    assert future_commission.amount == Decimal("30.00")

    # The KSh 9 deficit reduces the new KSh 30 commission to KSh 21.
    recovered_balance = get_employee_commission_balance(
        employee_id=employee_id
    )

    assert recovered_balance["earned"] == Decimal("60.00")
    assert recovered_balance["adjustments"] == Decimal("9.00")
    assert recovered_balance["paid"] == Decimal("30.00")
    assert recovered_balance["balance"] == Decimal("21.00")
    assert recovered_balance["available"] == Decimal("21.00")
    assert recovered_balance["deficit"] == Decimal("0.00")

    # Only the remaining KSh 21 can be paid.
    future_payout = make_payout(
        payout_setup,
        "21.00",
        "PAY-REAL-REVERSAL-FUTURE",
    )
    db.session.commit()

    allocation = CommissionPayoutAllocation.query.filter_by(
        payout_id=future_payout.id,
        commission_id=future_commission.id,
    ).one()

    assert allocation.amount == Decimal("21.00")

    # Original commission and payout remain unchanged.
    saved_commission = db.session.get(
        Commission,
        original_commission.id,
    )
    saved_payout = db.session.get(
        CommissionPayout,
        original_payout.id,
    )

    assert saved_commission.amount == Decimal("30.00")
    assert saved_payout.amount == Decimal("30.00")

    final_balance = get_employee_commission_balance(
        employee_id=employee_id
    )

    assert final_balance["balance"] == Decimal("0.00")
    assert final_balance["available"] == Decimal("0.00")
    assert final_balance["deficit"] == Decimal("0.00")
