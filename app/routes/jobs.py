from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import IntegrityError

from app.auth.decorators import require_role
from app.extensions import db
from app.models import (
    Customer,
    Employee,
    ServiceJob,
    CarpetDetails,
    CarpetItem,
)
from app.models.core import generate_uuid
from app.services.audit import record_audit
from app.services.carpet_pricing import allocate_carpet_job_discount


jobs_bp = Blueprint("jobs", __name__)

ALLOWED_SERVICE_TYPES = {
    "carpet",
    "car_wash",
    "sofa",
    "laundry",
    "post_construction",
    "compound",
}

EDITABLE_FIELDS = {
    "customer_id",
    "service_type",
    "job_date",
    "notes",
}


def generate_job_number(job_date):
    date_part = job_date.strftime("%Y%m%d")
    unique_part = uuid4().hex[:8].upper()
    return f"IC-{date_part}-{unique_part}"


def serialize_job(job, include_financials=False):
    result = {
        "id": job.id,
        "job_number": job.job_number,
        "customer": {
            "id": job.customer.id,
            "name": job.customer.name,
            "phone": job.customer.phone,
            "location": job.customer.location,
        },
        "service_type": job.service_type,
        "job_date": job.job_date.isoformat(),
        "status": job.status,
        "notes": job.notes,
        "invoice_status": job.invoice_status,
        "created_at": (
            job.created_at.isoformat() if job.created_at else None
        ),
        "updated_at": (
            job.updated_at.isoformat() if job.updated_at else None
        ),
    }

    if include_financials:
        result.update({
            "amount_charged": str(job.amount_charged),
            "discount_amount": str(job.discount_amount),
            "final_amount": str(job.final_amount),
        })

    return result


def validate_job_data(data):
    if not isinstance(data, dict):
        return None, "A valid JSON object is required."

    unknown_fields = set(data) - EDITABLE_FIELDS

    if unknown_fields:
        return None, (
            "Unsupported fields: "
            + ", ".join(sorted(unknown_fields))
        )

    if not {"customer_id", "service_type"}.issubset(data):
        return None, "Customer and service type are required."

    customer_id = data.get("customer_id")
    service_type = data.get("service_type")

    if not isinstance(customer_id, str) or not customer_id.strip():
        return None, "A valid customer ID is required."

    if not isinstance(service_type, str):
        return None, "Service type must be text."

    service_type = service_type.strip().lower()

    if service_type not in ALLOWED_SERVICE_TYPES:
        return None, "Unsupported service type."

    notes = data.get("notes")

    if notes is not None and not isinstance(notes, str):
        return None, "Notes must be text."

    if notes and len(notes) > 10000:
        return None, "Notes cannot exceed 10000 characters."

    raw_job_date = data.get("job_date")

    if raw_job_date is None:
        job_date = datetime.now(
            ZoneInfo("Africa/Nairobi")
        ).date()
    else:
        if not isinstance(raw_job_date, str):
            return None, "Job date must use YYYY-MM-DD format."

        try:
            job_date = date.fromisoformat(raw_job_date)
        except ValueError:
            return None, "Job date must use YYYY-MM-DD format."

        if job_date.isoformat() != raw_job_date:
            return None, "Job date must use YYYY-MM-DD format."

    return {
        "customer_id": customer_id.strip(),
        "service_type": service_type,
        "job_date": job_date,
        "notes": notes.strip() or None if notes else None,
    }, None




