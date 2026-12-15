from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests
from django.core.management import CommandError, call_command
from django.urls import reverse
from PIL import Image
from rest_framework.test import APIClient

from api.models import AnalysisRunLog, User, Video, WebcamRecording
from api.services import AnalysisDispatchService, EmotionAnalysisService
from api.services import emotion_model

LABELS = ["angry", "disgust", "fear", "happy", "neutral", "sad", "surprise"]


class TestClassifyFace:
    def test_preprocesses_and_returns_softmax_scores(self):
        session = MagicMock()
        session.run.return_value = [[np.array([0, 0, 0, 5, 0, 0, 0], dtype="float32")]]
        with patch.object(emotion_model, "load_emotion_model", return_value=(session, LABELS)):
            result = emotion_model.classify_face(Image.new("L", (10, 30), 255))
        pixels = session.run.call_args[0][1]["pixel_values"]
        assert pixels.shape == (1, 3, 224, 224)
        assert pixels.dtype == "float32"
        assert pixels.min() == pixels.max() == 1.0
        assert [r["label"] for r in result] == LABELS
        assert sum(r["score"] for r in result) == pytest.approx(1.0)
        assert max(result, key=lambda r: r["score"])["label"] == "happy"

    def test_real_model_produces_valid_emotions(self):
        pytest.importorskip("onnxruntime")
        raw = emotion_model.classify_face(Image.new("RGB", (224, 224), (128, 128, 128)))
        scores = EmotionAnalysisService._normalize_emotions(raw)
        assert set(scores) == set(LABELS)
        assert sum(scores.values()) == pytest.approx(1.0, abs=1e-4)


@pytest.fixture
def admin_client(db):
    user = User.objects.create_user(email="a@model.test", firebase_uid="model-admin", password="x", role="admin")
    client = APIClient()
    client.force_authenticate(user=user)
    client.user = user
    return client


@pytest.fixture
def recording(admin_client):
    video = Video.objects.create(
        title="V", description="d", category="c", video_url="https://x.test/v", uploader=admin_client.user
    )
    return WebcamRecording.objects.create(
        video=video, recorder=admin_client.user, filename="w.webm", upload_status="completed"
    )


class TestRun:
    @pytest.fixture(autouse=True)
    def no_model_check(self):
        with patch("api.management.commands.run_emotion_analysis.notify_if_model_changed"):
            yield

    def test_model_failure_leaves_recordings_pending(self, recording):
        with patch.object(EmotionAnalysisService, "_load_model", side_effect=RuntimeError("no model")):
            with pytest.raises(CommandError):
                call_command("run_emotion_analysis")
        recording.refresh_from_db()
        assert recording.analysis_status == "pending"
        assert recording.analysis_attempts == 0
        assert AnalysisRunLog.objects.get().status == "failed"

    def test_command_passes_video_and_reuses_run_log(self, recording):
        log = AnalysisRunLog.objects.create(trigger="manual", status="running")
        with patch.object(EmotionAnalysisService, "_load_model"), patch.object(
            EmotionAnalysisService, "_claim_recordings", return_value=[]
        ) as claim:
            call_command(
                "run_emotion_analysis", "--trigger", "manual",
                "--video-id", str(recording.video_id), "--run-log-id", str(log.id),
            )
        assert claim.call_args.kwargs["video_id"] == recording.video_id
        assert AnalysisRunLog.objects.get().status == "done"


class TestRunNow:
    url = property(lambda self: reverse("admin-run-emotion-analysis"))

    @pytest.fixture(autouse=True)
    def github(self, settings):
        settings.GITHUB_ANALYSIS_TOKEN = "t"
        settings.GITHUB_REPO = "o/r"

    def test_starts_github_job_with_run_log(self, admin_client, recording):
        with patch("api.services.analysis_dispatch_service.requests.request") as post:
            response = admin_client.post(self.url, {"video_id": recording.video_id}, format="json")
        assert response.status_code == 202
        log = AnalysisRunLog.objects.get()
        assert log.status == "running"
        assert post.call_args.args[1] == (
            "https://api.github.com/repos/o/r/actions/workflows/emotion-analysis.yml/dispatches"
        )
        assert post.call_args.kwargs["json"] == {
            "ref": "main",
            "inputs": {"video_id": str(recording.video_id), "run_log_id": str(log.id)},
        }

    def test_second_click_does_not_start_another_job(self, admin_client):
        AnalysisRunLog.objects.create(trigger="manual", status="running")
        with patch("api.services.analysis_dispatch_service.requests.request") as post:
            response = admin_client.post(self.url, {}, format="json")
        assert response.json()["status"] == "already_running"
        post.assert_not_called()

    def test_github_error_is_reported(self, admin_client):
        with patch(
            "api.services.analysis_dispatch_service.requests.request", side_effect=requests.ConnectionError("x")
        ):
            response = admin_client.post(self.url, {}, format="json")
        assert response.status_code == 502
        assert AnalysisRunLog.objects.get().status == "failed"

    def test_production_without_token_never_runs_model_on_web_server(self, admin_client, settings):
        settings.GITHUB_ANALYSIS_TOKEN = None
        settings.ENVIRONMENT = "PROD"
        with patch("api.views.threading.Thread") as thread:
            response = admin_client.post(self.url, {}, format="json")
        assert response.status_code == 503
        thread.assert_not_called()
