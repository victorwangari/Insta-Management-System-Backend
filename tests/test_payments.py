from datetime import date
from decimal import Decimal

import pytest

from app import create_app
from app.extensions import db
import app.models

from app.models.core import Customer, ServiceJob
from app.models.finance import Payment
from app.services.payments import record_payment, reverse_payment


@pytest.fixture
def app_context():
    app = create_app("testing")

    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def job(app_context):
    customer = Customer(
        client_record_id="customer-test-001",
        name="Test Customer",
        phone="0700000000",
    )
    db.session.add(customer)
    db.session.flush()

    service_job = ServiceJob(
        client_record_id="job-test-001",
        job_number="IC-TEST-001",
        customer_id=customer.id,
        service_type="carpet",
        job_date=date(2026, 12, 23),
        amount_charged=Decimal("1000.00"),
        discount_amount=Decimal("0.00"),
        final_amount=Decimal("1000.00"),
        created_by="test-owner",
    )
    db.session.add(service_job)
    db.session.commit()

    return service_job


def create_original_payment(job, amount="1000.00"):
    return record_payment(
        job_id=job.id,
        amount=amount,
        method="mpesa",
        received_by="test-owner",
        reference="MPESA-TEST-001",
    )


def create_reversal(payment, amount, reason="Test reversal"):
    return reverse_payment(
        original_payment_id=payment.id,
        amount=amount,
        reversed_by="test-owner",
        reason=reason,
    )


def test_record_original_payment(job):
    payment = create_original_payment(job)
    db.session.commit()

    saved = db.session.get(Payment, payment.id)

    assert saved is not None
    assert saved.transaction_type == "payment"
    assert saved.reversal_of_payment_id is None
    assert saved.amount == Decimal("1000.00")
    assert saved.job_id == job.id


def test_record_full_reversal(job):
    payment = create_original_payment(job)
    db.session.flush()

    reversal = create_reversal(payment, "1000.00")
    db.session.commit()

    assert reversal.transaction_type == "reversal"
    assert reversal.reversal_of_payment_id == payment.id
    assert reversal.job_id == payment.job_id
    assert reversal.amount == Decimal("1000.00")


def test_multiple_partial_reversals_can_equal_original(job):
    payment = create_original_payment(job)
    db.session.flush()

    first = create_reversal(payment, "300.00", "First partial reversal")
    second = create_reversal(payment, "700.00", "Final partial reversal")
    db.session.commit()

    assert first.amount == Decimal("300.00")
    assert second.amount == Decimal("700.00")

    total_reversed = sum(
        (
            row.amount
            for row in Payment.query.filter_by(
                reversal_of_payment_id=payment.id
            ).all()
        ),
        Decimal("0.00"),
    )

    assert total_reversed == Decimal("1000.00")


def test_reject_reversal_exceeding_remaining_amount(job):
    payment = create_original_payment(job)
    db.session.flush()

    create_reversal(payment, "300.00")
    db.session.flush()

    with pytest.raises(ValueError, match="remaining reversible amount"):
        create_reversal(payment, "700.01")

    db.session.rollback()


def test_reject_reversal_of_a_reversal(job):
    payment = create_original_payment(job)
    db.session.flush()

    reversal = create_reversal(payment, "200.00")
    db.session.flush()

    with pytest.raises(ValueError, match="cannot itself be reversed"):
        create_reversal(reversal, "50.00")

    db.session.rollback()


def test_reject_reversal_without_reason(job):
    payment = create_original_payment(job)
    db.session.flush()

    with pytest.raises(ValueError, match="reason"):
        reverse_payment(
            original_payment_id=payment.id,
            amount="100.00",
            reversed_by="test-owner",
            reason="",
        )

    db.session.rollback()


@pytest.mark.parametrize(
    "amount",
    ["0", "-10", "invalid", "10.999", "NaN", "Infinity"],
)
def test_reject_invalid_payment_amounts(job, amount):
    with pytest.raises(ValueError):
        create_original_payment(job, amount)


def test_reject_invalid_payment_method(job):
    with pytest.raises(ValueError, match="payment method"):
        record_payment(
            job_id=job.id,
            amount="100.00",
            method="cheque",
            received_by="test-owner",
        )


def test_reject_reversal_for_missing_original_payment(job):
    with pytest.raises(ValueError, match="could not be found"):
        reverse_payment(
            original_payment_id="missing-payment-id",
            amount="100.00",
            reversed_by="test-owner",
            reason="Correction",
        )
