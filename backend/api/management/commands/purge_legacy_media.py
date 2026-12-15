from django.core.management.base import BaseCommand

from api.models import Video, WebcamRecording
from api.services import EmotionAnalysisService

LEGACY_HOST = "blob.core.windows.net"


class Command(BaseCommand):
    help = "Delete videos and webcam recordings whose files lived on the retired Azure storage."

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm", action="store_true", help="Actually delete. Without it, only counts are shown."
        )

    def handle(self, *args, **options):
        videos = Video.objects.filter(video_url__contains=LEGACY_HOST)
        recordings = WebcamRecording.objects.filter(recording_url__contains=LEGACY_HOST)

        self.stdout.write(f"videos: {videos.count()}")
        self.stdout.write(f"recordings: {recordings.count()}")

        if not options["confirm"]:
            self.stdout.write("Dry run, nothing deleted. Re-run with --confirm to delete.")
            return

        affected = set(recordings.values_list("video_id", flat=True))
        recordings.delete()
        videos.delete()
        for video_id in Video.objects.filter(id__in=affected).values_list("id", flat=True):
            EmotionAnalysisService._aggregate_video(video_id)

        self.stdout.write(self.style.SUCCESS("Legacy media rows deleted."))