def validate_carpet_intake(data):
    if not isinstance(data, dict):
        return None, "A valid JSON object is required."

    allowed_fields = {
        "customer_id",
        "customer",
        "carpets",
        "website_booking_id",
        "job_date",
        "notes",
    }

    unknown = set(data) - allowed_fields
    if unknown:
        return None, "Unsupported fields: " + ", ".join(sorted(unknown))

    has_customer_id = "customer_id" in data
    has_customer = "customer" in data

    if has_customer_id == has_customer:
        return None, "Provide either customer_id or customer details."

    customer_id = data.get("customer_id")
    customer_data = data.get("customer")

    if has_customer_id:
        if not isinstance(customer_id, str) or not customer_id.strip():
            return None, "A valid customer ID is required."
        customer_id = customer_id.strip()
    else:
        if not isinstance(customer_data, dict):
            return None, "Customer details must be an object."

        allowed_customer_fields = {"name", "phone", "location", "email", "notes"}
        unknown_customer_fields = set(customer_data) - allowed_customer_fields

        if unknown_customer_fields:
            return None, (
                "Unsupported customer fields: "
                + ", ".join(sorted(unknown_customer_fields))
            )

        for field in ("name", "phone"):
            value = customer_data.get(field)
            if not isinstance(value, str) or not value.strip():
                return None, f"Customer {field} is required."

        limits = {
            "name": 150,
            "phone": 30,
            "location": 255,
            "email": 150,
        }

        for field, limit in limits.items():
            value = customer_data.get(field)
            if value is not None and (
                not isinstance(value, str) or len(value.strip()) > limit
            ):
                return None, f"Customer {field} must be text of at most {limit} characters."

        customer_notes = customer_data.get("notes")
        if customer_notes is not None and not isinstance(customer_notes, str):
            return None, "Customer notes must be text."

    raw_carpets = data.get("carpets")

    if not isinstance(raw_carpets, list) or not raw_carpets:
        return None, "At least one carpet is required."

    if len(raw_carpets) > 100:
        return None, "A job cannot contain more than 100 carpets."

    validated_carpets = []
    money_places = Decimal("0.01")

    for index, carpet_data in enumerate(raw_carpets, start=1):
        if not isinstance(carpet_data, dict):
            return None, f"Carpet {index} must be an object."

        allowed_carpet_fields = {
            "length_ft",
            "width_ft",
            "colour",
            "description",
            "assigned_employee_id",
        }

        unknown_carpet_fields = set(carpet_data) - allowed_carpet_fields
        if unknown_carpet_fields:
            return None, (
                f"Unsupported fields for carpet {index}: "
                + ", ".join(sorted(unknown_carpet_fields))
            )

        dimensions = {}

        for field in ("length_ft", "width_ft"):
            try:
                raw_value = carpet_data.get(field)
                if isinstance(raw_value, bool) or raw_value is None:
                    raise InvalidOperation

                value = Decimal(str(raw_value))

                if not value.is_finite() or value <= 0:
                    raise InvalidOperation

                if value > Decimal("999999.99"):
                    raise InvalidOperation

                if value != value.quantize(money_places):
                    raise InvalidOperation

                dimensions[field] = value.quantize(money_places)

            except (InvalidOperation, ValueError, TypeError):
                return None, (
                    f"Carpet {index} requires valid positive dimensions "
                    "with no more than two decimal places."
                )

        area = (
            dimensions["length_ft"] * dimensions["width_ft"]
        ).quantize(money_places, rounding=ROUND_HALF_UP)

        if area <= 0 or area > Decimal("99999999.99"):
            return None, f"Carpet {index} has an invalid area."

        line_amount = (
            area * Decimal("25.00")
        ).quantize(money_places, rounding=ROUND_HALF_UP)

        colour = carpet_data.get("colour")
        description = carpet_data.get("description")

        if colour is not None and (
            not isinstance(colour, str) or len(colour.strip()) > 100
        ):
            return None, f"Carpet {index} colour must be text of at most 100 characters."

        if description is not None and (
            not isinstance(description, str) or len(description) > 5000
        ):
            return None, f"Carpet {index} description must be text of at most 5000 characters."

        cleaner_id = carpet_data.get("assigned_employee_id")
        if cleaner_id is not None:
            if not isinstance(cleaner_id, str) or not cleaner_id.strip():
                return None, f"Carpet {index} has an invalid cleaner ID."
            cleaner_id = cleaner_id.strip()

        validated_carpets.append({
            "length_ft": dimensions["length_ft"],
            "width_ft": dimensions["width_ft"],
            "area_sqft": area,
            "line_amount": line_amount,
            "colour": colour.strip() if colour else None,
            "description": description.strip() if description else None,
            "assigned_employee_id": cleaner_id,
        })

    website_booking_id = data.get("website_booking_id")

    if website_booking_id is not None:
        if (
            not isinstance(website_booking_id, str)
            or not website_booking_id.strip()
            or len(website_booking_id.strip()) > 80
        ):
            return None, "Website booking ID must be non-empty text of at most 80 characters."
        website_booking_id = website_booking_id.strip()

    notes = data.get("notes")
    if notes is not None and (
        not isinstance(notes, str) or len(notes) > 10000
    ):
        return None, "Job notes must be text of at most 10000 characters."

    raw_job_date = data.get("job_date")
    if raw_job_date is None:
        job_date = datetime.now(ZoneInfo("Africa/Nairobi")).date()
    else:
        if not isinstance(raw_job_date, str):
            return None, "Job date must use YYYY-MM-DD format."
        try:
            job_date = date.fromisoformat(raw_job_date)
        except ValueError:
            return None, "Job date must use YYYY-MM-DD format."
        if job_date.isoformat() != raw_job_date:
            return None, "Job date must use YYYY-MM-DD format."

    return {
        "customer_id": customer_id,
        "customer": customer_data,
        "carpets": validated_carpets,
        "website_booking_id": website_booking_id,
        "job_date": job_date,
        "notes": notes.strip() if notes else None,
    }, None


