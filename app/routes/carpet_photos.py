from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import IntegrityError

from app.auth.decorators import require_role
from app.extensions import db
from app.models import CarpetItem, CarpetPhoto
from app.models.core import generate_uuid
from app.services.audit import record_audit
from app.services.carpet_storage import (
    MAX_PHOTO_SIZE,
    CarpetStorageError,
    create_carpet_photo_url,
    delete_carpet_photo,
    upload_carpet_photo,
)


carpet_photos_bp = Blueprint("carpet_photos", __name__)

ALLOWED_PHOTO_TYPES = {"before", "after", "other"}


def serialize_photo(photo):
    try:
        signed_url = create_carpet_photo_url(photo.storage_path)
    except CarpetStorageError:
        return None

    return {
        "id": photo.id,
        "carpet_item_id": photo.carpet_item_id,
        "photo_type": photo.photo_type,
        "original_filename": photo.original_filename,
        "url": signed_url,
        "created_at": (
            photo.created_at.isoformat()
            if photo.created_at else None
        ),
    }


@carpet_photos_bp.post("/carpet-items/<item_id>/photos")
@require_role("owner", "receptionist")
def upload_photo(item_id):
    item = db.session.get(CarpetItem, item_id)

    if item is None:
        return jsonify({"error": "Carpet item not found."}), 404

    uploaded_file = request.files.get("file")

    if uploaded_file is None:
        return jsonify({"error": "An image file is required."}), 400

    photo_type = request.form.get("photo_type", "other").strip().lower()

    if photo_type not in ALLOWED_PHOTO_TYPES:
        return jsonify({
            "error": "Photo type must be before, after or other.",
        }), 400

    file_bytes = uploaded_file.stream.read(MAX_PHOTO_SIZE + 1)

    try:
        stored = upload_carpet_photo(
            item.id,
            file_bytes,
            uploaded_file.filename,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except CarpetStorageError:
        return jsonify({
            "error": "Photo storage is temporarily unavailable.",
        }), 502

    photo = CarpetPhoto(
        id=generate_uuid(),
        client_record_id=generate_uuid(),
        carpet_item_id=item.id,
        storage_path=stored["storage_path"],
        photo_type=photo_type,
        original_filename=stored["original_filename"],
        uploaded_by=g.current_user.supabase_user_id,
    )

    try:
        db.session.add(photo)
        db.session.flush()

        record_audit(
            actor_id=g.current_user.supabase_user_id,
            action="carpet_photo.uploaded",
            entity_type="carpet_photo",
            entity_id=photo.id,
            after_data={
                "carpet_item_id": item.id,
                "photo_type": photo.photo_type,
                "original_filename": photo.original_filename,
            },
        )

        db.session.commit()

    except IntegrityError:
        db.session.rollback()
        try:
            delete_carpet_photo(stored["storage_path"])
        except CarpetStorageError:
            pass

        return jsonify({
            "error": "The photo record could not be saved.",
        }), 409

    except Exception:
        db.session.rollback()
        try:
            delete_carpet_photo(stored["storage_path"])
        except CarpetStorageError:
            pass

        return jsonify({
            "error": "The photo could not be saved.",
        }), 500

    try:
        photo_data = serialize_photo(photo)
    except Exception:
        photo_data = None

    if photo_data is None:
        return jsonify({
            "message": "Photo uploaded, but its temporary link could not be generated.",
            "photo_id": photo.id,
        }), 201

    return jsonify({
        "message": "Photo uploaded successfully.",
        "photo": photo_data,
    }), 201


@carpet_photos_bp.get("/carpet-items/<item_id>/photos")
@require_role("owner", "receptionist")
def list_photos(item_id):
    item = db.session.get(CarpetItem, item_id)

    if item is None:
        return jsonify({"error": "Carpet item not found."}), 404

    photos = db.session.execute(
        db.select(CarpetPhoto)
        .where(CarpetPhoto.carpet_item_id == item.id)
        .order_by(CarpetPhoto.created_at.asc(), CarpetPhoto.id.asc())
    ).scalars().all()

    serialized = []

    for photo in photos:
        photo_data = serialize_photo(photo)

        if photo_data is None:
            return jsonify({
                "error": "A photo link could not be generated. Please retry.",
            }), 502

        serialized.append(photo_data)

    return jsonify({"photos": serialized}), 200
