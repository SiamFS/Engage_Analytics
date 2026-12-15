import logging
import os
import tempfile
import uuid
from functools import lru_cache, wraps
from typing import Dict, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.cache import cache

from api.services.cache_service import make_cache_key

logger = logging.getLogger(__name__)

VIEW_URL_REUSE_SECONDS = 3600

Result = Tuple[int, Dict]


def error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def storage_errors_to_503(func):
    @wraps(func)
    def wrapper(*args, **kwargs) -> Result:
        try:
            return func(*args, **kwargs)
        except ClientError as exc:
            logger.error("Storage refused %s: %s", func.__name__, error_code(exc))
            if error_code(exc) in ("AccessDenied", "403"):
                return 503, {
                    "error": "Storage refused the upload. The storage limit may have been reached."
                }
            return 503, {"error": "Storage is temporarily unavailable. Please try again."}
        except (BotoCoreError, RuntimeError) as exc:
            logger.error("Storage failed during %s: %s", func.__name__, type(exc).__name__)
            return 503, {"error": "Storage is temporarily unavailable. Please try again."}

    return wrapper


@lru_cache(maxsize=4)
def _build_client(endpoint_url: str, key_id: str, application_key: str, region: str):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=key_id,
        aws_secret_access_key=application_key,
        region_name=region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


class StorageService:
    """S3-compatible object storage (Backblaze B2) with presigned upload/view URLs."""

    @staticmethod
    def get_storage_credentials():
        return {
            "endpoint_url": settings.B2_ENDPOINT_URL,
            "key_id": settings.B2_KEY_ID,
            "application_key": settings.B2_APPLICATION_KEY,
            "video_bucket": settings.B2_VIDEO_BUCKET,
            "thumbnail_bucket": settings.B2_THUMBNAIL_BUCKET,
            "emotion_bucket": settings.B2_WEBCAM_BUCKET,
        }

    @staticmethod
    def _region_from_endpoint(endpoint_url: str) -> str:
        host = urlparse(endpoint_url or "").hostname or ""
        parts = host.split(".")
        if len(parts) >= 2 and parts[0] == "s3":
            return parts[1]
        return "us-east-1"

    @classmethod
    def is_configured(cls) -> bool:
        return all(cls.get_storage_credentials().values())

    @classmethod
    def get_client(cls):
        if not cls.is_configured():
            raise RuntimeError("Object storage is not configured")

        creds = cls.get_storage_credentials()
        return _build_client(
            creds["endpoint_url"],
            creds["key_id"],
            creds["application_key"],
            cls._region_from_endpoint(creds["endpoint_url"]),
        )

    @classmethod
    def generate_presigned_url(
        cls, bucket: str, key: str, method: str, expiry_hours: float
    ) -> str:
        client_method = "put_object" if method == "PUT" else "get_object"
        return cls.get_client().generate_presigned_url(
            client_method,
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=int(expiry_hours * 3600),
        )

    @staticmethod
    def unique_key(filename: str) -> str:
        name = filename.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        return f"{uuid.uuid4().hex}/{name or 'file'}"

    @classmethod
    def _url_pair(cls, bucket: str, key: str) -> Tuple[str, str]:
        upload_url = cls.generate_presigned_url(
            bucket, key, "PUT", settings.STORAGE_UPLOAD_EXPIRY_HOURS
        )
        return upload_url, f"{settings.B2_ENDPOINT_URL}/{bucket}/{quote(key)}"

    @classmethod
    def _view_url(cls, object_url: Optional[str], expiry_hours: float) -> Optional[str]:
        parsed = cls.parse_object_url(object_url)
        if not parsed or not cls.is_configured():
            return object_url
        return cls.generate_presigned_url(*parsed, "GET", expiry_hours)

    @classmethod
    def video_view_url(cls, object_url: Optional[str]) -> Optional[str]:
        if not cls.parse_object_url(object_url):
            return object_url
        cache_key = make_cache_key("view-url", object_url.split("?")[0])
        return cache.get_or_set(
            cache_key,
            lambda: cls._view_url(object_url, settings.VIDEO_VIEW_EXPIRY_HOURS),
            VIEW_URL_REUSE_SECONDS,
        )

    @classmethod
    def recording_view_url(cls, object_url: Optional[str]) -> Optional[str]:
        return cls._view_url(object_url, settings.RECORDING_VIEW_EXPIRY_HOURS)

    @classmethod
    def get_video_urls(cls, filename):
        return cls._url_pair(cls.get_storage_credentials()["video_bucket"], filename)

    @classmethod
    def get_thumbnail_urls(cls, filename):
        return cls._url_pair(
            cls.get_storage_credentials()["thumbnail_bucket"], f"thumb_{filename}"
        )

    @classmethod
    def get_emotion_urls(cls, filename):
        return cls._url_pair(cls.get_storage_credentials()["emotion_bucket"], filename)

    @classmethod
    def upload_bytes_to_presigned_url(
        cls, upload_url: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> bool:
        import requests

        try:
            resp = requests.put(
                upload_url,
                data=data,
                headers={"Content-Type": content_type},
                timeout=120,
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.error(f"Failed to upload bytes to presigned URL: {exc}", exc_info=True)
            return False

    @staticmethod
    def parse_object_url(object_url: str) -> Optional[Tuple[str, str]]:
        if not object_url or not settings.B2_ENDPOINT_URL:
            return None
        parsed = urlparse(object_url)
        if parsed.hostname != urlparse(settings.B2_ENDPOINT_URL).hostname:
            return None
        parts = [p for p in parsed.path.lstrip("/").split("/") if p]
        if len(parts) < 2:
            return None
        return parts[0], unquote("/".join(parts[1:]))

    @classmethod
    def object_size(cls, object_url: Optional[str]) -> Optional[int]:
        parsed = cls.parse_object_url(object_url)
        if not parsed:
            raise RuntimeError("File is not in the configured storage")
        try:
            head = cls.get_client().head_object(Bucket=parsed[0], Key=parsed[1])
        except ClientError as exc:
            if error_code(exc) in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return head["ContentLength"]

    @classmethod
    def delete_blob_from_url(cls, blob_url: str) -> bool:
        parsed = cls.parse_object_url(blob_url)
        if not parsed or not cls.is_configured():
            return False
        bucket, key = parsed
        try:
            cls.get_client().delete_object(Bucket=bucket, Key=key)
            logger.info(f"Deleted object {bucket}/{key}")
            return True
        except Exception as exc:
            logger.warning(f"Failed to delete object {bucket}/{key}: {exc}")
            return False

    @classmethod
    def download_blob_to_tempfile(cls, blob_url: str) -> Optional[str]:
        """Stream object content to a temp file. Caller must clean up the file."""
        parsed = cls.parse_object_url(blob_url)
        if not parsed or not cls.is_configured():
            return None
        bucket, key = parsed

        tmp = tempfile.NamedTemporaryFile(suffix=".webm", delete=False)
        try:
            body = cls.get_client().get_object(Bucket=bucket, Key=key)["Body"]
            for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                tmp.write(chunk)
            tmp.flush()
            tmp.close()
            return tmp.name
        except Exception as exc:
            logger.error(f"Failed to stream object to temp file: {exc}", exc_info=True)
            tmp.close()
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
            return None
