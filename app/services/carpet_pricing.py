from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.extensions import db
from app.models.core import ServiceJob
from app.models.services import CarpetDetails, CarpetItem


CENT = Decimal("0.01")


def _money(value, field_name):
    try:
        result = Decimal(str(value)).quantize(
            CENT,
            rounding=ROUND_HALF_UP,
        )
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Invalid monetary value for {field_name}.")

    if not result.is_finite():
        raise ValueError(f"Invalid monetary value for {field_name}.")

    return result


def _to_cents(value):
    return int(_money(value, "carpet price") * 100)


def allocate_carpet_job_discount(*, job_id):
    """
    Allocate a carpet job's discount proportionally across its items.

    Uses integer cents and the largest-remainder method. Ties are
    resolved by carpet item ID for deterministic results.

    Updates discount_allocated and final_line_amount on each item.
    Flushes but does not commit.
    """

    if not job_id:
        raise ValueError("A carpet job must be specified.")

    job = (
        db.session.query(ServiceJob)
        .filter(ServiceJob.id == job_id)
        .with_for_update()
        .one_or_none()
    )

    if job is None:
        raise ValueError("The specified job could not be found.")

    if job.service_type != "carpet":
        raise ValueError("Discount allocation is only available for carpet jobs.")

    details = (
        db.session.query(CarpetDetails)
        .filter(CarpetDetails.job_id == job.id)
        .one_or_none()
    )

    if details is None:
        raise ValueError("The carpet job has no carpet details record.")

    items = (
        db.session.query(CarpetItem)
        .filter(CarpetItem.carpet_details_id == details.id)
        .order_by(CarpetItem.item_reference.asc(), CarpetItem.id.asc())
        .with_for_update()
        .all()
    )

    if not items:
        raise ValueError("Add at least one carpet before allocating a discount.")

    line_cents = []

    for item in items:
        amount = _money(item.line_amount, "carpet line amount")

        if amount < 0:
            raise ValueError("Carpet line amounts cannot be negative.")

        line_cents.append(_to_cents(amount))

    subtotal_cents = sum(line_cents)
    job_subtotal_cents = _to_cents(job.amount_charged)
    discount_cents = _to_cents(job.discount_amount)
    final_cents = _to_cents(job.final_amount)

    if subtotal_cents != job_subtotal_cents:
        raise ValueError(
            "The sum of carpet line amounts must equal the job amount charged."
        )

    if discount_cents < 0 or discount_cents > subtotal_cents:
        raise ValueError("The job discount must be between zero and the subtotal.")

    if final_cents != subtotal_cents - discount_cents:
        raise ValueError(
            "The job final amount does not match subtotal minus discount."
        )

    if subtotal_cents == 0 and discount_cents != 0:
        raise ValueError("A discount cannot be allocated across a zero subtotal.")

    allocations = [0] * len(items)

    if subtotal_cents > 0 and discount_cents > 0:
        remainders = []
        allocated_cents = 0

        for index, amount_cents in enumerate(line_cents):
            numerator = amount_cents * discount_cents
            base, remainder = divmod(numerator, subtotal_cents)

            allocations[index] = base
            allocated_cents += base
            remainders.append(
                (
                    remainder,
                    items[index].item_reference,
                    items[index].id,
                    index,
                )
            )

        remaining_cents = discount_cents - allocated_cents

        # Largest fractional remainders receive the remaining cents.
        # Item reference, then ID, provide stable tie-breaks.
        remainders.sort(
            key=lambda entry: (-entry[0], entry[1], entry[2])
        )

        for _, _, _, index in remainders[:remaining_cents]:
            allocations[index] += 1

    for item, original_cents, discount_for_item in zip(
        items,
        line_cents,
        allocations,
    ):
        final_for_item = original_cents - discount_for_item

        item.discount_allocated = Decimal(discount_for_item) / 100
        item.final_line_amount = Decimal(final_for_item) / 100

    if sum(allocations) != discount_cents:
        raise AssertionError("Carpet discount allocation does not balance.")

    if sum(
        line - discount
        for line, discount in zip(line_cents, allocations)
    ) != final_cents:
        raise AssertionError("Final carpet line amounts do not balance.")

    db.session.flush()

    return items
