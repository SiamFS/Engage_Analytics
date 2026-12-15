from django.core.management.base import BaseCommand, CommandError

from api.models import SiteSettings
from api.services import EmotionAnalysisService
from api.services.emotion_model_files import notify_if_model_changed
from api.services.notification_service import NotificationService


class Command(BaseCommand):
    help = "Run batch emotion analysis on completed webcam recordings"

    def add_arguments(self, parser):
        parser.add_argument(
            "--trigger",
            type=str,
            default="cron",
            choices=["cron", "manual"],
            help="Trigger type recorded in the analysis run log.",
        )
        parser.add_argument("--video-id", type=int, default=None, help="Only analyse this video.")
        parser.add_argument("--run-log-id", type=int, default=None, help="Reuse an existing run log.")

    def handle(self, *args, **options):
        trigger = options.get("trigger", "cron")
        self.stdout.write(f"Starting emotion analysis (trigger={trigger})...")
        run_log = EmotionAnalysisService.run(
            trigger=trigger,
            video_id=options.get("video_id"),
            run_log_id=options.get("run_log_id"),
        )
        self.stdout.write(
            f"Emotion analysis finished: status={run_log.status} "
            f"processed={run_log.processed}/{run_log.total}"
        )

        self.stdout.write("Cleaning up old notifications...")
        deleted = NotificationService.cleanup_old_notifications(
            days=SiteSettings.load().notification_days
        )
        self.stdout.write(f"Deleted {deleted} old notifications.")

        notify_if_model_changed()

        if run_log.status == "failed":
            raise CommandError("Emotion analysis run failed; see the run log for details.")
