import json
import unittest
from unittest.mock import patch

import google_drive_storage as drive


class GoogleDriveStorageTests(unittest.TestCase):
    @patch.object(drive, "_request")
    def test_refresh_access_token(self, request):
        request.return_value = (b'{"access_token":"fresh-token","expires_in":3600}', {})
        token = drive.refresh_access_token("refresh", "client", "secret")
        self.assertEqual(token, "fresh-token")
        self.assertIn("grant_type=refresh_token", request.call_args.args[1].decode())

    @patch.object(drive, "_request")
    def test_upload_sends_parent_folder_and_returns_id(self, request):
        request.return_value = (b'{"id":"drive-file-123","name":"exam.pdf"}', {})
        result = drive.upload_file("access", "exam.pdf", "application/pdf", b"%PDF-test", "folder-123")
        self.assertEqual(result["id"], "drive-file-123")
        body = request.call_args.args[1]
        self.assertIn(b'"parents": ["folder-123"]', body)
        self.assertIn(b"%PDF-test", body)

    @patch.object(drive, "_request")
    def test_download_escapes_file_id(self, request):
        request.return_value = (b"file-bytes", {})
        self.assertEqual(drive.download_file("access", "id/with space"), b"file-bytes")
        self.assertIn("id%2Fwith%20space", request.call_args.args[0])

    @patch.object(drive, "_request")
    def test_delete_uses_delete_method(self, request):
        request.return_value = (b"", {})
        drive.delete_file("access", "file-123")
        self.assertEqual(request.call_args.kwargs["method"], "DELETE")

    def test_upload_rejects_empty_content(self):
        with self.assertRaises(drive.DriveError):
            drive.upload_file("access", "empty.pdf", "application/pdf", b"")

    def test_invalid_json_response_is_safe_error(self):
        with self.assertRaises(drive.DriveError):
            drive._json_response(b"not-json", "test")


if __name__ == "__main__":
    unittest.main()
