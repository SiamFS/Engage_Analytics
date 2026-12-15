import logging
import os
import tempfile
from typing import Optional, Tuple
from urllib.parse import unquote, urlparse

from django.conf import settings

logger = logging.getLogger(__name__)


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
        import boto3
        from botocore.config import Config

        if not cls.is_configured():
            raise RuntimeError("Object storage is not configured")

        creds = cls.get_storage_credentials()
        return boto3.client(
            "s3",
            endpoint_url=creds["endpoint_url"],
            aws_access_key_id=creds["key_id"],
            aws_secret_access_key=creds["application_key"],
            region_name=cls._region_from_endpoint(creds["endpoint_url"]),
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    @classmethod
    def generate_presigned_url(
        cls, bucket: str, key: str, method: str, expiry_hours: int
    ) -> str:
        client_method = "put_object" if method == "PUT" else "get_object"
        return cls.get_client().generate_presigned_url(
            client_method,
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=int(expiry_hours * 3600),
        )

    @classmethod
    def _url_pair(cls, bucket: str, key: str) -> Tuple[str, str]:
        upload_url = cls.generate_presigned_url(
            bucket, key, "PUT", settings.STORAGE_UPLOAD_EXPIRY_HOURS
        )
        view_url = cls.generate_presigned_url(
            bucket, key, "GET", settings.STORAGE_VIEW_EXPIRY_HOURS
        )
        return upload_url, view_url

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
    def download_blob_from_url(cls, blob_url: str) -> Optional[bytes]:
        """Download object bytes using the account key (the stored view URL may be expired)."""
        parsed = cls.parse_object_url(blob_url)
        if not parsed or not cls.is_configured():
            return None
        bucket, key = parsed
        client = cls.get_client()
        head = client.head_object(Bucket=bucket, Key=key)
        if head.get("ContentLength", 0) == 0:
            return None
        return client.get_object(Bucket=bucket, Key=key)["Body"].read()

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
