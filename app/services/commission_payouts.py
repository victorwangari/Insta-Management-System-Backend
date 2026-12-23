from decimal import Decimal, InvalidOperation

from app.extensions import db
from app.models.core import Employee, utc_now
from app.models.finance import (
    Commission,
    CommissionAdjustment,
    CommissionPayout,
    CommissionPayoutAllocation,
)


CENT = Decimal("0.01")
ALLOWED_METHODS = {"cash", "mpesa", "bank_transfer", "other"}


def _decimal_amount(value, field_name="amount"):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Invalid {field_name}.")

    if not amount.is_finite():
        raise ValueError(f"Invalid {field_name}.")

    if amount != amount.quantize(CENT):
        raise ValueError(f"{field_name} cannot have more than two decimal places.")

    amount = amount.quantize(CENT)

    if amount <= 0:
        raise ValueError(f"{field_name} must be greater than zero.")

    return amount


def _employee_ledger(employee_id):
    commissions = (
        Commission.query
        .filter_by(employee_id=employee_id)
        .order_by(
            Commission.earned_at.asc(),
            Commission.created_at.asc(),
            Commission.id.asc(),
        )
        .all()
    )

    commission_ids = [item.id for item in commissions]

    if not commission_ids:
        return commissions, {}, {}, Decimal("0.00")

    adjustment_rows = (
        db.session.query(
            CommissionAdjustment.commission_id,
            db.func.coalesce(db.func.sum(CommissionAdjustment.amount), 0),
        )
        .filter(CommissionAdjustment.commission_id.in_(commission_ids))
        .group_by(CommissionAdjustment.commission_id)
        .all()
    )

    payout_rows = (
        db.session.query(
            CommissionPayoutAllocation.commission_id,
            db.func.coalesce(
                db.func.sum(CommissionPayoutAllocation.amount), 0
            ),
        )
        .filter(
            CommissionPayoutAllocation.commission_id.in_(commission_ids)
        )
        .group_by(CommissionPayoutAllocation.commission_id)
        .all()
    )

    adjustments = {
        commission_id: Decimal(str(amount))
        for commission_id, amount in adjustment_rows
    }

    payouts = {
        commission_id: Decimal(str(amount))
        for commission_id, amount in payout_rows
    }

    net_balance = sum(
        (
            Decimal(str(commission.amount))
            - adjustments.get(commission.id, Decimal("0.00"))
            - payouts.get(commission.id, Decimal("0.00"))
            for commission in commissions
        ),
        Decimal("0.00"),
    )

    return commissions, adjustments, payouts, net_balance


def get_employee_commission_balance(*, employee_id):
    """
    Return an employee's commission ledger totals.

    A negative balance represents a deficit carried forward
    against future commission earnings.
    """

    employee = db.session.get(Employee, employee_id)

    if employee is None:
        raise ValueError("Employee could not be found.")

    commissions, adjustments, payouts, net_balance = (
        _employee_ledger(employee_id)
    )

    earned = sum(
        (Decimal(str(item.amount)) for item in commissions),
        Decimal("0.00"),
    )

    adjusted = sum(adjustments.values(), Decimal("0.00"))
    paid = sum(payouts.values(), Decimal("0.00"))

    return {
        "employee_id": employee_id,
        "earned": earned.quantize(CENT),
        "adjustments": adjusted.quantize(CENT),
        "paid": paid.quantize(CENT),
        "balance": net_balance.quantize(CENT),
        "available": max(net_balance, Decimal("0.00")).quantize(CENT),
        "deficit": max(-net_balance, Decimal("0.00")).quantize(CENT),
    }


