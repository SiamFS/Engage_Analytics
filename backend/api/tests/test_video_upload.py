from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from django.core.cache import cache
from rest_framework.test import APIClient

from api.models import User, Video, VideoLike
from api.services import StorageService

HOST = "https://s3.eu-central-003.backblazeb2.com"
MB = 1024 * 1024
BODY = {"size": 35 * MB, "content_type": "video/mp4"}


def client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


def make_user(role, name=None):
    name = name or role
    return User.objects.create_user(email=f"{name}@up.test", firebase_uid=f"up-{name}", password="x", role=role)


def as_user(user):
    client = APIClient()
    if user:
        client.force_authenticate(user=user)
    return client


@pytest.fixture(autouse=True)
def storage(db, settings):
    cache.clear()
    settings.B2_ENDPOINT_URL = HOST
    settings.B2_KEY_ID = settings.B2_APPLICATION_KEY = "test"
    settings.B2_VIDEO_BUCKET, settings.B2_THUMBNAIL_BUCKET, settings.B2_WEBCAM_BUCKET = "v", "t", "w"
    yield
    cache.clear()


@pytest.fixture
def b2():
    client = MagicMock()
    client.create_multipart_upload.return_value = {"UploadId": "up-1"}
    client.generate_presigned_url.side_effect = lambda op, Params, ExpiresIn: (
        f"{op}/{Params.get('PartNumber')}/{Params.get('ContentLength')}/{ExpiresIn}"
    )
    with patch.object(StorageService, "get_client", return_value=client):
        yield client


@pytest.fixture
def owner():
    return make_user("company")


@pytest.fixture
def video(owner):
    return Video.objects.create(
        title="V", description="d", category="c", visibility="public", uploader=owner,
        video_url=f"{HOST}/v/ad", thumbnail_url=f"{HOST}/t/ad", upload_status="pending",
    )


def call(user, video, step, data=None):
    return as_user(user).post(f"/api/videos/{video.id}/upload/{step}/", data or {}, format="json")


def parts(*sizes):
    return {"Parts": [{"PartNumber": n, "Size": s, "ETag": f"e{n}"} for n, s in sizes]}


ALL_PARTS = parts((1, 10 * MB), (2, 10 * MB), (3, 10 * MB), (4, 5 * MB))


class TestPendingVisibility:
    @pytest.mark.parametrize("path", ["/api/video-feed/", "/api/video/{id}/", "/api/video/{uuid}/"])
    def test_hidden_from_everyone_else(self, video, path):
        response = as_user(None).get(path.format(id=video.id, uuid=video.uuid))
        assert response.status_code == 403 or response.json() == []

    @pytest.mark.parametrize("role", ["owner", "admin"])
    def test_owner_and_admin_can_open(self, video, owner, role):
        user = owner if role == "owner" else make_user("admin")
        assert as_user(user).get(f"/api/video/{video.uuid}/").status_code == 200

    def test_existing_videos_are_completed_by_default(self, owner):
        assert Video(uploader=owner).upload_status == "completed"

    def test_new_upload_starts_pending_and_returns_id(self, owner, b2):
        data = {"filename": "ad2", "title": "T", "description": "D", "category": "C", "visibility": "public"}
        response = as_user(owner).post("/api/upload-video/", data, format="json")
        assert response.status_code == 201
        assert Video.objects.get(id=response.json()["video_id"]).upload_status == "pending"


class TestPrivateLinks:
    def test_liked_list_hides_link_once_video_is_private(self, video):
        viewer = make_user("user")
        VideoLike.objects.create(video=video, user=viewer)
        video.upload_status = "completed"
        video.save()
        assert as_user(viewer).get("/api/user/liked/").json()[0]["video_url"]
        video.visibility = "private"
        video.save()
        assert as_user(viewer).get("/api/user/liked/").json()[0]["video_url"] is None


class TestStart:
    def test_returns_part_plan(self, owner, video, b2):
        response = call(owner, video, "start", BODY)
        assert response.status_code == 200
        assert response.json() == {"part_size": 10 * MB, "part_count": 4}
        b2.create_multipart_upload.assert_called_once_with(Bucket="v", Key="ad", ContentType="video/mp4")
        video.refresh_from_db()
        assert (video.multipart_upload_id, video.upload_size) == ("up-1", 35 * MB)

    @pytest.mark.parametrize("change", [
        {"size": 0}, {"size": 100 * MB + 1}, {"content_type": "video/x-msvideo"}, {"content_type": "text/html"},
    ])
    def test_rejects_bad_files(self, owner, video, b2, change):
        assert call(owner, video, "start", {**BODY, **change}).status_code == 400
        b2.create_multipart_upload.assert_not_called()

    def test_exact_limit_is_allowed(self, owner, video, b2):
        assert call(owner, video, "start", {**BODY, "size": 100 * MB}).json()["part_count"] == 10

    def test_second_start_aborts_the_first(self, owner, video, b2):
        call(owner, video, "start", BODY)
        b2.create_multipart_upload.return_value = {"UploadId": "up-2"}
        call(owner, video, "start", BODY)
        b2.abort_multipart_upload.assert_called_once_with(Bucket="v", Key="ad", UploadId="up-1")
        video.refresh_from_db()
        assert video.multipart_upload_id == "up-2"

    def test_finished_video_cannot_be_restarted(self, owner, video, b2):
        video.upload_status = "completed"
        video.save()
        assert call(owner, video, "start", BODY).status_code == 409

    def test_storage_limit_gives_clear_message(self, owner, video, b2):
        b2.create_multipart_upload.side_effect = client_error("AccessDenied")
        response = call(owner, video, "start", BODY)
        assert response.status_code == 503
        assert "limit" in response.json()["error"]


