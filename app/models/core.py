from datetime import datetime, timezone
from uuid import uuid4

from app.extensions import db


def generate_uuid():
    return str(uuid4())


def utc_now():
    return datetime.now(timezone.utc)


class Customer(db.Model):
    __tablename__ = "customers"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False, index=True)
    phone = db.Column(db.String(30), nullable=False, index=True)
    email = db.Column(db.String(150))
    location = db.Column(db.String(255))
    notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    jobs = db.relationship("ServiceJob", back_populates="customer")


class Employee(db.Model):
    __tablename__ = "employees"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    employee_code = db.Column(db.String(30), unique=True)
    full_name = db.Column(db.String(150), nullable=False, index=True)
    phone = db.Column(db.String(30), nullable=False, index=True)
    email = db.Column(db.String(150))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    job_assignments = db.relationship(
        "JobCleaner",
        back_populates="employee",
    )


class ServiceJob(db.Model):
    __tablename__ = "service_jobs"

    __table_args__ = (
        db.CheckConstraint(
            "service_type IN "
            "('carpet', 'car_wash', 'sofa', 'laundry', "
            "'post_construction', 'compound')",
            name="ck_service_jobs_service_type",
        ),
        db.CheckConstraint(
            "invoice_status IN "
            "('draft', 'pending_approval', 'approved', 'cancelled')",
            name="ck_service_jobs_invoice_status",
        ),
        db.CheckConstraint(
            "amount_charged >= 0",
            name="ck_service_jobs_nonnegative_charge",
        ),
        db.CheckConstraint(
            "discount_amount >= 0",
            name="ck_service_jobs_nonnegative_discount",
        ),
        db.CheckConstraint(
            "final_amount >= 0",
            name="ck_service_jobs_nonnegative_final_amount",
        ),
        db.CheckConstraint(
            "discount_amount <= amount_charged",
            name="ck_service_jobs_discount_within_charge",
        ),
        db.CheckConstraint(
            "final_amount = amount_charged - discount_amount",
            name="ck_service_jobs_final_amount_matches",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)
    job_number = db.Column(db.String(40), unique=True, nullable=False, index=True)

    customer_id = db.Column(
        db.String(36),
        db.ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    service_type = db.Column(db.String(40), nullable=False, index=True)
    job_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(40), nullable=False, default="open")

    amount_charged = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    discount_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    final_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)

    notes = db.Column(db.Text)

    # Supabase Auth user ID of the person who created the job.
    created_by = db.Column(db.String(36), nullable=False)

    # Invoice approval is a separate owner-controlled process.
    invoice_status = db.Column(
        db.String(30),
        nullable=False,
        default="draft",
    )
    approved_by = db.Column(db.String(36))
    approved_at = db.Column(db.DateTime(timezone=True))
    approval_notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    customer = db.relationship("Customer", back_populates="jobs")

    cleaner_assignments = db.relationship(
        "JobCleaner",
        back_populates="job",
        cascade="all, delete-orphan",
    )


class JobCleaner(db.Model):
    __tablename__ = "job_cleaners"

    __table_args__ = (
        db.UniqueConstraint(
            "job_id",
            "employee_id",
            name="uq_job_cleaner",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    employee_id = db.Column(
        db.String(36),
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    assigned_at = db.Column(db.DateTime(timezone=True), default=utc_now)

    job = db.relationship("ServiceJob", back_populates="cleaner_assignments")
    employee = db.relationship("Employee", back_populates="job_assignments")
