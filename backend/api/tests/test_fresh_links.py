import pytest
from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from api.models import User, Video, WebcamRecording

HOST = "https://s3.eu-central-003.backblazeb2.com"
STALE = "?X-Amz-Expires=172800&X-Amz-Signature=old"


@pytest.fixture
def world(db, settings):
    cache.clear()
    settings.B2_ENDPOINT_URL = HOST
    settings.B2_KEY_ID = settings.B2_APPLICATION_KEY = "test"
    settings.B2_VIDEO_BUCKET, settings.B2_THUMBNAIL_BUCKET, settings.B2_WEBCAM_BUCKET = "v", "t", "w"
    admin = User.objects.create_user(email="a@l.test", firebase_uid="link-admin", password="x", role="admin")
    video = Video.objects.create(
        title="V", description="d", category="c", visibility="public", uploader=admin,
        video_url=f"{HOST}/v/ad{STALE}", thumbnail_url=f"{HOST}/t/ad{STALE}",
    )
    WebcamRecording.objects.create(
        video=video, recorder=admin, filename="w.webm", upload_status="completed",
        recording_url=f"{HOST}/w/w.webm{STALE}", thumbnail_url=f"{HOST}/t/w.jpg{STALE}",
    )
    client = APIClient()
    client.force_authenticate(user=admin)
    yield client, video
    cache.clear()


def links(data):
    if isinstance(data, dict):
        for key, value in data.items():
            if key in ("video_url", "thumbnail_url", "recording_url"):
                yield key, value
            else:
                yield from links(value)
    elif isinstance(data, (list, tuple)):
        for item in data:
            yield from links(item)


@pytest.mark.parametrize("path,expected", [
    ("/api/video-feed/", {"thumbnail_url"}),
    ("/api/video/{uuid}/", {"video_url", "thumbnail_url"}),
    ("/api/admin/webcam-recordings/", {"recording_url", "thumbnail_url"}),
    ("/api/video/{id}/emotion/recordings/", {"recording_url", "thumbnail_url"}),
])
def test_api_never_returns_the_stored_link(world, path, expected):
    client, video = world
    response = client.get(path.format(id=video.id, uuid=video.uuid))
    assert response.status_code == 200
    found = list(links(response.json()))
    assert {key for key, _ in found} == expected
    for key, url in found:
        assert "Signature=old" not in url
        assert "X-Amz-Signature=" in url
    for key, url in found:
        if key == "recording_url" or "/t/w.jpg" in url:
            assert "X-Amz-Expires=900" in url
        else:
            assert "X-Amz-Expires=10800" in url