def record_commission_payout(
    *,
    employee_id,
    payout_number,
    amount,
    method,
    recorded_by,
    paid_at=None,
    reference=None,
    notes=None,
):
    """
    Record a commission payout and allocate it FIFO to commissions.

    Employee and commission rows are locked to protect against
    concurrent payout operations.

    Historical commissions, adjustments and payouts are never edited.
    This function flushes but does not commit.
    """

    if not employee_id:
        raise ValueError("An employee must be specified.")

    if not payout_number or not str(payout_number).strip():
        raise ValueError("A payout number must be specified.")

    payout_number = str(payout_number).strip()

    existing_payout = CommissionPayout.query.filter_by(
        payout_number=payout_number
    ).first()

    if existing_payout is not None:
        raise ValueError("This payout number has already been recorded.")

    if not recorded_by or not str(recorded_by).strip():
        raise ValueError("The user recording the payout must be specified.")

    method = str(method).strip().lower()

    if method not in ALLOWED_METHODS:
        raise ValueError("Unsupported payout method.")

    amount = _decimal_amount(amount)

    # All payout operations for an employee must acquire this lock first.
    employee = (
        db.session.query(Employee)
        .filter(Employee.id == employee_id)
        .with_for_update()
        .one_or_none()
    )

    if employee is None:
        raise ValueError("Employee could not be found.")

    # Lock the commission rows before calculating allocations.
    commissions = (
        db.session.query(Commission)
        .filter(Commission.employee_id == employee_id)
        .order_by(
            Commission.earned_at.asc(),
            Commission.created_at.asc(),
            Commission.id.asc(),
        )
        .with_for_update()
        .all()
    )

    # Calculate the balance using the locked commission set.
    commission_ids = [item.id for item in commissions]

    adjustments = {}
    payouts = {}

    if commission_ids:
        adjustment_rows = (
            db.session.query(
                CommissionAdjustment.commission_id,
                db.func.coalesce(
                    db.func.sum(CommissionAdjustment.amount), 0
                ),
            )
            .filter(
                CommissionAdjustment.commission_id.in_(commission_ids)
            )
            .group_by(CommissionAdjustment.commission_id)
            .all()
        )

        payout_rows = (
            db.session.query(
                CommissionPayoutAllocation.commission_id,
                db.func.coalesce(
                    db.func.sum(CommissionPayoutAllocation.amount), 0
                ),
            )
            .filter(
                CommissionPayoutAllocation.commission_id.in_(commission_ids)
            )
            .group_by(CommissionPayoutAllocation.commission_id)
            .all()
        )

        adjustments = {
            commission_id: Decimal(str(value))
            for commission_id, value in adjustment_rows
        }

        payouts = {
            commission_id: Decimal(str(value))
            for commission_id, value in payout_rows
        }

    net_balance = sum(
        (
            Decimal(str(item.amount))
            - adjustments.get(item.id, Decimal("0.00"))
            - payouts.get(item.id, Decimal("0.00"))
            for item in commissions
        ),
        Decimal("0.00"),
    ).quantize(CENT)

    if net_balance <= 0:
        raise ValueError(
            "This employee has no available commission balance."
        )

    if amount > net_balance:
        raise ValueError(
            f"Payout exceeds available commission balance of "
            f"KSh {net_balance}."
        )

    # Allocate only against positive commission balances.
    # Negative balances on older commissions reduce the employee-wide
    # available balance, thereby carrying deficits forward.
    remaining = amount
    allocations = []

    for commission in commissions:
        commission_balance = (
            Decimal(str(commission.amount))
            - adjustments.get(commission.id, Decimal("0.00"))
            - payouts.get(commission.id, Decimal("0.00"))
        ).quantize(CENT)

        if commission_balance <= 0:
            continue

        allocation_amount = min(commission_balance, remaining)

        if allocation_amount > 0:
            allocations.append((commission, allocation_amount))
            remaining -= allocation_amount

        if remaining == 0:
            break

    if remaining != 0:
        raise ValueError(
            "Could not allocate the full payout against available commissions."
        )

    payout = CommissionPayout(
        payout_number=payout_number,
        employee_id=employee_id,
        amount=amount,
        method=method,
        reference=reference,
        paid_at=paid_at or utc_now(),
        recorded_by=str(recorded_by),
        notes=notes,
    )

    db.session.add(payout)
    db.session.flush()

    for commission, allocation_amount in allocations:
        db.session.add(
            CommissionPayoutAllocation(
                payout_id=payout.id,
                commission_id=commission.id,
                amount=allocation_amount,
            )
        )

    db.session.flush()

    return payout
