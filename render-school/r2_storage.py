"""Private Cloudflare R2 storage for school exam PDFs.

Required Render environment variables:
R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME.
Objects stay private; Flask authorizes access before issuing a short-lived URL.
"""
import os

def config_state():
    keys = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME")
    present = [bool(os.getenv(k, "").strip()) for k in keys]
    if not any(present):
        return "disabled"
    if not all(present):
        return "partial"
    return "ready"

def _client():
    if config_state() != "ready":
        raise RuntimeError("Cloudflare R2 is not fully configured")
    import boto3
    account = os.environ["R2_ACCOUNT_ID"].strip()
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(),
        region_name="auto",
    )

def _bucket():
    return os.environ["R2_BUCKET_NAME"].strip()

def put_object(key, body, content_type):
    _client().put_object(Bucket=_bucket(), Key=key, Body=body, ContentType=content_type)

def presigned_get_url(key, filename, inline=False, mime="application/pdf", expires=300):
    disposition = "inline" if inline else "attachment"
    safe_name = (filename or "de-thi.pdf").replace('"', "").replace("\\", "")
    params = {
        "Bucket": _bucket(),
        "Key": key,
        "ResponseContentType": mime,
        "ResponseContentDisposition": f'{disposition}; filename="{safe_name}"',
    }
    return _client().generate_presigned_url("get_object", Params=params, ExpiresIn=expires)

def delete_object(key):
    _client().delete_object(Bucket=_bucket(), Key=key)

def get_object_bytes(key):
    response = _client().get_object(Bucket=_bucket(), Key=key)
    try:
        return response["Body"].read()
    finally:
        response["Body"].close()
