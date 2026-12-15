import logging
import io
from typing import Optional, Tuple
from django.utils import timezone
from api.models import User, Video, WebcamRecording
from api.services.storage_service import StorageService
from api.services.notification_service import NotificationService

logger = logging.getLogger(__name__)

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

    @staticmethod
    def mark_upload_complete(recording_id: int, user: User, video_id: int) -> Optional[WebcamRecording]:
        """Marks a webcam recording's blob upload as completed (sets upload_status)."""
        from django.db import transaction

        try:
            with transaction.atomic():
                recording = (
                    WebcamRecording.objects.select_for_update()
                    .get(id=recording_id, recorder=user, video_id=video_id)
                )
                recording.upload_status = "completed"
                recording.upload_completed_at = timezone.now()
                if not recording.points_awarded:
                    from api.services import PointsService
                    PointsService.award_points_for_webcam_upload(user)
                    recording.points_awarded = True
                recording.save(update_fields=["upload_status", "upload_completed_at", "points_awarded"])
        except WebcamRecording.DoesNotExist:
            return None

        NotificationService.create_notification(
            recipient=user,
            notification_type="webcam_upload_complete",
            title="Recording uploaded successfully",
            message=f"Your webcam recording for \"{recording.video.title}\" has been uploaded and will be analyzed.",
            data={"recording_id": recording_id, "video_id": recording.video_id},
        )

        return recording
