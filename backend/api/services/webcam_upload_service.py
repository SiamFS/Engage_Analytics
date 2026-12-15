import logging
import io
from typing import Optional
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from api.models import SiteSettings, User, Video, WebcamRecording
from api.services.notification_service import NotificationService
from api.services.points_service import PointsService
from api.services.storage_service import Result, StorageService, storage_errors_to_503

logger = logging.getLogger(__name__)

MAX_RECORDING_SIZE = 200 * 1024 * 1024

class WebcamUploadService:
    """Service layer for handling webcam recording upload operations."""

    @staticmethod
    def prepare_webcam_upload(filename: str) -> tuple[str, str]:
        """
        Generates presigned URLs for webcam recording uploads and views.
        Returns: (upload_url, view_url)
        """
        try:
            upload_url, view_url = StorageService.get_emotion_urls(
                StorageService.unique_key(filename)
            )
            return upload_url, view_url
        except Exception as e:
            logger.error(
                f"Failed to generate presigned URLs for webcam recording: {str(e)}",
                exc_info=True,
            )
            return None, None

    @staticmethod
    def create_webcam_recording(
        video: Video, user: User, filename: str, view_url: str
    ) -> Optional[WebcamRecording]:
        """Creates the WebcamRecording database entry."""
        try:
            recording = WebcamRecording.objects.create(
                video=video,
                recorder=user,
                filename=filename,
                recording_url=view_url,
            )
            return recording
        except Exception as e:
            logger.error(
                f"Failed to create webcam recording entry: {str(e)}", exc_info=True
            )
            return None

    @staticmethod
    def generate_thumbnail(recording: WebcamRecording, video_path: str) -> bool:
        import cv2
        from PIL import Image

        if recording.thumbnail_url:
            return True

        cap = cv2.VideoCapture()
        try:
            cap.open(video_path)
            ok, frame = cap.read()
            if not ok or frame is None:
                return False

            image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            image.thumbnail((320, 180), Image.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=80)

            upload_url, view_url = StorageService.get_thumbnail_urls(f"recording_{recording.uuid}.jpg")
            if not StorageService.upload_bytes_to_presigned_url(
                upload_url, buffer.getvalue(), "image/jpeg"
            ):
                return False

            recording.thumbnail_url = view_url
            recording.save(update_fields=["thumbnail_url"])
            return True
        except Exception as exc:
            logger.error("Thumbnail generation failed for recording %s: %s", recording.id, type(exc).__name__)
            return False
        finally:
            cap.release()

    @classmethod
    @storage_errors_to_503
    def mark_upload_complete(
        cls, recording_id: int, user: User, video_id: int, time_map: Optional[list] = None
    ) -> Result:
        """Confirms the file is in storage, then completes the recording and pays once per ad."""
        recording = get_object_or_404(
            WebcamRecording.objects.select_related("video"),
            id=recording_id, recorder=user, video_id=video_id,
        )
        if recording.upload_status != "completed":
            size = StorageService.object_size(recording.recording_url)
            if not size:
                return 409, {"error": "The recording did not arrive. Please upload it again."}
            if size > MAX_RECORDING_SIZE:
                return 400, {"error": "The recording is too large."}

        points = cls._complete_once(recording, user, time_map or [])
        return 200, {"status": "completed", "upload_status": "completed", "points_awarded": points}

    @staticmethod
    @transaction.atomic
    def _complete_once(recording: WebcamRecording, user: User, time_map: list) -> int:
        User.objects.select_for_update().get(pk=user.pk)
        recordings = WebcamRecording.objects.filter(recorder=user, video=recording.video)
        is_paid = recordings.filter(points_awarded=True).exists()
        pays = not is_paid and recording.video.uploader_id != user.pk
        changed = recordings.filter(pk=recording.pk).exclude(upload_status="completed").update(
            upload_status="completed",
            upload_completed_at=timezone.now(),
            time_map=time_map,
            points_awarded=pays,
        )
        if not changed:
            return 0

        NotificationService.create_notification(
            recipient=user,
            notification_type="webcam_upload_complete",
            title="Recording uploaded successfully",
            message=f"Your webcam recording for \"{recording.video.title}\" has been uploaded and will be analyzed.",
            data={"recording_id": recording.pk, "video_id": recording.video_id},
        )
        points = SiteSettings.load().recording_points if pays else 0
        if points:
            PointsService.award_points_for_webcam_upload(user, points)
        return points
