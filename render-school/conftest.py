"""Isolated Google Drive adapter for tests; never calls a real Google account."""
import pytest
import server


@pytest.fixture(autouse=True)
def fake_google_drive(monkeypatch):
    objects = {}
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "test-drive-folder")
    monkeypatch.setattr(server, "drive_refresh_token", lambda: "test-refresh-token")
    monkeypatch.setattr(server, "drive_access_token", lambda: "test-access-token")

    def upload(access_token, name, mime, content, folder_id):
        assert access_token == "test-access-token"
        assert folder_id == "test-drive-folder"
        file_id = f"test-drive-file-{len(objects) + 1}"
        objects[file_id] = bytes(content)
        return {"id": file_id, "name": name}

    def download(access_token, file_id):
        assert access_token == "test-access-token"
        return objects[file_id]

    monkeypatch.setattr(server, "drive_upload_file", upload)
    monkeypatch.setattr(server, "drive_download_file", download)
    yield objects
