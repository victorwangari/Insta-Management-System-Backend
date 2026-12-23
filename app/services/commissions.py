from decimal import Decimal, ROUND_HALF_UP

from app.extensions import db
from app.models.finance import (
    Commission,
    CommissionAdjustment,
    Payment,
)
from app.models.core import Employee, ServiceJob, generate_uuid, JobCleaner


CENT = Decimal("0.01")


def _money(value):
    return Decimal(str(value)).quantize(
        CENT,
        rounding=ROUND_HALF_UP,
    )


def lock_commission_employees_for_payment(original_payment_id):
    """
    Lock all relevant car-wash employees before locking the payment.

    This establishes the shared lock order:
    Employee -> Payment -> Commission.

    It also supports historical records where a commission exists
    without a JobCleaner assignment.
    """

    job_id = (
        db.session.query(Payment.job_id)
        .filter(Payment.id == original_payment_id)
        .scalar()
    )

    if not job_id:
        return []

    service_type = (
        db.session.query(ServiceJob.service_type)
        .filter(ServiceJob.id == job_id)
        .scalar()
    )

    if service_type != "car_wash":
        return []

    employee_ids = {
        employee_id
        for (employee_id,) in (
            db.session.query(JobCleaner.employee_id)
            .filter(JobCleaner.job_id == job_id)
            .all()
        )
    }

    employee_ids.update(
        employee_id
        for (employee_id,) in (
            db.session.query(Commission.employee_id)
            .filter(
                Commission.source_payment_id == original_payment_id,
                Commission.commission_type == "percentage",
            )
            .all()
        )
    )

    if not employee_ids:
        return []

    employees = (
        db.session.query(Employee)
        .filter(Employee.id.in_(sorted(employee_ids)))
        .order_by(Employee.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )

    return employees


def apply_commission_adjustments_for_reversal(
    *,
    reversal_payment_id,
    recorded_by,
):
    """
    Apply proportional adjustments to percentage commissions
    associated with a reversed car-wash payment.

    Existing commission and payout records are never modified.

    This function flushes but does not commit. The calling
    transaction controls the commit or rollback.
    """

    if not reversal_payment_id:
        raise ValueError("A reversal payment must be specified.")

    if not recorded_by or not str(recorded_by).strip():
        raise ValueError("The user recording the adjustment must be specified.")

    reversal = db.session.get(Payment, reversal_payment_id)

    if reversal is None:
        raise ValueError("The reversal payment could not be found.")

    if reversal.transaction_type != "reversal":
        raise ValueError("The specified payment is not a reversal.")

    # Always lock employees before the original payment.
    lock_commission_employees_for_payment(
        reversal.reversal_of_payment_id
    )

    original = (
        db.session.query(Payment)
        .filter(Payment.id == reversal.reversal_of_payment_id)
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )

    if original is None:
        raise ValueError("The original payment could not be found.")

    if original.transaction_type != "payment":
        raise ValueError("The original transaction is not a payment.")

    # Calculate reversals cumulatively in their creation order.
    # This preserves the correct adjustment against each reversal.
    reversal_rows = (
        db.session.query(Payment)
        .filter(
            Payment.reversal_of_payment_id == original.id,
            Payment.transaction_type == "reversal",
        )
        .order_by(Payment.created_at.asc(), Payment.id.asc())
        .all()
    )

    cumulative_reversed = Decimal("0.00")
    reversal_found = False

    for reversal_row in reversal_rows:
        cumulative_reversed += Decimal(str(reversal_row.amount))

        if reversal_row.id == reversal.id:
            reversal_found = True
            break

    if not reversal_found:
        raise ValueError(
            "The specified reversal is not linked to the original payment."
        )

    original_amount = Decimal(str(original.amount))

    if original_amount <= 0:
        raise ValueError("The original payment amount is invalid.")

    reversal_total = Decimal(str(cumulative_reversed))

    if reversal_total > original_amount:
        raise ValueError("Total reversals exceed the original payment.")

    commissions = (
        db.session.query(Commission)
        .join(ServiceJob, Commission.job_id == ServiceJob.id)
        .filter(
            Commission.source_payment_id == original.id,
            Commission.commission_type == "percentage",
            ServiceJob.service_type == "car_wash",
        )
        .with_for_update()
        .all()
    )

    adjustments = []

    for commission in commissions:
        # Skip only this commission if this reversal was already applied.
        # Other commissions added later must still be reconciled.
        already_adjusted = (
            db.session.query(CommissionAdjustment.id)
            .filter_by(
                commission_id=commission.id,
                reversal_payment_id=reversal.id,
            )
            .first()
        )

        if already_adjusted:
            continue

        previous_adjustments = (
            db.session.query(
                db.func.coalesce(
                    db.func.sum(CommissionAdjustment.amount),
                    0,
                )
            )
            .filter(
                CommissionAdjustment.commission_id == commission.id,
            )
            .scalar()
        )

        previous_total = Decimal(str(previous_adjustments))

        target_total = _money(
            Decimal(str(commission.amount))
            * reversal_total
            / original_amount
        )

        # Ensure a complete reversal removes the entire commission.
        if reversal_total == original_amount:
            target_total = _money(commission.amount)

        additional_adjustment = _money(
            target_total - previous_total
        )

        if additional_adjustment <= 0:
            continue

        if previous_total + additional_adjustment > commission.amount:
            raise ValueError(
                "Commission adjustments cannot exceed the original commission."
            )

        adjustment = CommissionAdjustment(
            client_record_id=generate_uuid(),
            commission_id=commission.id,
            employee_id=commission.employee_id,
            reversal_payment_id=reversal.id,
            amount=additional_adjustment,
            reason=(
                f"Car-wash commission adjustment following "
                f"payment reversal {reversal.id}"
            ),
            recorded_by=str(recorded_by),
        )

        db.session.add(adjustment)
        adjustments.append(adjustment)

    db.session.flush()

    return adjustments


def reconcile_commission_adjustments_for_payment(
    *,
    original_payment_id,
    recorded_by,
):
    """
    Reconcile all existing reversals against commissions for an
    original payment.

    This handles commissions created after payment reversals.

    Adjustments are created in reversal creation order.
    This function flushes but does not commit.
    """

    if not original_payment_id:
        raise ValueError("The original payment must be specified.")

    if not recorded_by or not str(recorded_by).strip():
        raise ValueError("The user recording reconciliation must be specified.")

    # Match payout and reversal lock ordering.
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
        raise ValueError("Only an original payment can be reconciled.")

    reversals = (
        db.session.query(Payment)
        .filter(
            Payment.reversal_of_payment_id == original.id,
            Payment.transaction_type == "reversal",
        )
        .order_by(Payment.created_at.asc(), Payment.id.asc())
        .all()
    )

    adjustments = []

    for reversal in reversals:
        created = apply_commission_adjustments_for_reversal(
            reversal_payment_id=reversal.id,
            recorded_by=recorded_by,
        )
        adjustments.extend(created)

    db.session.flush()

    return adjustments



def create_commission(
    *,
    job_id,
    employee_id,
    commission_type,
    recorded_by,
    amount=None,
    calculation_basis=None,
    rate_percent=None,
    source_payment_id=None,
    carpet_item_id=None,
    earned_at=None,
    notes=None,
    client_record_id=None,
):
    """
    Create a validated commission.

    Car wash:
      - 30% of each successful payment.
      - The job must have exactly one assigned cleaner.

    Carpet:
      - 10% of one carpet item's discounted final line amount.
      - Each carpet must have exactly one assigned cleaner.
      - A carpet item can receive only one commission.

    Other services:
      - Manual commissions only.

    Flushes but never commits.
    """

    from decimal import InvalidOperation
    from app.models.core import Employee, utc_now
    from app.models.services import CarpetDetails, CarpetItem

    if not job_id:
        raise ValueError("A job must be specified.")

    if not employee_id:
        raise ValueError("An employee must be specified.")

    if not recorded_by or not str(recorded_by).strip():
        raise ValueError("The recording user must be specified.")

    if commission_type not in {"percentage", "manual"}:
        raise ValueError("Invalid commission type.")

    job = db.session.get(ServiceJob, job_id)
    if job is None:
        raise ValueError("The specified job could not be found.")

    # Serialize commission creation against payouts and reversals.
    employee = (
        db.session.query(Employee)
        .filter(Employee.id == employee_id)
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )
    if employee is None:
        raise ValueError("The specified employee could not be found.")

    if job.service_type == "carpet":
        raise ValueError(
            "Create carpet commissions through "
            "create_carpet_commissions_for_job()."
        )

    payment = None
    carpet_item = None
    basis = None
    rate = None

    if commission_type == "percentage":
        if job.service_type not in {"car_wash", "carpet"}:
            raise ValueError(
                "Percentage commissions are only supported for "
                "car wash and carpet cleaning."
            )

        if calculation_basis is None or rate_percent is None:
            raise ValueError(
                "Percentage commissions require a calculation basis and rate."
            )

        try:
            basis = Decimal(str(calculation_basis))
            rate = Decimal(str(rate_percent))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Invalid commission calculation values.")

        if not basis.is_finite() or basis <= 0:
            raise ValueError("The commission calculation basis must be positive.")

        if not rate.is_finite():
            raise ValueError("The commission rate must be finite.")

        if job.service_type == "car_wash":
            if carpet_item_id:
                raise ValueError(
                    "Car-wash commissions cannot reference a carpet item."
                )

            if rate != Decimal("30"):
                raise ValueError("The car-wash commission rate must be 30%.")

            if not source_payment_id:
                raise ValueError(
                    "Car-wash commissions must be linked to a successful payment."
                )

            # Employee is already locked above; lock the payment second.
            payment = (
                db.session.query(Payment)
                .filter(Payment.id == source_payment_id)
                .with_for_update()
                .populate_existing()
                .one_or_none()
            )

            if payment is None:
                raise ValueError("The source payment could not be found.")

            if payment.transaction_type != "payment":
                raise ValueError("A commission must reference an original payment.")

            if payment.job_id != job.id:
                raise ValueError("The source payment does not belong to this job.")

            if basis != _money(payment.amount):
                raise ValueError(
                    "Car-wash commission basis must equal the payment amount."
                )

            assignments = (
                db.session.query(JobCleaner)
                .filter(JobCleaner.job_id == job.id)
                .all()
            )

            if len(assignments) != 1:
                raise ValueError(
                    "A car-wash job must have exactly one assigned cleaner."
                )

            if assignments[0].employee_id != employee.id:
                raise ValueError(
                    "The commission must belong to the cleaner assigned "
                    "to this car-wash job."
                )

            duplicate = (
                db.session.query(Commission.id)
                .filter(
                    Commission.source_payment_id == payment.id,
                    Commission.employee_id == employee.id,
                )
                .first()
            )

            if duplicate:
                raise ValueError(
                    "A commission already exists for this cleaner and payment."
                )

        elif job.service_type == "carpet":
            if source_payment_id:
                raise ValueError(
                    "Carpet commissions cannot reference individual payments."
                )

            if not carpet_item_id:
                raise ValueError(
                    "A carpet commission must reference an individual carpet item."
                )

            if rate != Decimal("10"):
                raise ValueError("The carpet commission rate must be 10%.")

            carpet_item = db.session.get(CarpetItem, carpet_item_id)

            if carpet_item is None:
                raise ValueError("The specified carpet item could not be found.")

            carpet_details = db.session.get(
                CarpetDetails,
                carpet_item.carpet_details_id,
            )

            if carpet_details is None or carpet_details.job_id != job.id:
                raise ValueError(
                    "The carpet item does not belong to the specified job."
                )

            if not carpet_item.assigned_employee_id:
                raise ValueError(
                    "Assign a cleaner to this carpet before creating its commission."
                )

            if carpet_item.assigned_employee_id != employee.id:
                raise ValueError(
                    "The commission must belong to the cleaner assigned "
                    "to this individual carpet."
                )

            if carpet_item.final_line_amount is None:
                raise ValueError(
                    "The carpet's allocated discount and final line amount "
                    "must be calculated before creating its commission."
                )

            final_line_amount = _money(carpet_item.final_line_amount)

            if final_line_amount <= 0:
                raise ValueError(
                    "The carpet's final line amount must be positive."
                )

            if basis != final_line_amount:
                raise ValueError(
                    "Carpet commission basis must equal this carpet's "
                    "discounted final line amount."
                )

            duplicate = (
                db.session.query(Commission.id)
                .filter(Commission.carpet_item_id == carpet_item.id)
                .first()
            )

            if duplicate:
                raise ValueError(
                    "A commission already exists for this carpet item."
                )

        commission_amount = _money(
            basis * rate / Decimal("100")
        )

        if commission_amount <= 0:
            raise ValueError("The calculated commission must be positive.")

    else:
        if source_payment_id:
            raise ValueError("Manual commissions cannot reference a payment.")

        if carpet_item_id:
            raise ValueError("Manual commissions cannot reference a carpet item.")

        if job.service_type == "carpet":
            raise ValueError(
                "Carpet commissions must use the 10% per-carpet calculation."
            )

        if amount is None:
            raise ValueError("Manual commissions require an amount.")

        try:
            commission_amount = Decimal(str(amount))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Enter a valid commission amount.")

        if (
            not commission_amount.is_finite()
            or commission_amount <= 0
            or commission_amount.quantize(CENT) != commission_amount
        ):
            raise ValueError(
                "Manual commission amount must be positive "
                "with at most two decimals."
            )

    commission = Commission(
        client_record_id=client_record_id or generate_uuid(),
        job_id=job.id,
        employee_id=employee.id,
        source_payment_id=payment.id if payment else None,
        carpet_item_id=carpet_item.id if carpet_item else None,
        commission_type=commission_type,
        calculation_basis=basis,
        rate_percent=rate,
        amount=commission_amount,
        earned_at=earned_at or utc_now(),
        recorded_by=str(recorded_by),
        notes=notes,
    )

    db.session.add(commission)
    db.session.flush()

    if (
        commission_type == "percentage"
        and payment is not None
        and job.service_type == "car_wash"
    ):
        reconcile_commission_adjustments_for_payment(
            original_payment_id=payment.id,
            recorded_by=recorded_by,
        )

    return commission
