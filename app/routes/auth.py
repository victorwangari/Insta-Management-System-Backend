from flask import Blueprint, g, jsonify

from app.auth.decorators import require_auth


auth_bp = Blueprint("auth", __name__)


@auth_bp.get("/auth/me")
@require_auth
def get_current_user():
    user = g.current_user

    return jsonify({
        "id": user.id,
        "supabase_user_id": user.supabase_user_id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
    }), 200