def serialize_carpet_intake(job, carpets, include_financials=False):
    result = serialize_job(job, include_financials=include_financials)
    result["carpets"] = []

    for carpet in carpets:
        item = {
            "id": carpet.id,
            "item_reference": carpet.item_reference,
            "length_ft": str(carpet.length_ft),
            "width_ft": str(carpet.width_ft),
            "area_sqft": str(carpet.area_sqft),
            "colour": carpet.colour,
            "description": carpet.description,
            "assigned_employee_id": carpet.assigned_employee_id,
            "status": carpet.status,
        }

        if include_financials:
            item.update({
                "unit_price_per_sqft": str(carpet.unit_price_per_sqft),
                "line_amount": str(carpet.line_amount),
                "discount_allocated": str(carpet.discount_allocated),
                "final_line_amount": str(carpet.final_line_amount),
            })

        result["carpets"].append(item)

    return result


@jobs_bp.post("/jobs/carpet-intake")
@require_role("owner", "receptionist")
def create_carpet_intake():
    data, error = validate_carpet_intake(request.get_json(silent=True))

    if error:
        return jsonify({"error": error}), 400

    customer = None

    if data["customer_id"]:
        customer = db.session.get(Customer, data["customer_id"])

        if customer is None or not customer.is_active:
            return jsonify({
                "error": "An existing active customer is required.",
            }), 404

    else:
        customer_data = data["customer"]
        customer = Customer(
            id=generate_uuid(),
            client_record_id=generate_uuid(),
            name=customer_data["name"].strip(),
            phone=customer_data["phone"].strip(),
            location=(
                customer_data.get("location").strip()
                if customer_data.get("location")
                else None
            ),
            email=(
                customer_data.get("email").strip()
                if customer_data.get("email")
                else None
            ),
            notes=(
                customer_data.get("notes").strip()
                if customer_data.get("notes")
                else None
            ),
            is_active=True,
        )

    cleaner_ids = {
        carpet["assigned_employee_id"]
        for carpet in data["carpets"]
        if carpet["assigned_employee_id"] is not None
    }

    if cleaner_ids:
        active_cleaners = set(
            db.session.execute(
                db.select(Employee.id).where(
                    Employee.id.in_(cleaner_ids),
                    Employee.is_active.is_(True),
                )
            ).scalars().all()
        )

        if active_cleaners != cleaner_ids:
            return jsonify({
                "error": "One or more assigned cleaners do not exist or are inactive.",
            }), 400

    subtotal = sum(
        (carpet["line_amount"] for carpet in data["carpets"]),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    discount = (
        (subtotal * Decimal("0.20")).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        if data["website_booking_id"]
        else Decimal("0.00")
    )

    final_amount = subtotal - discount

    job = ServiceJob(
        id=generate_uuid(),
        client_record_id=generate_uuid(),
        job_number=generate_job_number(data["job_date"]),
        customer=customer,
        service_type="carpet",
        job_date=data["job_date"],
        notes=data["notes"],
        created_by=g.current_user.supabase_user_id,
        status="open",
        invoice_status="draft",
        amount_charged=subtotal,
        discount_amount=discount,
        final_amount=final_amount,
    )

    details = CarpetDetails(
        id=generate_uuid(),
        client_record_id=generate_uuid(),
        job_id=job.id,
        website_booking_id=data["website_booking_id"],
        delivery_status="pending",
    )

    db.session.add_all([job, details])

    items = []

    for index, carpet in enumerate(data["carpets"], start=1):
        item = CarpetItem(
            id=generate_uuid(),
            client_record_id=generate_uuid(),
            carpet_details_id=details.id,
            item_reference=f"CARPET-{index:03d}",
            length_ft=carpet["length_ft"],
            width_ft=carpet["width_ft"],
            area_sqft=carpet["area_sqft"],
            colour=carpet["colour"],
            description=carpet["description"],
            unit_price_per_sqft=Decimal("25.00"),
            line_amount=carpet["line_amount"],
            assigned_employee_id=carpet["assigned_employee_id"],
            discount_allocated=Decimal("0.00"),
            final_line_amount=None,
            status="received",
        )
        items.append(item)

    db.session.add_all(items)

    try:
        db.session.flush()

        allocate_carpet_job_discount(job_id=job.id)

        record_audit(
            actor_id=g.current_user.supabase_user_id,
            action="job.created",
            entity_type="service_job",
            entity_id=job.id,
            after_data={
                "job_number": job.job_number,
                "customer_id": customer.id,
                "service_type": "carpet",
                "job_date": job.job_date.isoformat(),
                "status": job.status,
                "invoice_status": job.invoice_status,
                "carpet_count": len(items),
                "website_booking": bool(data["website_booking_id"]),
            },
        )

        db.session.commit()

    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "error": "The carpet job could not be saved. Check for a duplicate booking ID and try again.",
        }), 409

    except (ValueError, InvalidOperation):
        db.session.rollback()
        return jsonify({
            "error": "The carpet job could not be saved because its pricing data is invalid.",
        }), 400

    return jsonify({
        "message": "Carpet job created successfully.",
        "job": serialize_carpet_intake(
            job,
            items,
            include_financials=g.current_user.role == "owner",
        ),
    }), 201