@pytest.mark.parametrize("step,data", [
    ("start", BODY), ("parts", {"part_numbers": [1]}), ("complete", {}), ("abort", {}),
])
class TestPermissions:
    def test_other_company_and_viewer_are_refused(self, video, b2, step, data):
        for user in (make_user("company", "other"), make_user("user"), None):
            assert call(user, video, step, data).status_code in (401, 403)
        assert b2.method_calls == []


class TestParts:
    @pytest.fixture(autouse=True)
    def started(self, owner, video, b2):
        call(owner, video, "start", BODY)

    def test_each_link_is_signed_for_its_exact_size(self, owner, video):
        response = call(owner, video, "parts", {"part_numbers": [3, 4]})
        assert response.json()["urls"] == {
            "3": f"upload_part/3/{10 * MB}/3600", "4": f"upload_part/4/{5 * MB}/3600",
        }

    @pytest.mark.parametrize("numbers", [[], [0], [5], [-1], ["x"], list(range(1, 12))])
    def test_invalid_numbers(self, owner, video, numbers):
        assert call(owner, video, "parts", {"part_numbers": numbers}).status_code == 400


class TestPartsWithoutStart:
    def test_is_refused(self, owner, video, b2):
        assert call(owner, video, "parts", {"part_numbers": [1]}).status_code == 409


class TestComplete:
    @pytest.fixture(autouse=True)
    def started(self, owner, video, b2):
        call(owner, video, "start", BODY)
        b2.list_parts.return_value = ALL_PARTS
        b2.head_object.return_value = {"ContentLength": 35 * MB}

    def test_joins_parts_in_order_and_publishes(self, owner, video, b2):
        b2.list_parts.return_value = {"Parts": ALL_PARTS["Parts"][::-1]}
        assert call(owner, video, "complete").status_code == 200
        sent = b2.complete_multipart_upload.call_args.kwargs["MultipartUpload"]["Parts"]
        assert sent == [{"PartNumber": n, "ETag": f"e{n}"} for n in (1, 2, 3, 4)]
        video.refresh_from_db()
        assert (video.upload_status, video.multipart_upload_id) == ("completed", "")
        assert len(as_user(None).get("/api/video-feed/").json()) == 1

    def test_missing_or_short_parts_are_listed(self, owner, video, b2):
        b2.list_parts.return_value = parts((1, 10 * MB), (2, 9 * MB), (4, 5 * MB))
        response = call(owner, video, "complete")
        assert (response.status_code, response.json()["missing"]) == (409, [2, 3])
        b2.complete_multipart_upload.assert_not_called()

    def test_twice_is_safe(self, owner, video, b2):
        assert [call(owner, video, "complete").status_code for _ in range(2)] == [200, 200]
        b2.complete_multipart_upload.assert_called_once()

    def test_lost_response_is_recovered(self, owner, video, b2):
        b2.list_parts.side_effect = client_error("NoSuchUpload")
        assert call(owner, video, "complete").status_code == 200

    def test_expired_upload_asks_for_restart(self, owner, video, b2):
        b2.list_parts.side_effect = client_error("NoSuchUpload")
        b2.head_object.side_effect = client_error("404")
        response = call(owner, video, "complete")
        assert (response.status_code, response.json()["restart"]) == (409, True)
        video.refresh_from_db()
        assert (video.upload_status, video.multipart_upload_id) == ("pending", "")

    def test_wrong_final_size_is_not_published(self, owner, video, b2):
        b2.head_object.return_value = {"ContentLength": 1}
        assert call(owner, video, "complete").status_code == 409
        video.refresh_from_db()
        assert video.upload_status == "pending"


class TestSmallFile:
    @pytest.mark.parametrize("size,status,state", [
        (5 * MB, 200, "completed"), (0, 409, "pending"), (100 * MB + 1, 400, "pending"),
    ])
    def test_complete_checks_the_file(self, owner, video, b2, size, status, state):
        b2.head_object.return_value = {"ContentLength": size}
        assert call(owner, video, "complete").status_code == status
        video.refresh_from_db()
        assert video.upload_status == state

    def test_missing_file(self, owner, video, b2):
        b2.head_object.side_effect = client_error("404")
        assert call(owner, video, "complete").status_code == 409


class TestAbort:
    def test_abort_and_delete_remove_parts(self, owner, video, b2):
        call(owner, video, "start", BODY)
        assert call(owner, video, "abort").status_code == 204
        b2.abort_multipart_upload.assert_called_once()
        call(owner, video, "start", BODY)
        video.refresh_from_db()
        video.delete()
        assert b2.abort_multipart_upload.call_count == 2

    def test_abort_without_upload_is_harmless(self, owner, video, b2):
        assert call(owner, video, "abort").status_code == 204
