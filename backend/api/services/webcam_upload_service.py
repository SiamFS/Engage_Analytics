import logging
import io
import threading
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
    def generate_thumbnail(
        recording_id: int,
        video_bytes: Optional[bytes] = None,
        video_path: Optional[str] = None,
    ) -> bool:
        import cv2
        import tempfile
        import os
        from PIL import Image

        try:
            recording = WebcamRecording.objects.get(id=recording_id)
        except WebcamRecording.DoesNotExist:
            return False

        if recording.thumbnail_url:
            return True

        tmp_path = None
        cap = None
        try:
            source = video_path
            if not source:
                if video_bytes:
                    tmp = tempfile.NamedTemporaryFile(suffix=".webm", delete=False)
                    tmp_path = tmp.name
                    tmp.write(video_bytes)
                    tmp.flush()
                    tmp.close()
                    source = tmp_path
                else:
                    try:
                        video_bytes = StorageService.download_blob_from_url(recording.recording_url)
                    except Exception as exc:
                        logger.warning(f"Failed to download blob for thumbnail (recording {recording_id}): {exc}")
                        return False

                    if not video_bytes or len(video_bytes) == 0:
                        logger.warning(f"Recording {recording_id} blob is empty, cannot generate thumbnail")
                        return False

                    tmp = tempfile.NamedTemporaryFile(suffix=".webm", delete=False)
                    tmp_path = tmp.name
                    tmp.write(video_bytes)
                    tmp.flush()
                    tmp.close()
                    source = tmp_path

            cap = cv2.VideoCapture(source)
            if not cap.isOpened():
                logger.warning(f"OpenCV could not open recording {recording_id} for thumbnail")
                return False

            ret, frame = cap.read()
            cap.release()
            cap = None
            if not ret or frame is None:
                logger.warning(f"No frame could be read from recording {recording_id} for thumbnail")
                return False

            h, w = frame.shape[:2]
            if h == 0 or w == 0:
                return False

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(rgb)
            img.thumbnail((320, 180), Image.LANCZOS)

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            thumbnail_bytes = buf.getvalue()

            upload_url, view_url = StorageService.get_thumbnail_urls(
                f"recording_{recording.uuid}.jpg"
            )
            if not upload_url:
                logger.warning(f"Failed to get thumbnail presigned URLs for recording {recording_id}")
                return False

            ok = StorageService.upload_bytes_to_presigned_url(
                upload_url, thumbnail_bytes, "image/jpeg"
            )
            if not ok:
                logger.warning(f"Failed to upload thumbnail bytes to storage for recording {recording_id}")
                return False

            recording.thumbnail_url = view_url
            recording.save(update_fields=["thumbnail_url"])
            logger.info(f"Thumbnail generated successfully for recording {recording_id}")
            return True

        except Exception as exc:
            logger.error(f"Thumbnail generation failed for recording {recording_id}: {exc}", exc_info=True)
            return False
        finally:
            if cap is not None:
                cap.release()
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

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

        WebcamUploadService._trigger_thumbnail_async(recording_id)

        NotificationService.create_notification(
            recipient=user,
            notification_type="webcam_upload_complete",
            title="Recording uploaded successfully",
            message=f"Your webcam recording for \"{recording.video.title}\" has been uploaded and will be analyzed.",
            data={"recording_id": recording_id, "video_id": recording.video_id},
        )

        return recording

    @staticmethod
    def _generate_thumbnail_with_retry(recording_id: int) -> bool:
        import time

        for delay in [0.5, 1.0, 2.0, 4.0]:
            time.sleep(delay)
            if WebcamUploadService.generate_thumbnail(recording_id):
                return True
        return False

    @staticmethod
    def _trigger_thumbnail_async(recording_id: int) -> None:
        """Generate thumbnail in background thread so the API response isn't blocked."""
        def _run():
            from django.db import close_old_connections
            try:
                WebcamUploadService._generate_thumbnail_with_retry(recording_id)
            except Exception:
                logger.exception(f"Background thumbnail generation failed for recording {recording_id}")
            finally:
                close_old_connections()

        t = threading.Thread(target=_run, daemon=True)
        t.start()