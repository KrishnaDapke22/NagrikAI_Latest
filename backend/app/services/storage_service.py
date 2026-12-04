import mimetypes
import os
import tempfile
from contextlib import contextmanager
from typing import Iterator, Optional, Tuple

from botocore.config import Config

UPLOAD_DIR = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)


class StorageService:
    """
    Stores and retrieves uploaded civic evidence and YOLO annotated previews.
    Uses Antideploy/S3 private object storage when AWS/BUCKET env vars are configured,
    and falls back to local disk for offline development/tests.
    """

    def __init__(self) -> None:
        self._client = None

    @property
    def bucket_name(self) -> str:
        return (
            os.getenv("BUCKET_NAME")
            or os.getenv("S3_BUCKET")
            or os.getenv("AWS_S3_BUCKET")
            or os.getenv("STORAGE_BUCKET")
            or ""
        ).strip()

    @property
    def is_s3_enabled(self) -> bool:
        return bool(self.bucket_name and os.getenv("AWS_ACCESS_KEY_ID") and os.getenv("AWS_SECRET_ACCESS_KEY"))

    def _get_s3_client(self):
        if self._client is None:
            import boto3

            endpoint = os.getenv("AWS_ENDPOINT_URL_S3") or os.getenv("S3_ENDPOINT") or None
            region = os.getenv("AWS_REGION") or os.getenv("S3_REGION") or "us-east-1"
            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint,
                region_name=region,
                aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
                aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
                config=Config(s3={"addressing_style": "path"}),
            )
        return self._client

    def _safe_local_path(self, filename: str) -> str:
        clean = os.path.basename(filename.strip())
        if not clean or clean in (".", ".."):
            raise ValueError("Invalid filename.")
        abs_path = os.path.realpath(os.path.join(UPLOAD_DIR, clean))
        if not abs_path.startswith(UPLOAD_DIR + os.sep):
            raise ValueError("Invalid upload path.")
        return abs_path

    def extract_key(self, url_or_key: str) -> str:
        clean = (url_or_key or "").strip().lstrip("/")
        if clean.startswith("uploads/"):
            clean = clean[len("uploads/"):]
        if not clean or "/" in clean or "\\" in clean or ".." in clean:
            raise ValueError("Invalid upload path.")
        return clean

    def save_bytes(self, filename: str, data: bytes, content_type: Optional[str] = None) -> str:
        key = self.extract_key(filename)
        ctype = content_type or mimetypes.guess_type(key)[0] or "application/octet-stream"
        if self.is_s3_enabled:
            client = self._get_s3_client()
            client.put_object(Bucket=self.bucket_name, Key=key, Body=data, ContentType=ctype)
        else:
            dest = self._safe_local_path(key)
            with open(dest, "wb") as f:
                f.write(data)
        return f"/uploads/{key}"

    def exists(self, url_or_key: str) -> bool:
        key = self.extract_key(url_or_key)
        local_path = os.path.realpath(os.path.join(UPLOAD_DIR, key))
        if os.path.exists(local_path):
            return True
        if self.is_s3_enabled:
            try:
                self._get_s3_client().head_object(Bucket=self.bucket_name, Key=key)
                return True
            except Exception:
                return False
        return False

    def get_bytes(self, url_or_key: str) -> Optional[Tuple[bytes, str]]:
        key = self.extract_key(url_or_key)
        local_path = os.path.realpath(os.path.join(UPLOAD_DIR, key))
        if local_path.startswith(UPLOAD_DIR + os.sep) and os.path.exists(local_path):
            with open(local_path, "rb") as f:
                data = f.read()
            ctype = mimetypes.guess_type(key)[0] or "application/octet-stream"
            return data, ctype

        if self.is_s3_enabled:
            try:
                obj = self._get_s3_client().get_object(Bucket=self.bucket_name, Key=key)
                data = obj["Body"].read()
                ctype = obj.get("ContentType") or mimetypes.guess_type(key)[0] or "application/octet-stream"
                return data, ctype
            except Exception:
                return None
        return None

    @contextmanager
    def local_readable_path(self, url_or_key: str) -> Iterator[Optional[str]]:
        key = self.extract_key(url_or_key)
        local_path = os.path.realpath(os.path.join(UPLOAD_DIR, key))
        if local_path.startswith(UPLOAD_DIR + os.sep) and os.path.exists(local_path):
            yield local_path
            return

        fetched = self.get_bytes(key)
        if not fetched:
            yield None
            return

        data, _ = fetched
        suffix = os.path.splitext(key)[1] or ".bin"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        try:
            tmp.write(data)
            tmp.close()
            yield tmp.name
        finally:
            if os.path.exists(tmp.name):
                try:
                    os.remove(tmp.name)
                except OSError:
                    pass


storage_service = StorageService()
