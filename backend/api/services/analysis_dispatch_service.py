import logging
from datetime import timedelta
from typing import Optional

import requests
from django.conf import settings
from django.utils import timezone

from api.models import AnalysisRunLog

logger = logging.getLogger(__name__)

WORKFLOW_FILE = "emotion-analysis.yml"
DAILY_WORKFLOW_FILE = "emotion-daily.yml"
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
    def _github(method: str, path: str, body: Optional[dict] = None) -> requests.Response:
        response = requests.request(
            method,
            f"https://api.github.com/repos/{settings.GITHUB_REPO}/actions/workflows/{path}",
            headers={
                "Authorization": f"Bearer {settings.GITHUB_ANALYSIS_TOKEN}",
                "Accept": "application/vnd.github+json",
            },
            json=body,
            timeout=20,
        )
        response.raise_for_status()
        return response

    @classmethod
    def daily_run_enabled(cls) -> Optional[bool]:
        if not cls.is_configured():
            return None
        try:
            return cls._github("GET", DAILY_WORKFLOW_FILE).json().get("state") == "active"
        except (requests.RequestException, ValueError) as exc:
            logger.error(f"Could not read the daily analysis state from GitHub: {exc}")
            return None

    @classmethod
    def set_daily_run(cls, enabled: bool) -> bool:
        if not cls.is_configured():
            return False
        if cls.daily_run_enabled() == enabled:
            return True
        try:
            cls._github("PUT", f"{DAILY_WORKFLOW_FILE}/{'enable' if enabled else 'disable'}")
            return True
        except requests.RequestException as exc:
            logger.error(f"Could not change the daily analysis on GitHub: {exc}")
            return False

    @classmethod
    def dispatch(cls, video_id: Optional[int] = None) -> AnalysisRunLog:
        run_log = AnalysisRunLog.objects.create(trigger="manual", status="running")
        try:
            cls._github(
                "POST",
                f"{WORKFLOW_FILE}/dispatches",
                {
                    "ref": "main",
                    "inputs": {
                        "video_id": str(video_id or ""),
                        "run_log_id": str(run_log.id),
                    },
                },
            )
        except requests.RequestException as exc:
            logger.error(f"Failed to start the GitHub analysis job: {exc}")
            run_log.status = "failed"
            run_log.error = "Could not start the analysis job on GitHub"
            run_log.finished_at = timezone.now()
            run_log.save(update_fields=["status", "error", "finished_at"])
        return run_log
