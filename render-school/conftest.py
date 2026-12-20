"""Isolated Google Drive adapter for tests; never calls a real Google account."""
import base64
import hashlib

import pytest
from cryptography.fernet import Fernet

import server


@pytest.fixture(autouse=True)
def fake_google_drive(monkeypatch, request):
    objects = {}
    folder_id = "test-drive-folder"
    refresh_token = "test-refresh-token"
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", folder_id)
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_SECRET", "test-secret")

    # The refresh token is stored exactly as production stores it, encrypted
    # with the test app's SECRET_KEY, in this isolated test database.
    # Only seed a token when this test actually creates the school app.
    if "app" in request.fixturenames:
        app = request.getfixturevalue("app")
        key = base64.urlsafe_b64encode(hashlib.sha256(app.config["SECRET_KEY"].encode()).digest())
        encrypted = Fernet(key).encrypt(refresh_token.encode()).decode()
        with app.extensions["school_engine"].begin() as db:
            db.execute(
                server.integrations.insert().values(
                    id="google_drive_refresh_token",
                    value=encrypted,
                    updated_at="2026-01-01T00:00:00Z",
                )
            )

    monkeypatch.setattr(server, "drive_refresh_access_token", lambda *_: "test-access-token")

    def upload(access_token, name, mime, content, parent_folder):
        assert access_token == "test-access-token"
        assert parent_folder == folder_id
        file_id = f"test-drive-file-{len(objects) + 1}"
        objects[file_id] = bytes(content)
        return {"id": file_id, "name": name}

    def download(access_token, file_id):
        assert access_token == "test-access-token"
        return objects[file_id]

    monkeypatch.setattr(server, "drive_upload_file", upload)
    monkeypatch.setattr(server, "drive_download_file", download)
    yield objects
