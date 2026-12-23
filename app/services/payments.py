from decimal import Decimal, InvalidOperation

from app.extensions import db
from app.models.core import generate_uuid, utc_now
from app.models.finance import Payment

VALID_PAYMENT_METHODS = {
    "cash",
    "mpesa",
    "bank_transfer",
    "other",
}


def _validated_amount(amount):
    """Return a positive monetary amount with no more than two decimals."""
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Enter a valid payment amount.")

    if not value.is_finite() or value <= 0:
        raise ValueError("Payment amount must be greater than zero.")

    if value.quantize(Decimal("0.01")) != value:
        raise ValueError("Payment amount cannot have more than two decimal places.")

    return value


def record_payment(
    *,
    job_id,
    amount,
    method,
    received_by,
    received_at=None,
    reference=None,
    notes=None,
    client_record_id=None,
):
    """
    Record an original payment.

    This function flushes but does not commit. The API route controls
    the transaction boundary.
    """
    value = _validated_amount(amount)

    if not job_id:
        raise ValueError("A job must be specified.")

    if method not in VALID_PAYMENT_METHODS:
        raise ValueError("Invalid payment method.")

    if not received_by or not str(received_by).strip():
        raise ValueError("The user recording the payment must be specified.")

    payment = Payment(
        client_record_id=client_record_id or generate_uuid(),
        job_id=job_id,
        amount=value,
        method=method,
        reference=reference,
        transaction_type="payment",
        reversal_of_payment_id=None,
        received_at=received_at or utc_now(),
        received_by=str(received_by),
        notes=notes,
    )

    db.session.add(payment)
    db.session.flush()

    return payment



def reverse_payment(
    *,
    original_payment_id,
    amount,
    reversed_by,
    reason,
    received_at=None,
    reference=None,
    client_record_id=None,
):
    """
    Record a full or partial payment reversal and adjust eligible
    car-wash commissions in the same database transaction.

    This function flushes but does not commit.
    """

    value = _validated_amount(amount)

    if not original_payment_id:
        raise ValueError("The original payment must be specified.")

    if not reversed_by or not str(reversed_by).strip():
        raise ValueError("The user recording the reversal must be specified.")

    if not reason or not str(reason).strip():
        raise ValueError("A reason for the reversal is required.")

    # Lock the relevant employee before the payment.
    # Payouts use the same Employee -> Commission ordering.
    from app.services.commissions import (
        lock_commission_employees_for_payment,
    )

    lock_commission_employees_for_payment(original_payment_id)

    original = (
        db.session.query(Payment)
        .filter(Payment.id == original_payment_id)
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )

    if original is None:
        raise ValueError("The original payment could not be found.")

    if original.transaction_type != "payment":
        raise ValueError("A reversal cannot itself be reversed.")

    if original.reversal_of_payment_id is not None:
        raise ValueError("Only an original payment can be reversed.")

    reversed_total = (
        db.session.query(
            db.func.coalesce(db.func.sum(Payment.amount), 0)
        )
        .filter(
            Payment.reversal_of_payment_id == original.id,
            Payment.transaction_type == "reversal",
        )
        .scalar()
    )

    remaining = (
        Decimal(str(original.amount))
        - Decimal(str(reversed_total))
    )

    if value > remaining:
        raise ValueError(
            f"Reversal exceeds the remaining reversible amount "
            f"of KSh {remaining:.2f}."
        )

    reversal = Payment(
        client_record_id=client_record_id or generate_uuid(),
        job_id=original.job_id,
        amount=value,
        method=original.method,
        reference=reference,
        transaction_type="reversal",
        reversal_of_payment_id=original.id,
        received_at=received_at or utc_now(),
        received_by=str(reversed_by),
        notes=str(reason).strip(),
    )

    db.session.add(reversal)
    db.session.flush()

    # Adjust eligible car-wash commissions automatically.
    # Local import prevents circular imports.
    from app.services.commissions import (
        apply_commission_adjustments_for_reversal,
    )

    apply_commission_adjustments_for_reversal(
        reversal_payment_id=reversal.id,
        recorded_by=reversed_by,
    )

    return reversal
