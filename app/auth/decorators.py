from functools import wraps

from flask import g, jsonify, request

from app.auth.supabase_jwt import (
    SupabaseTokenError,
    verify_supabase_token,
)
from app.extensions import db
from app.models import UserProfile


def require_auth(view_function):
    @wraps(view_function)
    def wrapped(*args, **kwargs):
        authorization = request.headers.get("Authorization", "")
        parts = authorization.split()

        if len(parts) != 2 or parts[0].lower() != "bearer":
            return jsonify({
                "error": "Authentication required.",
            }), 401

        token = parts[1]

        try:
            claims = verify_supabase_token(token)
        except SupabaseTokenError:
            return jsonify({
                "error": "Invalid or expired access token.",
            }), 401

        supabase_user_id = claims.get("sub")

        if not supabase_user_id:
            return jsonify({
                "error": "Invalid access token identity.",
            }), 401

        profile = db.session.execute(
            db.select(UserProfile).where(
                UserProfile.supabase_user_id == supabase_user_id
            )
        ).scalar_one_or_none()

        if profile is None or not profile.is_active:
            return jsonify({
                "error": "Your account is not authorized to access this system.",
            }), 403

        g.current_user = profile
        g.supabase_claims = claims

        return view_function(*args, **kwargs)

    return wrapped


def require_role(*allowed_roles):
    def decorator(view_function):
        @wraps(view_function)
        @require_auth
        def wrapped(*args, **kwargs):
            if g.current_user.role not in allowed_roles:
                return jsonify({
                    "error": "You do not have permission to perform this action.",
                }), 403

            return view_function(*args, **kwargs)

        return wrapped

    return decorator
