from sqlalchemy.exc import IntegrityError
from flask import Blueprint, g, jsonify, request

from app.auth.decorators import require_role
from app.extensions import db
from app.models import Employee
from app.models.core import generate_uuid
from app.services.audit import record_audit


employees_bp = Blueprint("employees", __name__)

EDITABLE_FIELDS = {
    "employee_code": 30,
    "full_name": 150,
    "phone": 30,
    "email": 150,
    "notes": None,
}


def serialize_employee(employee):
    return {
        "id": employee.id,
        "employee_code": employee.employee_code,
        "full_name": employee.full_name,
        "phone": employee.phone,
        "email": employee.email,
        "notes": employee.notes,
        "is_active": employee.is_active,
        "created_at": (
            employee.created_at.isoformat()
            if employee.created_at else None
        ),
        "updated_at": (
            employee.updated_at.isoformat()
            if employee.updated_at else None
        ),
    }


def validate_employee_data(data, creating=False):
    if not isinstance(data, dict):
        return None, "A valid JSON object is required."

    allowed = set(EDITABLE_FIELDS)
    if not creating:
        allowed.add("is_active")

    unknown = set(data) - allowed
    if unknown:
        return None, (
            "Unsupported fields: " + ", ".join(sorted(unknown))
        )

    if creating and not {"full_name", "phone"}.issubset(data):
        return None, "Cleaner name and phone are required."

    cleaned = {}

    for field, value in data.items():
        if field == "is_active":
            if not isinstance(value, bool):
                return None, "is_active must be a boolean."
            cleaned[field] = value
            continue

        if value is not None and not isinstance(value, str):
            return None, f"{field} must be text."

        value = value.strip() if value is not None else None

        if field in ("full_name", "phone") and not value:
            return None, f"{field} cannot be empty."

        limit = EDITABLE_FIELDS[field]
        if value and limit and len(value) > limit:
            return None, f"{field} cannot exceed {limit} characters."

        cleaned[field] = value or None

    if creating and (
        not cleaned.get("full_name") or not cleaned.get("phone")
    ):
        return None, "Cleaner name and phone are required."

    return cleaned, None


@employees_bp.get("/employees")
@require_role("owner", "receptionist")
def list_employees():
    include_inactive = (
        request.args.get("include_inactive", "false").lower() == "true"
    )

    statement = db.select(Employee)

    if not include_inactive:
        statement = statement.where(Employee.is_active.is_(True))

    employees = db.session.execute(
        statement.order_by(Employee.full_name.asc(), Employee.id.asc())
    ).scalars().all()

    return jsonify({
        "employees": [serialize_employee(employee) for employee in employees],
    }), 200


@employees_bp.post("/employees")
@require_role("owner")
def create_employee():
    data, error = validate_employee_data(
        request.get_json(silent=True),
        creating=True,
    )

    if error:
        return jsonify({"error": error}), 400

    employee = Employee(
        id=generate_uuid(),
        is_active=True,
        **data,
    )

    try:
        db.session.add(employee)
        db.session.flush()

        record_audit(
            actor_id=g.current_user.supabase_user_id,
            action="employee.created",
            entity_type="employee",
            entity_id=employee.id,
            after_data={
                "full_name": employee.full_name,
                "phone": employee.phone,
                "employee_code": employee.employee_code,
            },
        )

        db.session.commit()

    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "error": "The cleaner could not be saved. Check the employee code.",
        }), 409

    return jsonify({
        "message": "Cleaner added successfully.",
        "employee": serialize_employee(employee),
    }), 201


@employees_bp.patch("/employees/<employee_id>")
@require_role("owner")
def update_employee(employee_id):
    employee = db.session.get(Employee, employee_id)

    if employee is None:
        return jsonify({"error": "Cleaner not found."}), 404

    data, error = validate_employee_data(
        request.get_json(silent=True),
    )

    if error:
        return jsonify({"error": error}), 400

    if not data:
        return jsonify({"error": "At least one field must be provided."}), 400

    before = {
        field: getattr(employee, field)
        for field in data
    }

    for field, value in data.items():
        setattr(employee, field, value)

    try:
        record_audit(
            actor_id=g.current_user.supabase_user_id,
            action="employee.updated",
            entity_type="employee",
            entity_id=employee.id,
            before_data=before,
            after_data=data,
        )
        db.session.commit()

    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "error": "The cleaner could not be updated. Check the employee code.",
        }), 409

    return jsonify({
        "message": "Cleaner updated successfully.",
        "employee": serialize_employee(employee),
    }), 200
