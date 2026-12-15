import logging
from functools import wraps
from typing import Dict, List, Optional, Tuple

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404

from api.models import Video
from api.services.cache_service import CacheService
from api.services.storage_service import StorageService

logger = logging.getLogger(__name__)

PART_SIZE = 10 * 1024 * 1024
MAX_VIDEO_SIZE = 100 * 1024 * 1024
MAX_PARTS_PER_REQUEST = 10
ALLOWED_VIDEO_TYPES = ("video/mp4", "video/webm")

Result = Tuple[int, Dict]


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _storage_errors_to_503(func):
    @wraps(func)
    def wrapper(*args, **kwargs) -> Result:
        try:
            return func(*args, **kwargs)
        except ClientError as exc:
            logger.error("Storage refused %s: %s", func.__name__, _error_code(exc))
            if _error_code(exc) in ("AccessDenied", "403"):
                return 503, {
                    "error": "Storage refused the upload. The storage limit may have been reached."
                }
            return 503, {"error": "Storage is temporarily unavailable. Please try again."}
        except (BotoCoreError, RuntimeError) as exc:
            logger.error("Storage failed during %s: %s", func.__name__, type(exc).__name__)
            return 503, {"error": "Storage is temporarily unavailable. Please try again."}

    return wrapper


class MultipartUploadService:
    """Uploads large videos in numbered parts that the browser sends straight to storage."""

    @staticmethod
    def _locked(video_id: int) -> Video:
        return get_object_or_404(Video.objects.select_for_update(), id=video_id)

    @staticmethod
    def _target(video: Video) -> Dict[str, str]:
        parsed = StorageService.parse_object_url(video.video_url)
        if not parsed:
            raise RuntimeError("Video is not in the configured storage")
        return {"Bucket": parsed[0], "Key": parsed[1]}

    @staticmethod
    def _part_sizes(total: int) -> Dict[int, int]:
        count = -(-total // PART_SIZE)
        return {
            number: min(PART_SIZE, total - (number - 1) * PART_SIZE)
            for number in range(1, count + 1)
        }

    @staticmethod
    def _save_session(video: Video, upload_id: str, size: Optional[int]) -> None:
        video.multipart_upload_id = upload_id
        video.upload_size = size
        video.save(update_fields=["multipart_upload_id", "upload_size"])

    @classmethod
    def _abort_parts(cls, video: Video) -> None:
        if not video.multipart_upload_id:
            return
        try:
            StorageService.get_client().abort_multipart_upload(
                **cls._target(video), UploadId=video.multipart_upload_id
            )
        except ClientError as exc:
            if _error_code(exc) != "NoSuchUpload":
                raise

    @classmethod
    def _object_size(cls, video: Video) -> Optional[int]:
        try:
            head = StorageService.get_client().head_object(**cls._target(video))
        except ClientError as exc:
            if _error_code(exc) in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return head["ContentLength"]

    @classmethod
    @_storage_errors_to_503
    @transaction.atomic
    def start(cls, video_id: int, size: int, content_type: str) -> Result:
        video = cls._locked(video_id)
        if video.upload_status == "completed":
            return 409, {"error": "This video has already been uploaded."}
        cls._abort_parts(video)
        created = StorageService.get_client().create_multipart_upload(
            **cls._target(video), ContentType=content_type
        )
        cls._save_session(video, created["UploadId"], size)
        return 200, {"part_size": PART_SIZE, "part_count": len(cls._part_sizes(size))}

    @classmethod
    @_storage_errors_to_503
    def part_urls(cls, video: Video, numbers: List[int]) -> Result:
        if not video.multipart_upload_id:
            return 409, {"error": "The upload has not been started.", "restart": True}
        sizes = cls._part_sizes(video.upload_size)
        if any(number not in sizes for number in numbers):
            return 400, {"error": f"Part numbers must be between 1 and {len(sizes)}."}
        client = StorageService.get_client()
        target = cls._target(video)
        return 200, {
            "urls": {
                str(number): client.generate_presigned_url(
                    "upload_part",
                    Params={
                        **target,
                        "UploadId": video.multipart_upload_id,
                        "PartNumber": number,
                        "ContentLength": sizes[number],
                    },
                    ExpiresIn=int(settings.STORAGE_UPLOAD_EXPIRY_HOURS * 3600),
                )
                for number in numbers
            }
        }

    @classmethod
    def _join_parts(cls, video: Video) -> List[int]:
        client = StorageService.get_client()
        session = {**cls._target(video), "UploadId": video.multipart_upload_id}
        sizes = cls._part_sizes(video.upload_size)
        received = {part["PartNumber"]: part for part in client.list_parts(**session).get("Parts", [])}
        missing = [n for n, size in sizes.items() if received.get(n, {}).get("Size") != size]
        if missing:
            return missing
        client.complete_multipart_upload(
            **session,
            MultipartUpload={
                "Parts": [{"PartNumber": n, "ETag": received[n]["ETag"]} for n in sizes]
            },
        )
        return []

    @classmethod
    @_storage_errors_to_503
    def complete(cls, video_id: int) -> Result:
        with transaction.atomic():
            result = cls._complete_locked(cls._locked(video_id))
        if result[0] == 200:
            CacheService.invalidate_video_lists()
        return result

    @classmethod
    def _complete_locked(cls, video: Video) -> Result:
        done = 200, {"status": "completed"}
        if video.upload_status == "completed":
            return done

        if video.multipart_upload_id:
            try:
                missing = cls._join_parts(video)
            except ClientError as exc:
                if _error_code(exc) != "NoSuchUpload":
                    raise
                missing = []
            if missing:
                return 409, {"error": "Some parts have not arrived yet.", "missing": missing}

        size = cls._object_size(video)
        if not size or (video.upload_size and size != video.upload_size):
            cls._save_session(video, "", video.upload_size)
            return 409, {"error": "The video file did not arrive. Please upload it again.", "restart": True}
        if size > MAX_VIDEO_SIZE:
            return 400, {"error": "The video is larger than 100 MB."}

        video.upload_status = "completed"
        video.multipart_upload_id = ""
        video.upload_size = size
        video.save(update_fields=["upload_status", "multipart_upload_id", "upload_size"])
        return done

    @classmethod
    @_storage_errors_to_503
    @transaction.atomic
    def abort(cls, video_id: int) -> Result:
        video = cls._locked(video_id)
        if video.upload_status != "completed":
            cls._abort_parts(video)
            cls._save_session(video, "", None)
        return 204, {}

    @classmethod
    def abort_for_delete(cls, video: Video) -> None:
        try:
            cls._abort_parts(video)
        except (ClientError, BotoCoreError, RuntimeError) as exc:
            logger.warning("Could not abort the upload of video %s: %s", video.pk, type(exc).__name__)
