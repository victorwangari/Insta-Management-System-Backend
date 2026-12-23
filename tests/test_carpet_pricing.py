from datetime import date
from decimal import Decimal

import pytest

from app import create_app
from app.extensions import db
import app.models

from app.models.core import Customer, ServiceJob
from app.models.services import CarpetDetails, CarpetItem
from app.services.carpet_pricing import allocate_carpet_job_discount


@pytest.fixture
def carpet_setup():
    app = create_app("testing")

    with app.app_context():
        db.create_all()

        customer = Customer(
            client_record_id="pricing-customer-001",
            name="Pricing Test Customer",
            phone="0700000100",
        )
        db.session.add(customer)
        db.session.flush()

        job = ServiceJob(
            client_record_id="pricing-job-001",
            job_number="IC-PRICE-001",
            customer_id=customer.id,
            service_type="carpet",
            job_date=date(2026, 12, 23),
            amount_charged=Decimal("4075.00"),
            discount_amount=Decimal("815.00"),
            final_amount=Decimal("3260.00"),
            created_by="test-owner",
        )
        db.session.add(job)
        db.session.flush()

        details = CarpetDetails(
            client_record_id="pricing-details-001",
            job_id=job.id,
        )
        db.session.add(details)
        db.session.flush()

        items = [
            CarpetItem(
                client_record_id=f"pricing-item-{index}",
                carpet_details_id=details.id,
                item_reference=f"CARPET-{index}",
                length_ft=Decimal("10.00"),
                width_ft=Decimal("10.00"),
                area_sqft=Decimal("100.00"),
                unit_price_per_sqft=Decimal("25.00"),
                line_amount=Decimal(amount),
            )
            for index, amount in enumerate(
                ("1200.00", "875.00", "2000.00"),
                start=1,
            )
        ]

        db.session.add_all(items)
        db.session.commit()

        yield {"job": job, "items": items}

        db.session.remove()
        db.drop_all()


def test_allocates_discount_proportionally(carpet_setup):
    setup = carpet_setup

    items = allocate_carpet_job_discount(job_id=setup["job"].id)

    assert [item.discount_allocated for item in items] == [
        Decimal("240.00"),
        Decimal("175.00"),
        Decimal("400.00"),
    ]

    assert [item.final_line_amount for item in items] == [
        Decimal("960.00"),
        Decimal("700.00"),
        Decimal("1600.00"),
    ]

    assert sum(
        (item.discount_allocated for item in items),
        Decimal("0.00"),
    ) == Decimal("815.00")

    assert sum(
        (item.final_line_amount for item in items),
        Decimal("0.00"),
    ) == Decimal("3260.00")


def test_zero_discount_preserves_original_line_amounts(carpet_setup):
    job = carpet_setup["job"]
    job.discount_amount = Decimal("0.00")
    job.final_amount = Decimal("4075.00")
    db.session.flush()

    items = allocate_carpet_job_discount(job_id=job.id)

    assert all(
        item.discount_allocated == Decimal("0.00")
        for item in items
    )

    assert sum(
        (item.final_line_amount for item in items),
        Decimal("0.00"),
    ) == Decimal("4075.00")


def test_rounding_remainder_is_allocated_deterministically(carpet_setup):
    job = carpet_setup["job"]
    items = carpet_setup["items"]

    for item in items:
        item.line_amount = Decimal("100.00")

    job.amount_charged = Decimal("300.00")
    job.discount_amount = Decimal("100.00")
    job.final_amount = Decimal("200.00")
    db.session.flush()

    first_result = allocate_carpet_job_discount(job_id=job.id)
    first_allocations = [
        item.discount_allocated for item in first_result
    ]

    db.session.flush()

    second_result = allocate_carpet_job_discount(job_id=job.id)
    second_allocations = [
        item.discount_allocated for item in second_result
    ]

    assert first_allocations == second_allocations
    assert first_allocations == [
        Decimal("33.34"),
        Decimal("33.33"),
        Decimal("33.33"),
    ]
    assert sum(first_allocations, Decimal("0.00")) == Decimal("100.00")
    assert sum(
        (item.final_line_amount for item in second_result),
        Decimal("0.00"),
    ) == Decimal("200.00")


def test_rejects_mismatched_job_subtotal(carpet_setup):
    job = carpet_setup["job"]
    job.amount_charged = Decimal("5000.00")
    job.final_amount = Decimal("4185.00")
    db.session.flush()

    with pytest.raises(ValueError, match="line amounts"):
        allocate_carpet_job_discount(job_id=job.id)
