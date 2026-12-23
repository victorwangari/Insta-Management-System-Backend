from app.extensions import db
from app.models.core import generate_uuid, utc_now


class Payment(db.Model):
    __tablename__ = "payments"

    __table_args__ = (
        db.CheckConstraint(
            "amount > 0",
            name="ck_payments_positive_amount",
        ),
        db.CheckConstraint(
            "method IN ('cash', 'mpesa', 'bank_transfer', 'other')",
            name="ck_payments_method",
        ),
        db.CheckConstraint(
            "transaction_type IN ('payment', 'reversal')",
            name="ck_payments_transaction_type",
        ),
        db.CheckConstraint(
            "(transaction_type = 'payment' "
            "AND reversal_of_payment_id IS NULL) "
            "OR "
            "(transaction_type = 'reversal' "
            "AND reversal_of_payment_id IS NOT NULL)",
            name="ck_payments_reversal_reference",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount = db.Column(db.Numeric(12, 2), nullable=False)
    method = db.Column(db.String(30), nullable=False)
    reference = db.Column(db.String(150))

    transaction_type = db.Column(
        db.String(20),
        nullable=False,
        default="payment",
    )

    reversal_of_payment_id = db.Column(
        db.String(36),
        db.ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    received_at = db.Column(db.DateTime(timezone=True), nullable=False)
    received_by = db.Column(db.String(36), nullable=False)
    notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)

    original_payment = db.relationship(
        "Payment",
        remote_side=[id],
        foreign_keys=[reversal_of_payment_id],
    )


class Commission(db.Model):
    __tablename__ = "commissions"

    __table_args__ = (
        db.CheckConstraint(
            "amount > 0",
            name="ck_commissions_positive_amount",
        ),
        db.CheckConstraint(
            "commission_type IN ('percentage', 'manual')",
            name="ck_commissions_type",
        ),
        db.UniqueConstraint(
            "source_payment_id",
            "employee_id",
            name="uq_commission_payment_employee",
        ),
        db.UniqueConstraint(
            "carpet_item_id",
            name="uq_commission_carpet_item",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    employee_id = db.Column(
        db.String(36),
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    source_payment_id = db.Column(
        db.String(36),
        db.ForeignKey("payments.id", ondelete="RESTRICT"),
        index=True,
    )

    # Set only for individual carpet-cleaning commissions.
    carpet_item_id = db.Column(
        db.String(36),
        db.ForeignKey("carpet_items.id", ondelete="RESTRICT"),
        unique=True,
        index=True,
    )

    commission_type = db.Column(
        db.String(20),
        nullable=False,
    )

    calculation_basis = db.Column(db.Numeric(12, 2))
    rate_percent = db.Column(db.Numeric(7, 4))
    amount = db.Column(db.Numeric(12, 2), nullable=False)

    earned_at = db.Column(db.DateTime(timezone=True), nullable=False)
    recorded_by = db.Column(db.String(36), nullable=False)
    notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class CommissionPayout(db.Model):
    __tablename__ = "commission_payouts"

    __table_args__ = (
        db.CheckConstraint(
            "amount > 0",
            name="ck_commission_payouts_positive_amount",
        ),
        db.CheckConstraint(
            "method IN ('cash', 'mpesa', 'bank_transfer', 'other')",
            name="ck_commission_payouts_method",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    payout_number = db.Column(db.String(40), unique=True, nullable=False)

    employee_id = db.Column(
        db.String(36),
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount = db.Column(db.Numeric(12, 2), nullable=False)
    method = db.Column(db.String(30), nullable=False)
    reference = db.Column(db.String(150))

    paid_at = db.Column(db.DateTime(timezone=True), nullable=False)
    recorded_by = db.Column(db.String(36), nullable=False)
    notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class CommissionPayoutAllocation(db.Model):
    __tablename__ = "commission_payout_allocations"

    __table_args__ = (
        db.CheckConstraint(
            "amount > 0",
            name="ck_commission_allocation_positive_amount",
        ),
        db.UniqueConstraint(
            "payout_id",
            "commission_id",
            name="uq_payout_commission_allocation",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)

    payout_id = db.Column(
        db.String(36),
        db.ForeignKey("commission_payouts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    commission_id = db.Column(
        db.String(36),
        db.ForeignKey("commissions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount = db.Column(db.Numeric(12, 2), nullable=False)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class ExpenseSubmission(db.Model):
    __tablename__ = "expense_submissions"

    __table_args__ = (
        db.CheckConstraint(
            "service_type IS NULL OR service_type IN "
            "('carpet', 'car_wash', 'sofa', 'laundry', "
            "'post_construction', 'compound')",
            name="ck_expense_submissions_service_type",
        ),
        db.CheckConstraint(
            "amount > 0",
            name="ck_expense_submissions_positive_amount",
        ),
        db.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_expense_submissions_status",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    category = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)

    service_type = db.Column(db.String(40))
    expense_date = db.Column(db.Date, nullable=False)

    receipt_storage_path = db.Column(db.String(500))

    submitted_by = db.Column(db.String(36), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")

    reviewed_by = db.Column(db.String(36))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    rejection_reason = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class Expense(db.Model):
    __tablename__ = "expenses"

    __table_args__ = (
        db.CheckConstraint(
            "service_type IS NULL OR service_type IN "
            "('carpet', 'car_wash', 'sofa', 'laundry', "
            "'post_construction', 'compound')",
            name="ck_expenses_service_type",
        ),
        db.CheckConstraint(
            "amount > 0",
            name="ck_expenses_positive_amount",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)

    submission_id = db.Column(
        db.String(36),
        db.ForeignKey("expense_submissions.id", ondelete="RESTRICT"),
        unique=True,
    )

    category = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)

    service_type = db.Column(db.String(40))
    expense_date = db.Column(db.Date, nullable=False)

    receipt_storage_path = db.Column(db.String(500))

    recorded_by = db.Column(db.String(36), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)

class CommissionAdjustment(db.Model):
    """Append-only adjustment to an earned commission."""

    __tablename__ = "commission_adjustments"

    __table_args__ = (
        db.CheckConstraint(
            "amount > 0",
            name="ck_commission_adjustments_positive_amount",
        ),
        db.UniqueConstraint(
            "commission_id",
            "reversal_payment_id",
            name="uq_commission_adjustment_reversal",
        ),
    )

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=generate_uuid,
    )

    client_record_id = db.Column(
        db.String(36),
        unique=True,
        nullable=False,
    )

    commission_id = db.Column(
        db.String(36),
        db.ForeignKey("commissions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    employee_id = db.Column(
        db.String(36),
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    reversal_payment_id = db.Column(
        db.String(36),
        db.ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount = db.Column(db.Numeric(12, 2), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    recorded_by = db.Column(db.String(36), nullable=False)

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )