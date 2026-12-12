"""Google Drive OAuth and private file storage for the school portal.

Uses Drive API v3 with the least-privilege drive.file scope. Refresh tokens are
stored encrypted by the application in the school's own PostgreSQL database.
"""
import json
import urllib.parse
import urllib.request
import urllib.error
import uuid

TOKEN_URL = "https://oauth2.googleapis.com/token"
API_URL = "https://www.googleapis.com/drive/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"

class DriveError(Exception):
    pass

def _request(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            return response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        detail = exc.read(4096).decode("utf-8", "replace")
        raise DriveError("Google Drive request failed (%s): %s" % (exc.code, detail[:800])) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise DriveError("Cannot reach Google Drive: %s" % exc) from exc

def exchange_code(code, client_id, client_secret, redirect_uri):
    body = urllib.parse.urlencode({
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }).encode()
    raw, _ = _request(TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded"})
    return json.loads(raw.decode())

def refresh_access_token(refresh_token, client_id, client_secret):
    body = urllib.parse.urlencode({
        "refresh_token": refresh_token, "client_id": client_id,
        "client_secret": client_secret, "grant_type": "refresh_token",
    }).encode()
    raw, _ = _request(TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded"})
    return json.loads(raw.decode())["access_token"]

def upload_file(access_token, name, mime, content, folder_id=""):
    boundary = "schooldrive_" + uuid.uuid4().hex
    metadata = {"name": name}
    if folder_id:
        metadata["parents"] = [folder_id]
    body = (
        ("--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" % boundary).encode()
        + json.dumps(metadata, ensure_ascii=False).encode("utf-8")
        + ("\r\n--%s\r\nContent-Type: %s\r\n\r\n" % (boundary, mime)).encode()
        + content + ("\r\n--%s--" % boundary).encode()
    )
    url = UPLOAD_URL + "?uploadType=multipart&fields=id,name,mimeType,size,webViewLink"
    raw, _ = _request(url, body, {
        "Authorization": "Bearer " + access_token,
        "Content-Type": "multipart/related; boundary=" + boundary,
    })
    return json.loads(raw.decode())

def download_file(access_token, file_id):
    raw, _ = _request(API_URL + "/files/" + urllib.parse.quote(file_id, safe="") + "?alt=media",
                      headers={"Authorization": "Bearer " + access_token})
    return raw

def delete_file(access_token, file_id):
    _request(API_URL + "/files/" + urllib.parse.quote(file_id, safe=""),
             headers={"Authorization": "Bearer " + access_token}, method="DELETE")
