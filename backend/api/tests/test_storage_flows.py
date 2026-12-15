import weakref
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db.models.signals import pre_delete
from django.urls import reverse
from rest_framework.test import APIClient

from api.models import User, Video, WebcamRecording
from api.services import StorageService, WebcamUploadService

AZURE = "https://acct.blob.core.windows.net"
B2 = "https://s3.eu-central-003.backblazeb2.com"


def make_user(role):
    return User.objects.create_user(
        email=f"{role}@storage.test", firebase_uid=f"storage-{role}", password="x", role=role
    )


def make_video(uploader, url=f"{B2}/v/a"):
    return Video.objects.create(
        title="V", description="d", category="c", visibility="public",
        video_url=url, thumbnail_url=url, uploader=uploader,
    )


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def unconfigured(settings):
    settings.B2_KEY_ID = None


@pytest.mark.django_db
class TestUnconfiguredStorage:
    def test_webcam_upload_returns_503(self, unconfigured):
        video = make_video(make_user("company"))
        url = reverse("webcam-upload", kwargs={"video_id": video.id})
        response = client_for(make_user("user")).post(url, {"filename": "w.webm"}, format="json")
        assert response.status_code == 503
        assert not WebcamRecording.objects.exists()

    def test_video_upload_returns_503_and_saves_nothing(self, unconfigured):
        data = {"filename": "ad", "title": "T", "description": "D", "category": "C", "visibility": "public"}
        response = client_for(make_user("company")).post(reverse("upload-video"), data, format="json")
        assert response.status_code == 503
        assert not Video.objects.exists()

    def test_health_reports_storage_false(self, unconfigured):
        response = APIClient().get(reverse("health-check"))
        assert response.status_code == 503
        assert response.json()["storage"] is False


@pytest.mark.django_db
class TestRecordingLifecycle:
    def test_complete_rejects_mismatched_video(self):
        uploader, viewer = make_user("company"), make_user("user")
        video, other = make_video(uploader), make_video(uploader)
        recording = WebcamRecording.objects.create(video=video, recorder=viewer, filename="w.webm")
        url = reverse("webcam-upload-complete", kwargs={"video_id": other.id, "recording_id": recording.id})
        assert client_for(viewer).patch(url, {}, format="json").status_code == 404
        recording.refresh_from_db()
        assert recording.upload_status == "pending"

    def test_admin_delete_removes_each_object_once(self):
        video = make_video(make_user("company"))
        recording = WebcamRecording.objects.create(
            video=video, recorder=make_user("user"), filename="w.webm",
            recording_url=f"{B2}/w/w.webm", thumbnail_url=f"{B2}/t/w.jpg",
        )
        with patch.object(StorageService, "delete_blob_from_url") as delete:
            response = client_for(make_user("admin")).delete(f"/api/admin/webcam-recordings/{recording.id}/")
        assert response.status_code == 200
        assert sorted(c.args[0] for c in delete.call_args_list) == [f"{B2}/t/w.jpg", f"{B2}/w/w.webm"]


class TestThumbnailRetry:
    def test_retries_until_thumbnail_succeeds(self):
        with patch("time.sleep"), patch.object(
            WebcamUploadService, "generate_thumbnail", side_effect=[False, False, True]
        ) as generate:
            assert WebcamUploadService._generate_thumbnail_with_retry(1) is True
        assert generate.call_count == 3

    def test_gives_up_after_four_attempts(self):
        with patch("time.sleep"), patch.object(
            WebcamUploadService, "generate_thumbnail", return_value=False
        ) as generate:
            assert WebcamUploadService._generate_thumbnail_with_retry(1) is False
        assert generate.call_count == 4


@pytest.mark.django_db
class TestPurgeLegacyMedia:
    def setup_rows(self):
        uploader, viewer = make_user("company"), make_user("user")
        old = make_video(uploader, f"{AZURE}/v/x?sas")
        new = make_video(uploader)
        old_rec = WebcamRecording.objects.create(
            video=new, recorder=viewer, filename="o", recording_url=f"{AZURE}/w/o?sas"
        )
        new_rec = WebcamRecording.objects.create(
            video=new, recorder=viewer, filename="n", recording_url=f"{B2}/w/n"
        )
        return old, new, old_rec, new_rec

    def test_dry_run_deletes_nothing(self):
        self.setup_rows()
        out = StringIO()
        call_command("purge_legacy_media", stdout=out)
        assert "videos: 1" in out.getvalue()
        assert "recordings: 1" in out.getvalue()
        assert Video.objects.count() == 2
        assert WebcamRecording.objects.count() == 2

    def test_confirm_deletes_only_azure_rows(self, settings):
        settings.B2_ENDPOINT_URL = B2
        _, new, _, new_rec = self.setup_rows()
        with patch.object(StorageService, "get_client") as get_client:
            call_command("purge_legacy_media", "--confirm", stdout=StringIO())
            get_client.assert_not_called()
        assert list(Video.objects.all()) == [new]
        assert list(WebcamRecording.objects.all()) == [new_rec]


class TestCleanupHooks:
    @pytest.mark.parametrize("model", [Video, WebcamRecording])
    def test_file_cleanup_hook_is_strongly_referenced(self, model):
        hooks = [entry[1] for entry in pre_delete.receivers if entry[0][1] == id(model)]
        assert hooks
        assert not any(isinstance(hook, weakref.ReferenceType) for hook in hooks)
