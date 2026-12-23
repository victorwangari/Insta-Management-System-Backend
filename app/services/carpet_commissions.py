from decimal import Decimal, ROUND_HALF_UP

from app.extensions import db
from app.models.core import ServiceJob, Employee, generate_uuid, utc_now
from app.models.finance import Commission
from app.models.services import CarpetDetails, CarpetItem


CENT = Decimal("0.01")


def _money(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def create_carpet_commissions_for_job(
    *,
    job_id,
    recorded_by,
    earned_at=None,
    notes=None,
):
    """
    Create one 10% commission per carpet, assigned to its cleaner.

    Aggregate commission is rounded once, then distributed using
    largest remainders so all carpet commissions add up exactly.

    Repeated calls return existing records if the complete batch
    already exists and matches the current allocation.

    Flushes but never commits.
    """

    if not job_id:
        raise ValueError("A carpet job must be specified.")

    if not recorded_by or not str(recorded_by).strip():
        raise ValueError("The recording user must be specified.")

    job = (
        db.session.query(ServiceJob)
        .filter_by(id=job_id)
        .with_for_update()
        .one_or_none()
    )

    if job is None:
        raise ValueError("The specified job could not be found.")

    if job.service_type != "carpet":
        raise ValueError("This service only supports carpet jobs.")

    if job.invoice_status != "approved":
        raise ValueError(
            "Carpet commissions can only be generated after owner approval."
        )

    details = (
        db.session.query(CarpetDetails)
        .filter_by(job_id=job.id)
        .one_or_none()
    )

    if details is None:
        raise ValueError("The carpet job has no details record.")

    items = (
        db.session.query(CarpetItem)
        .filter_by(carpet_details_id=details.id)
        .order_by(CarpetItem.item_reference.asc(), CarpetItem.id.asc())
        .with_for_update()
        .all()
    )

    if not items:
        raise ValueError("Add at least one carpet before creating commissions.")

    subtotal_cents = 0
    discount_cents = 0
    final_cents = 0
    bases = []

    for item in items:
        if not item.assigned_employee_id:
            raise ValueError(
                f"Assign a cleaner to carpet {item.item_reference} first."
            )

        if item.final_line_amount is None:
            raise ValueError(
                "Allocate the job discount before creating commissions."
            )

        employee = db.session.get(Employee, item.assigned_employee_id)
        if employee is None:
            raise ValueError(
                f"Cleaner assigned to {item.item_reference} was not found."
            )

        line = int(_money(item.line_amount) * 100)
        discount = int(_money(item.discount_allocated) * 100)
        final = int(_money(item.final_line_amount) * 100)

        if line < 0 or discount < 0 or discount > line:
            raise ValueError(
                f"Invalid pricing allocation for {item.item_reference}."
            )

        if final != line - discount:
            raise ValueError(
                f"Final amount is inconsistent for {item.item_reference}."
            )

        if final <= 0:
            raise ValueError(
                f"{item.item_reference} must have a positive final amount."
            )

        subtotal_cents += line
        discount_cents += discount
        final_cents += final
        bases.append(final)

    if subtotal_cents != int(_money(job.amount_charged) * 100):
        raise ValueError("Carpet line amounts do not match the job subtotal.")

    if discount_cents != int(_money(job.discount_amount) * 100):
        raise ValueError("Carpet discount allocations do not match the job discount.")

    if final_cents != int(_money(job.final_amount) * 100):
        raise ValueError("Final carpet amounts do not match the job final amount.")

    # Calculate the aggregate target before distributing individual cents.
    target_cents = int(_money(Decimal(final_cents) / 100 * Decimal("0.10")) * 100)

    allocations = []
    remainders = []
    allocated_cents = 0

    for index, basis_cents in enumerate(bases):
        base, remainder = divmod(basis_cents * 10, 100)
        allocations.append(base)
        allocated_cents += base

        remainders.append(
            (
                remainder,
                items[index].item_reference,
                items[index].id,
                index,
            )
        )

    remaining_cents = target_cents - allocated_cents

    remainders.sort(key=lambda row: (-row[0], row[1], row[2]))

    for _, _, _, index in remainders[:remaining_cents]:
        allocations[index] += 1

    if sum(allocations) != target_cents:
        raise AssertionError("Carpet commission allocation does not balance.")

    # Check whether a previous batch already exists.
    existing_rows = (
        db.session.query(Commission)
        .filter(Commission.carpet_item_id.in_([item.id for item in items]))
        .all()
    )

    existing = {row.carpet_item_id: row for row in existing_rows}

    if existing:
        if len(existing) != len(items):
            raise ValueError(
                "A partial carpet commission batch already exists. "
                "Review existing records before proceeding."
            )

        result = []

        for item, basis, amount_cents in zip(items, bases, allocations):
            row = existing[item.id]

            if (
                row.job_id != job.id
                or row.employee_id != item.assigned_employee_id
                or row.commission_type != "percentage"
                or row.source_payment_id is not None
                or _money(row.calculation_basis) != Decimal(basis) / 100
                or Decimal(str(row.rate_percent)) != Decimal("10.0000")
                or _money(row.amount) != Decimal(amount_cents) / 100
            ):
                raise ValueError(
                    "Existing carpet commissions do not match the current "
                    "job allocation. Review them before proceeding."
                )

            result.append(row)

        return result

    commissions = []
    timestamp = earned_at or utc_now()

    for item, basis, amount_cents in zip(items, bases, allocations):
        if amount_cents <= 0:
            raise ValueError(
                f"Commission for {item.item_reference} must be positive."
            )

        commission = Commission(
            client_record_id=generate_uuid(),
            job_id=job.id,
            employee_id=item.assigned_employee_id,
            carpet_item_id=item.id,
            commission_type="percentage",
            calculation_basis=Decimal(basis) / 100,
            rate_percent=Decimal("10.0000"),
            amount=Decimal(amount_cents) / 100,
            earned_at=timestamp,
            recorded_by=str(recorded_by),
            notes=notes,
        )

        db.session.add(commission)
        commissions.append(commission)

    db.session.flush()

    return commissions
