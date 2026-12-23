from app.extensions import db
from app.models.core import generate_uuid, utc_now


class InvoiceSnapshot(db.Model):
    __tablename__ = "invoice_snapshots"

    __table_args__ = (
        db.CheckConstraint(
            "revision_number > 0",
            name="ck_invoice_snapshot_positive_revision",
        ),
        db.UniqueConstraint(
            "job_id",
            "revision_number",
            name="uq_invoice_job_revision",
        ),
    )

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=generate_uuid,
    )

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    invoice_number = db.Column(
        db.String(50),
        unique=True,
        nullable=False,
    )

    revision_number = db.Column(
        db.Integer,
        nullable=False,
    )

    # Complete invoice content at the moment of approval.
    snapshot_data = db.Column(
        db.JSON,
        nullable=False,
    )

    # SHA-256 hash of the canonical snapshot JSON.
    snapshot_hash = db.Column(
        db.String(64),
        nullable=False,
    )

    approved_by = db.Column(
        db.String(36),
        nullable=False,
    )

    approved_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
