import logging
from datetime import timedelta
from typing import Optional

import requests
from django.conf import settings
from django.utils import timezone

from api.models import AnalysisRunLog

logger = logging.getLogger(__name__)

WORKFLOW_FILE = "emotion-analysis.yml"
STALE_AFTER = timedelta(minutes=60)


class AnalysisDispatchService:
    """Starts the emotion-analysis job on GitHub Actions."""

    @staticmethod
    def is_configured() -> bool:
        return bool(settings.GITHUB_ANALYSIS_TOKEN and settings.GITHUB_REPO)

    @staticmethod
    def active_run() -> Optional[AnalysisRunLog]:
        return AnalysisRunLog.objects.filter(
            status="running", started_at__gte=timezone.now() - STALE_AFTER
        ).first()

    @staticmethod
    def dispatch(video_id: Optional[int] = None) -> AnalysisRunLog:
        run_log = AnalysisRunLog.objects.create(trigger="manual", status="running")
        try:
            response = requests.post(
                f"https://api.github.com/repos/{settings.GITHUB_REPO}"
                f"/actions/workflows/{WORKFLOW_FILE}/dispatches",
                headers={
                    "Authorization": f"Bearer {settings.GITHUB_ANALYSIS_TOKEN}",
                    "Accept": "application/vnd.github+json",
                },
                json={
                    "ref": "main",
                    "inputs": {
                        "video_id": str(video_id or ""),
                        "run_log_id": str(run_log.id),
                    },
                },
                timeout=20,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error(f"Failed to start the GitHub analysis job: {exc}")
            run_log.status = "failed"
            run_log.error = "Could not start the analysis job on GitHub"
            run_log.finished_at = timezone.now()
            run_log.save(update_fields=["status", "error", "finished_at"])
        return run_log
