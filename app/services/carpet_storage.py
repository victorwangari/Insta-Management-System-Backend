import uuid

from flask import current_app
from supabase import create_client
from werkzeug.utils import secure_filename


MAX_PHOTO_SIZE = 10 * 1024 * 1024
SIGNED_URL_EXPIRY_SECONDS = 300

IMAGE_SIGNATURES = {
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/webp": lambda data: (
        len(data) >= 12
        and data[:4] == b"RIFF"
        and data[8:12] == b"WEBP"
    ),
}

FILE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


class CarpetStorageError(Exception):
    """Raised when a carpet photo storage operation fails."""


def validate_image(file_bytes):
    if not isinstance(file_bytes, bytes) or not file_bytes:
        raise ValueError("An image file is required.")

    if len(file_bytes) > MAX_PHOTO_SIZE:
        raise ValueError("Image must not exceed 10 MB.")

    for mime_type, signature_check in IMAGE_SIGNATURES.items():
        if signature_check(file_bytes):
            return mime_type

    raise ValueError(
        "Only valid JPEG, PNG and WebP images are accepted."
    )


def get_storage_bucket():
    url = current_app.config.get("SUPABASE_URL")
    secret_key = current_app.config.get("SUPABASE_SECRET_KEY")
    bucket_name = current_app.config.get("SUPABASE_STORAGE_BUCKET")

    if not url or not secret_key or not bucket_name:
        raise CarpetStorageError(
            "Photo storage is not configured."
        )

    try:
        client = create_client(url, secret_key)
        return client.storage.from_(bucket_name)
    except Exception as exc:
        raise CarpetStorageError(
            "Could not initialize photo storage."
        ) from exc


def upload_carpet_photo(carpet_item_id, file_bytes, original_filename):
    mime_type = validate_image(file_bytes)

    safe_filename = secure_filename(
        original_filename or "carpet-photo"
    )[:200]

    extension = FILE_EXTENSIONS[mime_type]
    storage_path = (
        f"{carpet_item_id}/{uuid.uuid4().hex}.{extension}"
    )

    bucket = get_storage_bucket()

    try:
        bucket.upload(
            storage_path,
            file_bytes,
            {
                "content-type": mime_type,
                "cache-control": "3600",
                "upsert": "false",
            },
        )
    except Exception as exc:
        raise CarpetStorageError(
            "Could not upload the carpet photo."
        ) from exc

    return {
        "storage_path": storage_path,
        "original_filename": safe_filename,
        "mime_type": mime_type,
    }


def create_carpet_photo_url(storage_path):
    bucket = get_storage_bucket()

    try:
        result = bucket.create_signed_url(
            storage_path,
            SIGNED_URL_EXPIRY_SECONDS,
        )

        if isinstance(result, dict):
            signed_url = (
                result.get("signedURL")
                or result.get("signedUrl")
            )
        else:
            signed_url = (
                getattr(result, "signedURL", None)
                or getattr(result, "signedUrl", None)
            )

        if not signed_url:
            raise ValueError("Signed URL missing from response.")

        return signed_url

    except Exception as exc:
        raise CarpetStorageError(
            "Could not generate a temporary photo link."
        ) from exc


def delete_carpet_photo(storage_path):
    bucket = get_storage_bucket()

    try:
        bucket.remove([storage_path])
    except Exception as exc:
        raise CarpetStorageError(
            "Could not remove the uploaded photo."
        ) from exc
