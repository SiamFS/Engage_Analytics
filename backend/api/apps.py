from django.apps import AppConfig


class ApiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "api"

    def ready(self):
        from backend.firebase import get_firebase_app
        get_firebase_app()
        self._register_signals()

    def _register_signals(self):
        from django.db import transaction
        from django.db.models.signals import post_delete, pre_delete
        from django.dispatch import receiver
        import logging

        logger = logging.getLogger(__name__)

        @receiver(pre_delete, sender="api.Video", weak=False)
        def cleanup_video_blobs(sender, instance, **kwargs):
            from api.services.multipart_upload_service import MultipartUploadService
            from api.services.storage_service import StorageService
            MultipartUploadService.abort_for_delete(instance)
            if instance.video_url:
                StorageService.delete_blob_from_url(instance.video_url)
            if instance.thumbnail_url:
                StorageService.delete_blob_from_url(instance.thumbnail_url)

        @receiver(pre_delete, sender="api.WebcamRecording", weak=False)
        def cleanup_recording_blobs(sender, instance, **kwargs):
            from api.services.storage_service import StorageService
            if instance.recording_url:
                StorageService.delete_blob_from_url(instance.recording_url)
            if instance.thumbnail_url:
                StorageService.delete_blob_from_url(instance.thumbnail_url)

        @receiver(post_delete, sender="api.WebcamRecording", weak=False)
        def refresh_emotion_summary(sender, instance, **kwargs):
            from api.services.emotion_analysis_service import EmotionAnalysisService
            video_id = instance.video_id
            transaction.on_commit(lambda: EmotionAnalysisService.refresh_summary(video_id))
