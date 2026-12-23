from app.extensions import db
from app.models.core import generate_uuid, utc_now


class CarpetDetails(db.Model):
    __tablename__ = "carpet_details"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    website_booking_id = db.Column(db.String(80), unique=True)
    delivery_status = db.Column(
        db.String(30),
        nullable=False,
        default="pending",
    )
    delivery_date = db.Column(db.Date)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class CarpetItem(db.Model):
    __tablename__ = "carpet_items"

    __table_args__ = (
        db.CheckConstraint(
            "length_ft > 0 AND width_ft > 0 AND area_sqft > 0",
            name="ck_carpet_item_positive_dimensions",
        ),
        db.CheckConstraint(
            "unit_price_per_sqft >= 0 AND line_amount >= 0",
            name="ck_carpet_item_nonnegative_prices",
        ),
        db.CheckConstraint(
            "discount_allocated >= 0 AND discount_allocated <= line_amount",
            name="ck_carpet_item_valid_discount_allocation",
        ),
        db.CheckConstraint(
            "final_line_amount IS NULL OR "
            "final_line_amount = line_amount - discount_allocated",
            name="ck_carpet_item_final_line_amount",
        ),
        db.CheckConstraint(
            "status IN ('received', 'cleaning', 'completed', 'delivered')",
            name="ck_carpet_item_status",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    carpet_details_id = db.Column(
        db.String(36),
        db.ForeignKey("carpet_details.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    item_reference = db.Column(db.String(40), nullable=False)
    length_ft = db.Column(db.Numeric(8, 2), nullable=False)
    width_ft = db.Column(db.Numeric(8, 2), nullable=False)
    area_sqft = db.Column(db.Numeric(10, 2), nullable=False)

    colour = db.Column(db.String(100))
    description = db.Column(db.Text)

    unit_price_per_sqft = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=25,
    )
    line_amount = db.Column(db.Numeric(12, 2), nullable=False)

    # One cleaner is responsible for each individual carpet.
    assigned_employee_id = db.Column(
        db.String(36),
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        index=True,
    )

    # These values are populated by the job discount-allocation service.
    discount_allocated = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=0,
    )
    final_line_amount = db.Column(db.Numeric(12, 2))

    status = db.Column(db.String(30), nullable=False, default="received")

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )


class CarpetPhoto(db.Model):
    __tablename__ = "carpet_photos"

    __table_args__ = (
        db.CheckConstraint(
            "photo_type IN ('before', 'after', 'other')",
            name="ck_carpet_photo_type",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    carpet_item_id = db.Column(
        db.String(36),
        db.ForeignKey("carpet_items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    storage_path = db.Column(db.String(500), nullable=False)
    photo_type = db.Column(db.String(20), nullable=False, default="other")
    original_filename = db.Column(db.String(255))
    uploaded_by = db.Column(db.String(36), nullable=False)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class CarWashDetails(db.Model):
    __tablename__ = "car_wash_details"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    number_plate = db.Column(db.String(30), nullable=False, index=True)
    vehicle_description = db.Column(db.String(150))
    wash_service_type = db.Column(db.String(100), nullable=False)

    collection_status = db.Column(
        db.String(30),
        nullable=False,
        default="pending",
    )
    date_out = db.Column(db.DateTime(timezone=True))

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class SofaDetails(db.Model):
    __tablename__ = "sofa_details"

    __table_args__ = (
        db.CheckConstraint(
            "number_of_seats > 0",
            name="ck_sofa_positive_seat_count",
        ),
        db.CheckConstraint(
            "completion_status IN ('pending', 'in_progress', 'completed')",
            name="ck_sofa_completion_status",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    number_of_seats = db.Column(db.Integer, nullable=False)
    description = db.Column(db.Text)

    completion_status = db.Column(
        db.String(30),
        nullable=False,
        default="pending",
    )

    completed_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class LaundryDetails(db.Model):
    __tablename__ = "laundry_details"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    delivery_status = db.Column(
        db.String(30),
        nullable=False,
        default="pending",
    )
    delivery_date = db.Column(db.DateTime(timezone=True))

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class LaundryItem(db.Model):
    __tablename__ = "laundry_items"

    __table_args__ = (
        db.CheckConstraint(
            "item_type IN ('curtains', 'duvets', 'clothes', "
            "'bedsheets', 'towels', 'blankets', 'others')",
            name="ck_laundry_item_type",
        ),
        db.CheckConstraint(
            "quantity > 0 AND unit_price >= 0 AND line_amount >= 0",
            name="ck_laundry_item_values",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    laundry_details_id = db.Column(
        db.String(36),
        db.ForeignKey("laundry_details.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    item_type = db.Column(db.String(30), nullable=False)
    description = db.Column(db.String(255))
    quantity = db.Column(db.Integer, nullable=False)

    unit_price = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    line_amount = db.Column(db.Numeric(12, 2), nullable=False)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class PostConstructionDetails(db.Model):
    __tablename__ = "post_construction_details"

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    project_description = db.Column(db.Text, nullable=False)
    start_date = db.Column(db.Date)
    target_completion_date = db.Column(db.Date)
    actual_completion_date = db.Column(db.Date)

    quoted_amount = db.Column(db.Numeric(12, 2))

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )


class CompoundDetails(db.Model):
    __tablename__ = "compound_details"

    __table_args__ = (
        db.CheckConstraint(
            "cleaning_type IN ('cabros', 'mazeras', "
            "'general_compound', 'other')",
            name="ck_compound_cleaning_type",
        ),
        db.CheckConstraint(
            "area IS NULL OR area > 0",
            name="ck_compound_positive_area",
        ),
        db.CheckConstraint(
            "completion_status IN ('pending', 'in_progress', 'completed')",
            name="ck_compound_completion_status",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=generate_uuid)
    client_record_id = db.Column(db.String(36), unique=True, nullable=False)

    job_id = db.Column(
        db.String(36),
        db.ForeignKey("service_jobs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    cleaning_type = db.Column(db.String(40), nullable=False)
    surface_type = db.Column(db.String(100))
    area = db.Column(db.Numeric(12, 2))
    area_unit = db.Column(db.String(30))
    description = db.Column(db.Text)

    completion_status = db.Column(
        db.String(30),
        nullable=False,
        default="pending",
    )
    completed_at = db.Column(db.DateTime(timezone=True))

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)
