from flask import Blueprint, jsonify

health_bp = Blueprint("health", __name__)


@health_bp.get("/health")
def health_check():
    return jsonify({
        "status": "ok",
        "service": "insta-carpet-management-api",
        "message": "Backend is running successfully."
    }), 200
