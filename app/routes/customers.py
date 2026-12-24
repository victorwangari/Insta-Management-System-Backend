from sqlalchemy.exc import IntegrityError
from flask import Blueprint, jsonify, request

from app.auth.decorators import require_role
from app.extensions import db
from app.models import Customer
from app.models.core import generate_uuid


customers_bp = Blueprint("customers", __name__)


EDITABLE_FIELDS = {
    "name": 150,
    "phone": 30,
    "email": 150,
    "location": 255,
    "notes": None,
}


def serialize_customer(customer):
    return {
        "id": customer.id,
        "name": customer.name,
        "phone": customer.phone,
        "email": customer.email,
        "location": customer.location,
        "notes": customer.notes,
        "is_active": customer.is_active,
        "created_at": (
            customer.created_at.isoformat()
            if customer.created_at else None
        ),
        "updated_at": (
            customer.updated_at.isoformat()
            if customer.updated_at else None
        ),
    }


def validate_customer_data(data, creating=False):
    if not isinstance(data, dict):
        return None, "A valid JSON object is required."

    unknown_fields = set(data) - set(EDITABLE_FIELDS)

    if unknown_fields:
        return None, (
            "Unsupported fields: "
            + ", ".join(sorted(unknown_fields))
        )

    if creating and not {"name", "phone"}.issubset(data):
        return None, "Customer name and phone are required."

    cleaned = {}

    for field, value in data.items():
        if value is not None and not isinstance(value, str):
            return None, f"{field} must be text."

        value = value.strip() if value is not None else None

        if field in ("name", "phone") and not value:
            return None, f"{field} cannot be empty."

        if value and EDITABLE_FIELDS[field]:
            if len(value) > EDITABLE_FIELDS[field]:
                return None, (
                    f"{field} cannot exceed "
                    f"{EDITABLE_FIELDS[field]} characters."
                )

        cleaned[field] = value or None

    if creating and (
        not cleaned.get("name") or not cleaned.get("phone")
    ):
        return None, "Customer name and phone are required."

    return cleaned, None


@customers_bp.get("/customers")
@require_role("owner", "receptionist")
def list_customers():
    page = request.args.get("page", default=1, type=int)
    per_page = request.args.get("per_page", default=20, type=int)
    search = request.args.get("search", default="", type=str).strip()

    if page < 1 or per_page < 1:
        return jsonify({"error": "Invalid pagination values."}), 400

    per_page = min(per_page, 100)

    statement = db.select(Customer).where(
        Customer.is_active.is_(True)
    )

    if search:
        pattern = f"%{search}%"
        statement = statement.where(
            db.or_(
                Customer.name.ilike(pattern),
                Customer.phone.ilike(pattern),
            )
        )

    total = db.session.scalar(
        db.select(db.func.count()).select_from(
            statement.order_by(None).subquery()
        )
    )

    customers = db.session.execute(
        statement.order_by(
            Customer.created_at.desc(),
            Customer.id.desc(),
        )
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).scalars().all()

    return jsonify({
        "customers": [
            serialize_customer(customer)
            for customer in customers
        ],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": (total + per_page - 1) // per_page,
        },
    }), 200


@customers_bp.post("/customers")
@require_role("owner", "receptionist")
def create_customer():
    data, error = validate_customer_data(
        request.get_json(silent=True),
        creating=True,
    )

    if error:
        return jsonify({"error": error}), 400

    customer = Customer(
        client_record_id=generate_uuid(),
        **data,
    )

    try:
        db.session.add(customer)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "error": "The customer could not be saved.",
        }), 409

    return jsonify({
        "message": "Customer created successfully.",
        "customer": serialize_customer(customer),
    }), 201


@customers_bp.get("/customers/<customer_id>")
@require_role("owner", "receptionist")
def get_customer(customer_id):
    customer = db.session.get(Customer, customer_id)

    if customer is None:
        return jsonify({"error": "Customer not found."}), 404

    return jsonify({
        "customer": serialize_customer(customer),
    }), 200


@customers_bp.patch("/customers/<customer_id>")
@require_role("owner", "receptionist")
def update_customer(customer_id):
    customer = db.session.get(Customer, customer_id)

    if customer is None:
        return jsonify({"error": "Customer not found."}), 404

    if not customer.is_active:
        return jsonify({
            "error": "Inactive customers cannot be updated.",
        }), 409

    data, error = validate_customer_data(
        request.get_json(silent=True)
    )

    if error:
        return jsonify({"error": error}), 400

    for field, value in data.items():
        setattr(customer, field, value)

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "error": "The customer could not be updated.",
        }), 409

    return jsonify({
        "message": "Customer updated successfully.",
        "customer": serialize_customer(customer),
    }), 200


@customers_bp.delete("/customers/<customer_id>")
@require_role("owner", "receptionist")
def deactivate_customer(customer_id):
    customer = db.session.get(Customer, customer_id)

    if customer is None:
        return jsonify({"error": "Customer not found."}), 404

    if not customer.is_active:
        return jsonify({
            "error": "Customer is already inactive.",
        }), 409

    customer.is_active = False
    db.session.commit()

    return jsonify({
        "message": "Customer deactivated successfully.",
    }), 200
