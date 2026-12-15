import logging
import os
from datetime import timedelta
from functools import lru_cache
from typing import Dict, Iterator, List, Optional, Tuple

from django.db import transaction
from django.utils import timezone

from api.models import (
    WebcamRecording,
    EmotionFrame,
    SiteSettings,
    VideoEmotionSummary,
    AnalysisRunLog,
    EMOTION_CLASSES,
    Video,
)
from api.services.webcam_upload_service import WebcamUploadService
from api.services.notification_service import NotificationService

logger = logging.getLogger(__name__)

MAX_FRAMES = 600
MAX_ATTEMPTS = 3
FACE_MARGIN = 0.2
FULL_RANGE, CLOSE_RANGE = 1, 0
FACE_MODELS = ((FULL_RANGE, 0.5), (CLOSE_RANGE, 0.75))
Box = Tuple[int, int, int, int]
CANONICAL = {e.lower(): e for e in EMOTION_CLASSES}


class EmotionAnalysisService:
    @classmethod
    def run(
        cls, trigger: str = "cron", video_id: int = None, run_log_id: int = None
    ) -> AnalysisRunLog:
        run_log = AnalysisRunLog.objects.filter(id=run_log_id).first() if run_log_id else None
        if run_log is None:
            run_log = AnalysisRunLog.objects.create(trigger=trigger, status="running", total=0)
        affected_videos = set()
        completed_count = 0
        failed_count = 0

        try:
            cls._load_model()
            candidates = cls._claim_recordings(trigger, video_id=video_id)

            run_log.total = len(candidates)
            run_log.save(update_fields=["total"])

            processed = 0
            for recording in candidates:
                try:
                    face_count = cls._process_recording(recording)
                    recording.analysis_status = "completed"
                    recording.analysis_error = None
                    recording.save(update_fields=["analysis_status", "analysis_error"])
                    affected_videos.add(recording.video_id)
                    completed_count += 1

                    cls._notify_viewer(recording, face_count)
                except Exception as exc:
                    logger.error(
                        f"Emotion analysis failed for recording {recording.id}: {exc}",
                        exc_info=True,
                    )
                    recording.analysis_status = "failed"
                    recording.analysis_error = str(exc)[:2000]
                    recording.save(update_fields=["analysis_status", "analysis_error"])
                    failed_count += 1
                processed += 1
                run_log.processed = processed
                run_log.save(update_fields=["processed"])

            for video_id in affected_videos:
                cls._aggregate_video(video_id)

            run_log.status = "done"
        except Exception as exc:
            logger.error(f"Emotion analysis run failed: {exc}", exc_info=True)
            run_log.status = "failed"
            run_log.error = str(exc)[:2000]
        finally:
            run_log.finished_at = timezone.now()
            run_log.save(update_fields=["status", "error", "finished_at"])

        NotificationService.notify_admins(
            notification_type="analysis_run_completed",
            title=f"Analysis run {run_log.status}",
            message=f"Emotion analysis run completed: {completed_count} succeeded, {failed_count} failed (trigger: {trigger}).",
            data={"run_log_id": run_log.id, "completed": completed_count, "failed": failed_count, "trigger": trigger},
        )

        return run_log

    @staticmethod
    def _notify_viewer(recording: WebcamRecording, face_count: int) -> None:
        title = "Your recording has been analyzed"
        message = f"Emotion analysis completed for your recording of \"{recording.video.title}\"."
        if face_count == 0:
            title = "We could not see your face"
            message = (
                f"Your recording of \"{recording.video.title}\" had no visible face. "
                "Next time, face the camera in good light."
            )
        NotificationService.create_notification(
            recipient=recording.recorder,
            notification_type="recording_analyzed",
            title=title,
            message=message,
            data={"recording_id": recording.id, "video_id": recording.video_id},
        )

    @classmethod
    def _claim_recordings(cls, trigger: str, video_id: int = None) -> List[WebcamRecording]:
        with transaction.atomic():
            uploaded = WebcamRecording.objects.filter(upload_status="completed")
            stale = timezone.now() - timedelta(minutes=60)
            orphaned = uploaded.filter(analysis_status="processing", analysis_started_at__lt=stale)
            orphaned.update(analysis_status="pending", analysis_started_at=None)

            waiting = uploaded.filter(analysis_status__in=["pending", "failed"])
            if trigger != "manual":
                waiting.filter(analysis_status="pending", analysis_attempts__gte=MAX_ATTEMPTS).update(
                    analysis_status="failed", analysis_error="Max retry attempts exceeded"
                )
                waiting = waiting.filter(analysis_attempts__lt=MAX_ATTEMPTS)
            if video_id is not None:
                waiting = waiting.filter(video_id=video_id)

            candidates = list(
                waiting.select_for_update(skip_locked=True, of=("self",)).select_related("video", "recorder")
            )
            now = timezone.now()
            for recording in candidates:
                recording.analysis_attempts += 1
                recording.analysis_status = "processing"
                recording.analysis_started_at = now
            WebcamRecording.objects.bulk_update(
                candidates,
                ["analysis_attempts", "analysis_status", "analysis_started_at"],
            )
        return candidates

    @classmethod
    def _process_recording(cls, recording: WebcamRecording) -> int:
        video_path = cls._download_recording(recording)
        if not video_path:
            raise ValueError("Recording blob is empty or missing")

        try:
            options = SiteSettings.load()
            faces = cls._extract_faces(video_path, options.frames_per_second, options.max_frames)
            frames = cls._build_frames(recording, faces)
            with transaction.atomic():
                EmotionFrame.objects.filter(recording=recording).delete()
                EmotionFrame.objects.bulk_create(frames, batch_size=100)
            WebcamUploadService.generate_thumbnail(recording, video_path)
            return len(frames)
        finally:
            try:
                os.unlink(video_path)
            except OSError:
                pass

    @classmethod
    def _build_frames(cls, recording: WebcamRecording, faces) -> List[EmotionFrame]:
        frames: Dict[float, EmotionFrame] = {}
        for recorded_at, face_image in faces:
            t_seconds = round(cls._ad_time(recording.time_map, recorded_at), 2)
            if t_seconds in frames:
                continue
            emotions = cls._normalize_emotions(cls._classify_face(face_image))
            dominant = max(emotions, key=emotions.get)
            frames[t_seconds] = EmotionFrame(
                recording=recording,
                video=recording.video,
                viewer=recording.recorder,
                t_seconds=t_seconds,
                dominant=dominant,
                confidence=emotions[dominant],
                **emotions,
            )
        return list(frames.values())

    @staticmethod
    def _ad_time(time_map: List[List[float]], recorded_at: float) -> float:
        ad_time = recorded_at
        for recorded, ad in time_map or []:
            if recorded > recorded_at:
                break
            ad_time = ad + (recorded_at - recorded)
        return max(0.0, ad_time)

    @classmethod
    def _download_recording(cls, recording: WebcamRecording) -> Optional[str]:
        from api.services.storage_service import StorageService

        return StorageService.download_blob_to_tempfile(recording.recording_url)

    @staticmethod
    def _read_frames(
        video_path: str, frame_rate: int, max_frames: int = MAX_FRAMES
    ) -> Iterator[Tuple[float, object]]:
        import cv2

        cap = cv2.VideoCapture(video_path)
        try:
            if not cap.isOpened():
                raise ValueError("Unable to open recording for decoding")

            reported_fps = cap.get(cv2.CAP_PROP_FPS) or 0
            fallback_fps = reported_fps if 0 < reported_fps <= 240 else 30
            index = 0
            kept = 0
            while kept < max_frames and cap.grab():
                position = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                seconds = position if position > 0 else index / fallback_fps
                index += 1
                if seconds * frame_rate < kept:
                    continue
                ok, frame = cap.retrieve()
                if not ok:
                    continue
                kept = int(seconds * frame_rate) + 1
                yield seconds, frame
            if index == 0:
                raise ValueError("Recording has no readable frames")
        finally:
            cap.release()

    @classmethod
    def _extract_faces(
        cls, video_path: str, frame_rate: int, max_frames: int = MAX_FRAMES
    ) -> List[Tuple[float, "PIL.Image.Image"]]:
        import cv2
        from PIL import Image

        results = []
        previous = None
        for seconds, frame in cls._read_frames(video_path, frame_rate, max_frames):
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            face = cls._choose_face(cls._find_faces(rgb), previous)
            if face is None:
                continue
            previous = face
            results.append((seconds, Image.fromarray(cls._crop_face(rgb, face)).resize((224, 224))))
        return results

    @staticmethod
    @lru_cache(maxsize=1)
    def _face_detectors() -> tuple:
        from mediapipe.python.solutions.face_detection import FaceDetection

        return tuple(
            (FaceDetection(model_selection=model), min_score)
            for model, min_score in FACE_MODELS
        )

    @classmethod
    def _find_faces(cls, rgb) -> List[Box]:
        for detector, min_score in cls._face_detectors():
            boxes = cls._face_boxes(detector.process(rgb).detections, rgb.shape, min_score)
            if boxes:
                return boxes
        return []

    @staticmethod
    def _face_boxes(detections, shape, min_score: float) -> List[Box]:
        height, width = shape[:2]
        boxes = []
        for detection in detections or []:
            if detection.score[0] < min_score:
                continue
            box = detection.location_data.relative_bounding_box
            face = (
                int(box.xmin * width),
                int(box.ymin * height),
                int(box.width * width),
                int(box.height * height),
            )
            if face[2] > 0 and face[3] > 0:
                boxes.append(face)
        return boxes

    @staticmethod
    def _choose_face(faces: List[Box], previous: Optional[Box]) -> Optional[Box]:
        if not faces:
            return None
        largest = max(faces, key=lambda f: f[2] * f[3])
        if previous is None:
            return largest

        def distance(face: Box) -> float:
            dx = (face[0] + face[2] / 2) - (previous[0] + previous[2] / 2)
            dy = (face[1] + face[3] / 2) - (previous[1] + previous[3] / 2)
            return dx * dx + dy * dy

        similar = [f for f in faces if f[2] * f[3] * 2 >= largest[2] * largest[3]]
        return min(similar, key=distance)

    @staticmethod
    def _crop_face(frame, face: Box):
        height, width = frame.shape[:2]
        x, y, face_width, face_height = face
        side = int(max(face_width, face_height) * (1 + 2 * FACE_MARGIN))
        side = max(1, min(side, width, height))
        left = min(max(0, x + face_width // 2 - side // 2), width - side)
        top = min(max(0, y + face_height // 2 - side // 2), height - side)
        return frame[top : top + side, left : left + side]

    @classmethod
    def _load_model(cls) -> None:
        from api.services.emotion_model import load_emotion_model

        load_emotion_model()
        cls._face_detectors()

    @classmethod
    def _classify_face(cls, face_image) -> List[Dict]:
        from api.services.emotion_model import classify_face

        return classify_face(face_image)

    @classmethod
    def _normalize_emotions(cls, raw) -> Dict[str, float]:
        scores = {e: 0.0 for e in EMOTION_CLASSES}
        total = 0.0
        for item in raw or []:
            label = str(item.label if hasattr(item, "label") else item.get("label", "")).lower()
            canonical = CANONICAL.get(label)
            if canonical is None:
                continue
            score = float(item.score if hasattr(item, "score") else item.get("score", 0.0))
            scores[canonical] += score
            total += score
        if total <= 0:
            raise ValueError("The emotion model returned no known emotion")
        return {k: min(1.0, max(0.0, v / total)) for k, v in scores.items()}

    @staticmethod
    def _average(rows: List[Dict[str, float]]) -> Dict[str, float]:
        return {e: sum(row[e] for row in rows) / len(rows) for e in EMOTION_CLASSES}

    @classmethod
    def _average_per_viewer(cls, rows: List[Dict]) -> Dict[str, float]:
        by_viewer: Dict[int, List[Dict]] = {}
        for row in rows:
            by_viewer.setdefault(row["viewer"], []).append(row)
        average = cls._average([cls._average(own) for own in by_viewer.values()])
        return {e: round(value, 4) for e, value in average.items()}

    @classmethod
    def refresh_summary(cls, video_id: int) -> None:
        if Video.objects.filter(id=video_id).exists():
            cls._aggregate_video(video_id)

    @classmethod
    def _aggregate_video(cls, video_id: int) -> None:
        min_confidence = SiteSettings.load().min_confidence / 100
        rows = list(
            EmotionFrame.objects.filter(video_id=video_id, confidence__gte=min_confidence).values(
                "t_seconds", "recording", "viewer", *EMOTION_CLASSES
            )
        )
        if not rows:
            VideoEmotionSummary.objects.filter(video_id=video_id).delete()
            return

        by_second: Dict[int, List[Dict]] = {}
        for row in rows:
            by_second.setdefault(int(round(row["t_seconds"])), []).append(row)

        VideoEmotionSummary.objects.update_or_create(
            video_id=video_id,
            defaults={
                "distribution": cls._average_per_viewer(rows),
                "timeline": [
                    {**cls._average_per_viewer(by_second[second]), "t": second}
                    for second in sorted(by_second)
                ],
                "total_frames": len(rows),
                "analyzed_recordings": len({row["recording"] for row in rows}),
            },
        )
