import re

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from supabase import create_client

from app.auth.decorators import require_role
from app.extensions import db
from app.models import UserProfile
from app.services.audit import record_audit


users_bp = Blueprint("users", __name__)


def serialize_user(user):
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


@users_bp.get("/users")
@require_role("owner")
def list_users():
    users = db.session.execute(
        db.select(UserProfile).order_by(UserProfile.created_at.desc())
    ).scalars().all()

    return jsonify({
        "users": [serialize_user(user) for user in users],
    }), 200


@users_bp.post("/users")
@require_role("owner")
def create_user():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "A valid JSON object is required."}), 400

    allowed_fields = {"full_name", "email"}
    unknown_fields = set(data) - allowed_fields

    if unknown_fields:
        return jsonify({
            "error": "Unsupported fields: " + ", ".join(sorted(unknown_fields)),
        }), 400

    full_name = data.get("full_name")
    email = data.get("email")

    if not isinstance(full_name, str) or not full_name.strip():
        return jsonify({"error": "Full name is required."}), 400

    full_name = full_name.strip()

    if len(full_name) > 150:
        return jsonify({"error": "Full name must not exceed 150 characters."}), 400

    if not isinstance(email, str):
        return jsonify({"error": "A valid email address is required."}), 400

    email = email.strip().lower()

    if len(email) > 150 or not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+", email
    ):
        return jsonify({"error": "A valid email address is required."}), 400

    existing = db.session.execute(
        db.select(UserProfile).where(
            func.lower(UserProfile.email) == email
        )
    ).scalar_one_or_none()

    if existing:
        return jsonify({"error": "An account with this email already exists."}), 409

    supabase_url = current_app.config.get("SUPABASE_URL")
    secret_key = current_app.config.get("SUPABASE_SECRET_KEY")

    if not supabase_url or not secret_key:
        return jsonify({
            "error": "Account invitations are temporarily unavailable.",
        }), 503

    try:
        supabase = create_client(supabase_url, secret_key)
        response = supabase.auth.admin.invite_user_by_email(email)
        invited_user = response.user

        if not invited_user or not invited_user.id:
            raise RuntimeError("Supabase returned no user ID.")

    except Exception:
        current_app.logger.exception("Supabase user invitation failed.")
        return jsonify({
            "error": "The invitation could not be sent. Please verify the email and try again.",
        }), 502

    profile = UserProfile(
        supabase_user_id=invited_user.id,
        full_name=full_name,
        email=email,
        role="receptionist",
        is_active=True,
    )

    try:
        db.session.add(profile)
        db.session.flush()

        record_audit(
            actor_id=g.current_user.supabase_user_id,
            action="user.created",
            entity_type="user_profile",
            entity_id=profile.id,
            after_data={
                "full_name": full_name,
                "email": email,
                "role": "receptionist",
            },
        )

        db.session.commit()

    except (IntegrityError, Exception):
        db.session.rollback()

        try:
            supabase.auth.admin.delete_user(invited_user.id)
        except Exception:
            current_app.logger.exception(
                "Failed to clean up an invited Supabase user."
            )

        current_app.logger.exception("Failed to save the invited user profile.")

        return jsonify({
            "error": "The account could not be saved. Please try again.",
        }), 500

    return jsonify({
        "message": "Receptionist invitation sent successfully.",
        "user": serialize_user(profile),
    }), 201
