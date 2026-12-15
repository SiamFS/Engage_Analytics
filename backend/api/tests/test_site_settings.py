from unittest.mock import MagicMock, patch

import pytest
import requests
from django.core.cache import cache
from rest_framework.test import APIClient

from api.models import (
    EmotionFrame,
    FeedbackResponse,
    Notification,
    SiteSettings,
    User,
    Video,
    ViewerProfile,
    WebcamRecording,
)
from api.services import EmotionAnalysisService
from api.services.feedback_service import FeedbackService
from api.services.webcam_upload_service import WebcamUploadService

PUBLIC = "/api/site-settings/"
ADMIN = "/api/admin/settings/"
GITHUB = "api.services.analysis_dispatch_service.requests.request"


def make_user(role, name):
    return User.objects.create_user(
        email=f"{name}@set.test", firebase_uid=f"set-{name}", password="x", role=role
    )


def as_user(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def change(**values):
    SiteSettings.load()
    SiteSettings.objects.update(**values)


def github_state(state):
    return MagicMock(json=MagicMock(return_value={"state": state}))


@pytest.fixture(autouse=True)
def setup(db, settings):
    cache.clear()
    settings.GITHUB_ANALYSIS_TOKEN = None
    settings.GITHUB_REPO = "o/r"


@pytest.fixture
def admin(db):
    return make_user("admin", "admin")


@pytest.fixture
def viewer(db):
    return make_user("user", "viewer")


@pytest.fixture
def video(admin):
    return Video.objects.create(
        title="Ad", video_url="https://x/v/ad.mp4", uploader=admin, visibility="public",
        upload_status="completed",
    )


class TestPublicSettings:
    def test_visitor_reads_only_the_public_values(self):
        response = APIClient().get(PUBLIC)
        assert response.status_code == 200
        assert response.json() == {
            "recording_points": 5,
            "survey_points": 3,
            "point_value": 10,
            "recording_enabled": True,
            "require_full_watch": True,
            "survey_enabled": True,
            "max_devices": 5,
        }

    def test_visitor_cannot_change_them(self):
        assert APIClient().patch(PUBLIC, {"survey_points": 50}, format="json").status_code == 405


class TestAdminSettings:
    @pytest.mark.parametrize("role", ["user", "company"])
    def test_other_roles_are_refused(self, role):
        client = as_user(make_user(role, role))
        assert client.get(ADMIN).status_code == 403
        assert client.patch(ADMIN, {"survey_points": 9}, format="json").status_code == 403
        assert SiteSettings.load().survey_points == 3

    def test_visitor_is_refused(self):
        assert APIClient().get(ADMIN).status_code in (401, 403)

    def test_admin_sees_values_and_defaults(self, admin):
        change(survey_points=8)
        data = as_user(admin).get(ADMIN).json()
        assert data["survey_points"] == 8
        assert data["defaults"]["survey_points"] == 3
        assert "updated_by" not in data["defaults"]
        assert data["limits"]["survey_points"] == [0, 100]
        assert "survey_enabled" not in data["limits"]
        assert data["updated_by"] is None
        assert data["daily_analysis"] is None

    def test_saves_only_what_was_sent_and_who_did_it(self, admin):
        data = as_user(admin).patch(ADMIN, {"recording_points": 7}, format="json").json()
        assert data["recording_points"] == 7
        assert data["survey_points"] == 3
        assert data["updated_by"] == admin.email
        assert SiteSettings.objects.count() == 1

    @pytest.mark.parametrize(
        "field,value",
        [
            ("recording_points", -1),
            ("recording_points", 101),
            ("point_value", 1001),
            ("max_devices", 0),
            ("frames_per_second", 4),
            ("max_frames", 10),
            ("min_confidence", 100),
            ("notification_days", 1),
            ("survey_points", "many"),
        ],
    )
    def test_unsafe_values_are_refused(self, admin, field, value):
        response = as_user(admin).patch(ADMIN, {field: value}, format="json")
        assert response.status_code == 400
        assert field in response.json()


class TestDailyRun:
    @pytest.fixture(autouse=True)
    def github(self, settings):
        settings.GITHUB_ANALYSIS_TOKEN = "t"

    @pytest.mark.parametrize("state,expected", [("active", True), ("disabled_manually", False)])
    def test_state_comes_from_github(self, admin, state, expected):
        with patch(GITHUB, return_value=github_state(state)):
            assert as_user(admin).get(ADMIN).json()["daily_analysis"] is expected

    def test_github_down_does_not_break_the_page(self, admin):
        with patch(GITHUB, side_effect=requests.ConnectionError):
            response = as_user(admin).get(ADMIN)
        assert response.status_code == 200
        assert response.json()["daily_analysis"] is None

    @pytest.mark.parametrize(
        "state,wanted,action",
        [("disabled_manually", True, "enable"), ("active", False, "disable")],
    )
    def test_switch_changes_github(self, admin, state, wanted, action):
        with patch(GITHUB, return_value=github_state(state)) as call:
            response = as_user(admin).patch(ADMIN, {"daily_analysis": wanted}, format="json")
        assert response.json()["daily_analysis"] is wanted
        assert call.call_args.args == (
            "PUT",
            f"https://api.github.com/repos/o/r/actions/workflows/emotion-daily.yml/{action}",
        )

    def test_same_state_is_not_sent_again(self, admin):
        with patch(GITHUB, return_value=github_state("active")) as call:
            as_user(admin).patch(ADMIN, {"daily_analysis": True}, format="json")
        assert [c.args[0] for c in call.call_args_list] == ["GET"]

    def test_nothing_is_saved_when_github_refuses(self, admin):
        with patch(GITHUB, side_effect=requests.ConnectionError):
            response = as_user(admin).patch(
                ADMIN, {"daily_analysis": True, "survey_points": 9}, format="json"
            )
        assert response.status_code == 502
        assert SiteSettings.load().survey_points == 3

    def test_bad_value_never_reaches_github(self, admin):
        with patch(GITHUB) as call:
            response = as_user(admin).patch(
                ADMIN, {"daily_analysis": True, "survey_points": 999}, format="json"
            )
            unclear = as_user(admin).patch(ADMIN, {"daily_analysis": "maybe"}, format="json")
        assert response.status_code == 400
        assert unclear.status_code == 400
        call.assert_not_called()


class TestMyVideos:
    def test_company_sees_only_its_own_ads(self, video):
        company = make_user("company", "owner")
        own = Video.objects.create(
            title="Own", video_url="https://x/v/own.mp4", uploader=company, visibility="private",
            upload_status="completed",
        )
        Video.objects.create(
            title="Not finished", video_url="https://x/v/nf.mp4", uploader=company,
            upload_status="pending",
        )
        listed = as_user(company).get("/api/user/videos/").json()
        assert [item["id"] for item in listed] == [own.pk]

    def test_visitor_is_refused(self):
        assert APIClient().get("/api/user/videos/").status_code in (401, 403)


class TestPointsFollowSettings:
    def complete(self, viewer, video):
        recording = WebcamRecording.objects.create(
            video=video, recorder=viewer, filename="r.webm", recording_url="https://x/w/r.webm"
        )
        return WebcamUploadService._complete_once(recording, viewer, [])

    def test_recording_pays_the_set_amount_once(self, viewer, video):
        change(recording_points=9)
        assert self.complete(viewer, video) == 9
        assert self.complete(viewer, video) == 0
        assert ViewerProfile.objects.get(user=viewer).points == 9

    def test_zero_points_stays_zero_after_a_later_raise(self, viewer, video):
        change(recording_points=0)
        assert self.complete(viewer, video) == 0
        assert not Notification.objects.filter(recipient=viewer, title__icontains="point").exists()
        change(recording_points=9)
        assert self.complete(viewer, video) == 0

    def test_survey_pays_the_set_amount(self, viewer, video):
        change(survey_points=6)
        assert FeedbackService.points_for(viewer, video) == 6

    def test_point_value_is_used_everywhere(self, admin, viewer):
        change(point_value=25)
        ViewerProfile.objects.update_or_create(user=viewer, defaults={"points": 4})
        mine = as_user(viewer).get("/api/user/points/").json()
        assert (mine["points_value"], mine["conversion_rate"]) == (100, 25)
        everyone = as_user(admin).get("/api/admin/points/").json()
        assert everyone["total_points_value"] == 100

    def test_point_list_reads_settings_a_fixed_number_of_times(
        self, admin, django_assert_max_num_queries
    ):
        for number in range(6):
            ViewerProfile.objects.update_or_create(
                user=make_user("user", f"many{number}"), defaults={"points": 1}
            )
        SiteSettings.load()
        with django_assert_max_num_queries(4):
            as_user(admin).get("/api/admin/points/")


class TestSwitches:
    def test_recording_off(self, viewer, video):
        change(recording_enabled=False)
        response = as_user(viewer).post(
            f"/api/videos/{video.pk}/webcam-upload/", {"filename": "r.webm"}, format="json"
        )
        assert response.status_code == 403
        assert response.json()["error"] == "Webcam recording is turned off."
        assert not WebcamRecording.objects.exists()

    def test_survey_off(self, viewer, video):
        change(survey_enabled=False)
        client = as_user(viewer)
        assert client.get(f"/api/feedback/pending/?video={video.pk}").json()["can_submit"] is False
        response = client.post(
            "/api/feedback/submit/", {"video": video.pk, "responses": {}}, format="json"
        )
        assert response.status_code == 403
        assert not FeedbackResponse.objects.exists()


class TestAnalysisFollowsSettings:
    def test_unsure_frames_are_left_out(self, viewer, video):
        recording = WebcamRecording.objects.create(
            video=video, recorder=viewer, filename="r.webm", recording_url="https://x/w/r.webm",
            upload_status="completed",
        )
        for second, (emotion, confidence) in enumerate([("happy", 0.9), ("sad", 0.5)]):
            EmotionFrame.objects.create(
                video=video, recording=recording, viewer=viewer, t_seconds=second,
                dominant=emotion, confidence=confidence, **{emotion: confidence},
            )
        EmotionAnalysisService._aggregate_video(video.pk)
        assert video.emotion_summary.distribution["sad"] > 0
        change(min_confidence=60)
        EmotionAnalysisService._aggregate_video(video.pk)
        video.refresh_from_db()
        assert video.emotion_summary.distribution["sad"] == 0