@jobs_bp.get("/jobs")
@require_role("owner", "receptionist")
def list_jobs():
    page = request.args.get("page", default=1, type=int)
    per_page = request.args.get("per_page", default=20, type=int)
    search = request.args.get("search", default="", type=str).strip()
    service_type = request.args.get(
        "service_type", default="", type=str
    ).strip().lower()
    status = request.args.get("status", default="", type=str).strip()

    if page < 1 or per_page < 1:
        return jsonify({"error": "Invalid pagination values."}), 400

    if service_type and service_type not in ALLOWED_SERVICE_TYPES:
        return jsonify({"error": "Unsupported service type."}), 400

    per_page = min(per_page, 100)

    statement = db.select(ServiceJob).join(
        Customer,
        ServiceJob.customer_id == Customer.id,
    )

    if service_type:
        statement = statement.where(
            ServiceJob.service_type == service_type
        )

    if status:
        statement = statement.where(ServiceJob.status == status)

    if search:
        pattern = f"%{search}%"
        statement = statement.where(
            db.or_(
                ServiceJob.job_number.ilike(pattern),
                Customer.name.ilike(pattern),
                Customer.phone.ilike(pattern),
            )
        )

    total = db.session.scalar(
        db.select(db.func.count()).select_from(
            statement.order_by(None).subquery()
        )
    )

    jobs = db.session.execute(
        statement.order_by(
            ServiceJob.created_at.desc(),
            ServiceJob.id.desc(),
        )
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).scalars().all()

    include_financials = g.current_user.role == "owner"

    return jsonify({
        "jobs": [
            serialize_job(job, include_financials)
            for job in jobs
        ],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": (total + per_page - 1) // per_page,
        },
    }), 200


@jobs_bp.post("/jobs")
@require_role("owner", "receptionist")
def create_job():
    data, error = validate_job_data(
        request.get_json(silent=True)
    )

    if error:
        return jsonify({"error": error}), 400

    customer = db.session.get(Customer, data["customer_id"])

    if customer is None or not customer.is_active:
        return jsonify({
            "error": "An existing active customer is required.",
        }), 404

    job = ServiceJob(
        id=generate_uuid(),
        client_record_id=generate_uuid(),
        job_number=generate_job_number(data["job_date"]),
        customer_id=customer.id,
        service_type=data["service_type"],
        job_date=data["job_date"],
        notes=data["notes"],
        created_by=g.current_user.supabase_user_id,
        status="open",
        invoice_status="draft",
        amount_charged=0,
        discount_amount=0,
        final_amount=0,
    )

    try:
        db.session.add(job)
        db.session.flush()

        record_audit(
            actor_id=g.current_user.supabase_user_id,
            action="job.created",
            entity_type="service_job",
            entity_id=job.id,
            after_data={
                "job_number": job.job_number,
                "customer_id": customer.id,
                "service_type": job.service_type,
                "job_date": job.job_date.isoformat(),
                "status": job.status,
                "invoice_status": job.invoice_status,
            },
        )

        db.session.commit()

    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "error": "The job could not be saved. Please try again.",
        }), 409

    return jsonify({
        "message": "Job created successfully.",
        "job": serialize_job(
            job,
            include_financials=g.current_user.role == "owner",
        ),
    }), 201


@jobs_bp.get("/jobs/<job_id>")
@require_role("owner", "receptionist")
def get_job(job_id):
    job = db.session.get(ServiceJob, job_id)

    if job is None:
        return jsonify({"error": "Job not found."}), 404

    return jsonify({
        "job": serialize_job(
            job,
            include_financials=g.current_user.role == "owner",
        ),
    }), 200
