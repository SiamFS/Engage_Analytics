from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import FeedbackResponse, SurveyQuestion, User, Video, ViewerProfile, WebcamRecording
from api.services import StorageService

HOST = "https://s3.eu-central-003.backblazeb2.com"
MB = 1024 * 1024


def make_user(role, name):
    return User.objects.create_user(email=f"{name}@pt.test", firebase_uid=f"pt-{name}", password="x", role=role)


def as_user(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def points(user):
    profile = ViewerProfile.objects.filter(user=user).first()
    return profile.points if profile else 0


@pytest.fixture(autouse=True)
def storage(db, settings):
    cache.clear()
    settings.B2_ENDPOINT_URL = HOST
    settings.B2_KEY_ID = settings.B2_APPLICATION_KEY = "test"
    settings.B2_VIDEO_BUCKET, settings.B2_THUMBNAIL_BUCKET, settings.B2_WEBCAM_BUCKET = "v", "t", "w"
    client = MagicMock()
    client.head_object.return_value = {"ContentLength": 5 * MB}
    client.generate_presigned_url.return_value = f"{HOST}/w/x?sig"
    with patch.object(StorageService, "get_client", return_value=client):
        yield client
    cache.clear()


@pytest.fixture
def owner():
    return make_user("company", "owner")


@pytest.fixture
def viewer():
    return make_user("user", "viewer")


@pytest.fixture
def video(owner):
    return Video.objects.create(title="Ad", uploader=owner, visibility="public", video_url=f"{HOST}/v/ad")


def record(video, user):
    return WebcamRecording.objects.create(video=video, recorder=user, filename="r", recording_url=f"{HOST}/w/a/r")


def complete(recording, user, **body):
    return as_user(user).patch(
        f"/api/videos/{recording.video_id}/webcam-upload/{recording.id}/complete/", body, format="json"
    )


def hide(video, how):
    if how == "private":
        video.visibility = "private"
    elif how == "expired":
        video.auto_private_after = timezone.now() - timedelta(minutes=1)
    else:
        video.upload_status = "pending"
    video.save()


class TestRecordingPoints:
    def test_first_recording_pays_once(self, video, viewer):
        first = complete(record(video, viewer), viewer)
        assert (first.status_code, first.json()["points_awarded"]) == (200, 5)
        second = complete(record(video, viewer), viewer)
        assert (second.status_code, second.json()["points_awarded"]) == (200, 0)
        assert points(viewer) == 5

    def test_completing_twice_changes_nothing(self, video, viewer):
        recording = record(video, viewer)
        complete(recording, viewer)
        assert complete(recording, viewer).json()["points_awarded"] == 0
        assert points(viewer) == 5

    def test_another_ad_pays_again(self, video, viewer, owner):
        other = Video.objects.create(title="B", uploader=owner, visibility="public", video_url=f"{HOST}/v/b")
        complete(record(video, viewer), viewer)
        complete(record(other, viewer), viewer)
        assert points(viewer) == 10

    def test_own_ad_pays_nothing(self, video, owner):
        assert complete(record(video, owner), owner).json()["points_awarded"] == 0
        assert points(owner) == 0

    @pytest.mark.parametrize("size", [None, 0])
    def test_missing_file_is_refused(self, storage, video, viewer, size):
        if size is None:
            storage.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")
        else:
            storage.head_object.return_value = {"ContentLength": size}
        recording = record(video, viewer)
        assert complete(recording, viewer).status_code == 409
        recording.refresh_from_db()
        assert (recording.upload_status, points(viewer)) == ("pending", 0)

    def test_huge_file_is_refused(self, storage, video, viewer):
        storage.head_object.return_value = {"ContentLength": 201 * MB}
        assert complete(record(video, viewer), viewer).status_code == 400
        assert points(viewer) == 0

    def test_storage_down_can_be_retried(self, storage, video, viewer):
        recording = record(video, viewer)
        storage.head_object.side_effect = EndpointConnectionError(endpoint_url=HOST)
        assert complete(recording, viewer).status_code == 503
        storage.head_object.side_effect = None
        assert complete(recording, viewer).json()["points_awarded"] == 5

    @pytest.mark.parametrize("how", ["private", "expired", "pending"])
    def test_hidden_video_cannot_be_recorded(self, video, viewer, how):
        hide(video, how)
        response = as_user(viewer).post(f"/api/videos/{video.id}/webcam-upload/", {"filename": "r"}, format="json")
        assert response.status_code == 403
        assert not WebcamRecording.objects.exists()

    def test_own_recordings_can_be_listed_per_ad(self, video, viewer, owner):
        other = Video.objects.create(title="B", uploader=owner, visibility="public", video_url=f"{HOST}/v/b")
        mine = record(video, viewer)
        record(other, viewer)
        client = as_user(viewer)
        assert [r["id"] for r in client.get(f"/api/webcam-recordings/?video={video.id}").json()] == [mine.id]
        assert len(client.get("/api/webcam-recordings/").json()) == 2
        assert client.get("/api/webcam-recordings/?video=abc").status_code == 400

    def test_time_map_is_saved(self, video, viewer):
        recording = record(video, viewer)
        assert complete(recording, viewer, time_map=[[0, 0], [10, 25.5]]).status_code == 200
        recording.refresh_from_db()
        assert recording.time_map == [[0, 0], [10, 25.5]]

    @pytest.mark.parametrize("time_map", [
        "x", [1, 2], [[1]], [[1, 2, 3]], [["a", 1]], [[-1, 0]], [["nan", 1]], [["inf", 1]],
        [[5, 0], [1, 2]], [[i, i] for i in range(501)], {"a": 1},
    ])
    def test_bad_time_map_is_refused(self, video, viewer, time_map):
        assert complete(record(video, viewer), viewer, time_map=time_map).status_code == 400


@pytest.fixture
def questions():
    make = SurveyQuestion.objects.create
    return {
        "stars": make(question_text="Rate", question_type="star_rating", is_required=True, order=0),
        "choice": make(question_text="Buy?", question_type="multiple_choice", options=["Yes", "No"], is_required=True, order=1),
        "many": make(question_text="Feel?", question_type="checkbox", options=["Good", "Bad"], order=2),
        "text": make(question_text="Say", question_type="text", order=3),
        "old": make(question_text="Old", question_type="text", is_active=False, order=4),
    }


def answers(questions, **changes):
    values = {"stars": 4, "choice": "Yes", **changes}
    return {str(questions[k].id): v for k, v in values.items() if v is not None}


def submit(user, video, responses, **extra):
    video_id = getattr(video, "id", video)
    return as_user(user).post(
        "/api/feedback/submit/", {"video": video_id, "responses": responses, **extra}, format="json"
    )


class TestSurveyPoints:
    def test_valid_answers_pay_once(self, video, viewer, questions):
        first = submit(viewer, video, answers(questions))
        assert (first.status_code, first.json()["points_awarded"], first.json()["rating"]) == (201, 3, 4)
        again = submit(viewer, video, answers(questions, stars=2))
        assert (again.status_code, again.json()["points_awarded"], again.json()["rating"]) == (200, 0, 2)
        assert points(viewer) == 3
        assert FeedbackResponse.objects.count() == 1

    @pytest.mark.parametrize("changes", [
        {"stars": None}, {"choice": None}, {"choice": ""}, {"stars": 9}, {"stars": 0}, {"stars": "4"}, {"stars": True},
        {"stars": 3.5}, {"choice": "Maybe"}, {"choice": ["Yes"]}, {"many": "Good"}, {"many": ["Other"]}, {"many": [{}]},
        {"text": 5}, {"text": "x" * 2001},
    ])
    def test_bad_answers_are_refused(self, video, viewer, questions, changes):
        assert submit(viewer, video, answers(questions, **changes)).status_code == 400
        assert points(viewer) == 0

    @pytest.mark.parametrize("responses", [[], [1], "x", 5, None])
    def test_answers_must_be_a_set_of_questions(self, video, viewer, questions, responses):
        assert submit(viewer, video, responses).status_code == 400

    def test_unknown_and_old_questions_are_dropped(self, video, viewer, questions):
        given = answers(questions, many=["Good", "Good"], text="  Nice  ", old="x")
        submit(viewer, video, {**given, "999999": "x", "junk": "y", "comment": " Hi "})
        expected = {**answers(questions, many=["Good"], text="Nice"), "comment": "Hi"}
        assert FeedbackResponse.objects.get().responses == expected

    def test_long_comment_is_refused(self, video, viewer, questions):
        assert submit(viewer, video, {**answers(questions), "comment": "x" * 2001}).status_code == 400

    def test_empty_survey_pays_nothing_without_questions(self, video, viewer):
        assert submit(viewer, video, {}).status_code == 400
        assert submit(viewer, video, {"comment": "Good ad"}).status_code == 201

    @pytest.mark.parametrize("video_id", [None, 999999])
    def test_video_must_exist(self, viewer, questions, video_id):
        assert submit(viewer, video_id, answers(questions)).status_code in (400, 404)
        assert points(viewer) == 0

    @pytest.mark.parametrize("how", ["private", "expired", "pending"])
    def test_hidden_video_cannot_be_rated(self, video, viewer, questions, how):
        hide(video, how)
        assert submit(viewer, video, answers(questions)).status_code == 403

    def test_own_ad_pays_nothing_and_is_not_counted(self, video, owner, viewer, questions):
        own = submit(owner, video, answers(questions, stars=5))
        assert (own.status_code, own.json()["points_awarded"], points(owner)) == (201, 0, 0)
        submit(viewer, video, answers(questions, stars=2))
        data = as_user(make_user("admin", "adm")).get("/api/admin/feedback/analytics/").json()
        assert (data["total_responses"], data["average_rating"]) == (1, 2)


class TestSurveyAccess:
    def pending(self, user, video_id):
        return as_user(user).get(f"/api/feedback/pending/?video={video_id}")

    def test_popup_is_offered_until_answered(self, video, viewer, owner, questions):
        assert self.pending(viewer, video.id).json() == {"has_feedback": False, "can_submit": True, "points": 3}
        assert self.pending(owner, video.id).json() == {"has_feedback": False, "can_submit": True, "points": 0}
        submit(viewer, video, answers(questions))
        assert self.pending(viewer, video.id).json() == {"has_feedback": True, "can_submit": False, "points": 3}
        assert self.pending(viewer, 999999).json()["can_submit"] is False
        assert self.pending(viewer, "abc").status_code == 400

    def test_popup_is_offered_without_questions(self, video, viewer):
        assert self.pending(viewer, video.id).json()["can_submit"] is True

    def test_anonymous_answer_hides_the_person(self, video, viewer, questions):
        feedback_id = submit(viewer, video, answers(questions), is_anonymous=True).json()["id"]
        admin = as_user(make_user("admin", "adm"))
        assert admin.get("/api/admin/feedback/").json()["feedback"][0]["user"] is None
        assert admin.get(f"/api/admin/feedback/{feedback_id}/").json()["user"] is None
        assert admin.get("/api/admin/feedback/?search=viewer@pt").json()["total"] == 0
        assert admin.get(f"/api/admin/feedback/?user_id={viewer.id}").json()["total"] == 0
        assert as_user(viewer).get("/api/feedback/history/").json()["results"][0]["user"]["email"] == viewer.email

    @pytest.mark.parametrize("name", ["rating", "user_id", "video_id"])
    def test_bad_admin_filter_is_a_clear_error(self, name):
        assert as_user(make_user("admin", "adm")).get(f"/api/admin/feedback/?{name}=abc").status_code == 400

    @pytest.mark.parametrize("order", ["x", [1], [{"id": "x", "order": 1}], [{"id": 1, "order": -1}]])
    def test_bad_question_order_is_a_clear_error(self, order):
        response = as_user(make_user("admin", "adm")).post(
            "/api/admin/feedback/questions/reorder/", {"order": order}, format="json"
        )
        assert response.status_code == 400

    @pytest.mark.parametrize("options", [[], "x", [1], [""], None, {"a": 1}])
    def test_choice_question_needs_real_options(self, options):
        response = as_user(make_user("admin", "adm")).post(
            "/api/admin/feedback/questions/",
            {"question_text": "Q", "question_type": "multiple_choice", "options": options}, format="json",
        )
        assert response.status_code == 400
