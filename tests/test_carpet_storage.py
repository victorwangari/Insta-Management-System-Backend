import pytest

from app import create_app
from app.services import carpet_storage


@pytest.fixture
def app():
    application = create_app("testing")
    application.config.update(
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_SECRET_KEY="test-secret",
        SUPABASE_STORAGE_BUCKET="carpet-photos",
    )
    return application


class FakeBucket:
    def __init__(self):
        self.upload_calls = []
        self.remove_calls = []
        self.signed_url_calls = []

    def upload(self, path, file_bytes, options):
        self.upload_calls.append((path, file_bytes, options))
        return {"path": path}

    def remove(self, paths):
        self.remove_calls.append(paths)
        return []

    def create_signed_url(self, path, expires_in):
        self.signed_url_calls.append((path, expires_in))
        return {"signedURL": "https://example.com/signed-photo"}


class FakeStorage:
    def __init__(self, bucket):
        self.bucket = bucket

    def from_(self, bucket_name):
        assert bucket_name == "carpet-photos"
        return self.bucket


class FakeClient:
    def __init__(self, bucket):
        self.storage = FakeStorage(bucket)


@pytest.fixture
def fake_bucket(monkeypatch):
    bucket = FakeBucket()

    monkeypatch.setattr(
        carpet_storage,
        "create_client",
        lambda url, key: FakeClient(bucket),
    )

    return bucket


def test_validate_supported_image_signatures():
    assert carpet_storage.validate_image(
        b"\xff\xd8\xff" + b"jpeg-data"
    ) == "image/jpeg"

    assert carpet_storage.validate_image(
        b"\x89PNG\r\n\x1a\n" + b"png-data"
    ) == "image/png"

    assert carpet_storage.validate_image(
        b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"webp-data"
    ) == "image/webp"


@pytest.mark.parametrize(
    "file_bytes",
    [
        b"",
        b"not-an-image",
        b"<html>not an image</html>",
    ],
)
def test_rejects_invalid_images(file_bytes):
    with pytest.raises(ValueError):
        carpet_storage.validate_image(file_bytes)


def test_rejects_images_over_10mb():
    with pytest.raises(ValueError, match="10 MB"):
        carpet_storage.validate_image(
            b"\xff\xd8\xff" + b"x" * carpet_storage.MAX_PHOTO_SIZE
        )


def test_uploads_image_to_private_bucket(app, fake_bucket):
    with app.app_context():
        result = carpet_storage.upload_carpet_photo(
            "carpet-item-123",
            b"\xff\xd8\xff" + b"jpeg-data",
            "../../customer carpet.jpg",
        )

    assert result["storage_path"].startswith("carpet-item-123/")
    assert result["storage_path"].endswith(".jpg")
    assert result["mime_type"] == "image/jpeg"
    assert result["original_filename"] == "customer_carpet.jpg"

    assert len(fake_bucket.upload_calls) == 1

    path, file_bytes, options = fake_bucket.upload_calls[0]

    assert path == result["storage_path"]
    assert file_bytes.startswith(b"\xff\xd8\xff")
    assert options["content-type"] == "image/jpeg"
    assert options["upsert"] == "false"


def test_generates_temporary_signed_url(app, fake_bucket):
    with app.app_context():
        url = carpet_storage.create_carpet_photo_url(
            "carpet-item-123/photo.jpg"
        )

    assert url == "https://example.com/signed-photo"
    assert fake_bucket.signed_url_calls == [
        ("carpet-item-123/photo.jpg", 300)
    ]


def test_removes_uploaded_object(app, fake_bucket):
    with app.app_context():
        carpet_storage.delete_carpet_photo(
            "carpet-item-123/photo.jpg"
        )

    assert fake_bucket.remove_calls == [
        ["carpet-item-123/photo.jpg"]
    ]


def test_storage_requires_configuration(app):
    app.config["SUPABASE_SECRET_KEY"] = ""

    with app.app_context():
        with pytest.raises(
            carpet_storage.CarpetStorageError,
            match="not configured",
        ):
            carpet_storage.get_storage_bucket()
