from app.extensions import db
from app.models.core import generate_uuid, utc_now


class CustomerCreditTransaction(db.Model):
    __tablename__ = "customer_credit_transactions"

    __table_args__ = (
        db.CheckConstraint(
            "amount > 0",
            name="ck_customer_credit_positive_amount",
        ),
        db.CheckConstraint(
            "transaction_type IN ('credit', 'application', 'reversal')",
            name="ck_customer_credit_transaction_type",
        ),
        db.CheckConstraint(
            "(transaction_type = 'credit' "
            "AND source_payment_id IS NOT NULL "
            "AND reversal_of_transaction_id IS NULL) "
            "OR "
            "(transaction_type = 'application' "
            "AND job_id IS NOT NULL "
            "AND source_payment_id IS NULL "
            "AND reversal_of_transaction_id IS NULL) "
            "OR "
            "(transaction_type = 'reversal' "
            "AND reversal_of_transaction_id IS NOT NULL "
            "AND source_payment_id IS NULL)",
            name="ck_customer_credit_transaction_reference",
        ),
        db.UniqueConstraint(
            "source_payment_id",
            name="uq_customer_credit_source_payment",
        ),
        db.UniqueConstraint(
            "reversal_of_transaction_id",
            name="uq_customer_credit_reversal",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)

    customer_id = db.Column(
        db.String(36),
        db.ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        index=True,
    )

    source_payment_id = db.Column(
        db.String(36),
        db.ForeignKey("payments.id", ondelete="RESTRICT"),
    )

    reversal_of_transaction_id = db.Column(
        db.String(36),
        db.ForeignKey(
            "customer_credit_transactions.id",
            ondelete="RESTRICT",
        ),
    )

    transaction_type = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)

    description = db.Column(db.Text)
    recorded_by = db.Column(db.String(36), nullable=False)
    transaction_date = db.Column(db.DateTime(timezone=True), nullable=False)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class BusinessSetting(db.Model):
    __tablename__ = "business_settings"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)

    setting_key = db.Column(
        db.String(100),
        nullable=False,
        unique=True,
        index=True,
    )

    setting_value = db.Column(db.JSON, nullable=False)
    description = db.Column(db.Text)

    updated_by = db.Column(db.String(36), nullable=False)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)

    actor_id = db.Column(db.String(36))
    action = db.Column(db.String(100), nullable=False, index=True)

    entity_type = db.Column(db.String(100), nullable=False, index=True)
    entity_id = db.Column(db.String(36), index=True)

    before_data = db.Column(db.JSON)
    after_data = db.Column(db.JSON)
    metadata_json = db.Column(db.JSON)

    request_id = db.Column(db.String(100), index=True)

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )


class UserProfile(db.Model):
    __tablename__ = "user_profiles"

    __table_args__ = (
        db.Index(
            "uq_user_profiles_single_owner",
            "role",
            unique=True,
            postgresql_where=db.text("role = 'owner'"),
            sqlite_where=db.text("role = 'owner'"),
        ),
        db.CheckConstraint(
            "role IN ('owner', 'receptionist')",
            name="ck_user_profiles_valid_role",
        ),
    )

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=generate_uuid,
    )

    supabase_user_id = db.Column(
        db.String(36),
        nullable=False,
        unique=True,
        index=True,
    )

    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150))

    role = db.Column(
        db.String(20),
        nullable=False,
        default="receptionist",
        index=True,
    )

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )
