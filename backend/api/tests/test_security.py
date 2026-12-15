from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import User, Video, WebcamRecording
from backend.authentication import FirebaseAuthentication

HOST = "https://s3.eu-central-003.backblazeb2.com"


def make_user(role, name):
    return User.objects.create_user(email=f"{name}@sec.test", firebase_uid=f"sec-{name}", password="x", role=role)


def as_user(user=None):
    client = APIClient()
    if user:
        client.force_authenticate(user=user)
    return client


def sign_in(provider="password", **claims):
    token = {"firebase": {"sign_in_provider": provider}, **claims}
    with patch.object(FirebaseAuthentication, "_verify_token", return_value=token):
        return APIClient().get("/api/user/profile/", HTTP_AUTHORIZATION="Bearer t")


@pytest.fixture(autouse=True)
def storage(db, settings):
    cache.clear()
    settings.B2_ENDPOINT_URL = HOST
    settings.B2_KEY_ID = settings.B2_APPLICATION_KEY = "test"
    settings.B2_VIDEO_BUCKET, settings.B2_THUMBNAIL_BUCKET, settings.B2_WEBCAM_BUCKET = "v", "t", "w"
    yield
    cache.clear()


@pytest.fixture
def video():
    return Video.objects.create(
        title="V", uploader=make_user("company", "owner"), visibility="public", video_url=f"{HOST}/v/ad"
    )


class TestFileTakeover:
    @pytest.mark.parametrize("filename", ["ad", "../ad", "x/ad"])
    def test_same_filename_gets_its_own_file(self, video, filename):
        response = as_user(make_user("company", "b")).post(
            "/api/upload-video/", {"filename": filename, "title": "T"}, format="json"
        )
        path = response.json()["video_upload_url"].split("?")[0]
        assert path != video.video_url
        assert path.endswith("ad")
        assert path.count("/") == 5

    def test_recordings_never_share_a_file(self, video):
        paths = {
            as_user(make_user("user", name)).post(
                f"/api/videos/{video.id}/webcam-upload/", {"filename": "rec"}, format="json"
            ).json()["upload_url"].split("?")[0]
            for name in ("v1", "v2")
        }
        assert len(paths) == 2


class TestRecordingPrivacy:
    def test_only_admins_get_face_videos(self, video):
        for name in ("v1", "v2", "v3"):
            WebcamRecording.objects.create(
                video=video, recorder=make_user("user", name), filename=name, upload_status="completed",
                recording_url=f"{HOST}/w/{name}", thumbnail_url=f"{HOST}/t/{name}.jpg",
            )
        url = f"/api/video/{video.id}/emotion/recordings/"
        private = {"recording_url", "thumbnail_url", "viewer_id"}
        assert all(not private & set(row) for row in as_user(video.uploader).get(url).json())
        admin = as_user(make_user("admin", "adm"))
        assert all(private <= set(row) for row in admin.get(url).json())
        pages = [[row["filename"] for row in admin.get(f"{url}?limit=2&offset={o}").json()] for o in (0, 2, 4)]
        assert pages == [["v3", "v2"], ["v1"], []]


class TestFeed:
    def test_feed_is_sent_in_pages(self, video):
        for title in "ABCD":
            Video.objects.create(title=title, uploader=video.uploader, visibility="public", video_url="https://x.test/v")
        pages = [[v["title"] for v in as_user().get(f"/api/video-feed/?limit=2&offset={o}").json()] for o in (0, 2, 4)]
        assert pages == [["D", "C"], ["B", "A"], ["V"]]


class TestAccounts:
    def test_user_cannot_change_own_email(self):
        user = make_user("user", "v")
        as_user(user).patch("/api/user/profile/", {"email": "boss@sec.test", "first_name": "New"}, format="json")
        user.refresh_from_db()
        assert (user.email, user.first_name) == ("v@sec.test", "New")

    @pytest.mark.parametrize("provider", ["phone", "password", "google.com"])
    def test_unverified_email_never_opens_an_account(self, provider):
        admin = make_user("admin", "adm")
        response = sign_in(provider, uid="evil", email=admin.email, email_verified=False)
        admin.refresh_from_db()
        assert response.status_code in (401, 403)
        assert admin.firebase_uid == "sec-adm"

    def test_verified_email_links_to_existing_account(self):
        user = make_user("company", "c")
        assert sign_in(uid="new-uid", email=user.email, email_verified=True).json()["role"] == "company"

    def test_uid_wins_over_an_email_match(self):
        other, user = make_user("admin", "first"), make_user("user", "second")
        response = sign_in(uid=user.firebase_uid, email=other.email, email_verified=True)
        assert response.json()["id"] == user.id
        user.refresh_from_db()
        assert user.email == "second@sec.test"


class TestUploaderEmail:
    @pytest.mark.parametrize("path", ["/api/video-feed/", "/api/video/{}/"])
    def test_is_hidden_from_others(self, video, path):
        for user in (None, make_user("user", "v"), make_user("company", "c")):
            assert video.uploader.email not in as_user(user).get(path.format(video.id)).content.decode()

    def test_is_visible_to_admin_and_owner(self, video):
        for user in (make_user("admin", "a"), video.uploader):
            response = as_user(user).get(f"/api/video/{video.id}/")
            assert response.json()["uploader"]["email"] == video.uploader.email


class TestExpiredVideo:
    @pytest.mark.parametrize("visibility", ["public", "unlisted"])
    def test_link_stops_working(self, video, visibility):
        Video.objects.filter(id=video.id).update(
            visibility=visibility, auto_private_after=timezone.now() - timedelta(minutes=1)
        )
        assert as_user().get(f"/api/video/{video.uuid}/").status_code == 403
        assert as_user(video.uploader).get(f"/api/video/{video.uuid}/").status_code == 200

    def test_future_expiry_still_plays(self, video):
        Video.objects.filter(id=video.id).update(auto_private_after=timezone.now() + timedelta(hours=1))
        assert as_user().get(f"/api/video/{video.uuid}/").status_code == 200
