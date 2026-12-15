import os
from unittest.mock import patch

import pytest
from django.core.cache import cache

from api.services.storage_service import StorageService

HOST = "https://s3.eu-central-003.backblazeb2.com"


@pytest.fixture
def b2_settings(settings):
    settings.B2_ENDPOINT_URL = HOST
    settings.B2_KEY_ID = "test-key-id"
    settings.B2_APPLICATION_KEY = "test-application-key"
    settings.B2_VIDEO_BUCKET = "ea-videos"
    settings.B2_THUMBNAIL_BUCKET = "ea-thumbs"
    settings.B2_WEBCAM_BUCKET = "ea-webcam"
    return settings


class TestPresignedUrls:
    def test_upload_link_expires_and_stored_url_is_unsigned(self, b2_settings):
        upload, stored = StorageService.get_video_urls("ad_1")
        assert upload.startswith(f"{HOST}/ea-videos/ad_1?")
        assert "X-Amz-Expires=3600" in upload
        assert stored == f"{HOST}/ea-videos/ad_1"
        assert "eu-central-003" in upload.split("X-Amz-Credential=")[1]

    def test_upload_signs_only_host_so_browser_can_set_content_type(self, b2_settings):
        upload, _ = StorageService.get_video_urls("ad_1")
        assert "X-Amz-SignedHeaders=host&" in upload

    def test_thumbnail_key_has_prefix(self, b2_settings):
        upload, _ = StorageService.get_thumbnail_urls("ad_1")
        assert "/ea-thumbs/thumb_ad_1?" in upload

    def test_emotion_urls_use_webcam_bucket(self, b2_settings):
        upload, _ = StorageService.get_emotion_urls("w.webm")
        assert "/ea-webcam/w.webm?" in upload

    def test_space_and_unicode_key_round_trip(self, b2_settings):
        _, view = StorageService.get_emotion_urls("a b/ü+1.webm")
        assert StorageService.parse_object_url(view) == ("ea-webcam", "a b/ü+1.webm")

    def test_recording_view_url_fits_model_column(self, b2_settings):
        b2_settings.B2_KEY_ID = "0" * 25
        b2_settings.B2_THUMBNAIL_BUCKET = "engage-thumbnails-000000"
        name = "webcam-123456-2026-12-15T10-00-00-000Z-abcdefgh.webm"
        _, view = StorageService.get_thumbnail_urls(f"thumb_123456_{name}.jpg")
        assert len(view) <= 500


class TestViewUrls:
    @pytest.fixture(autouse=True)
    def clear_cache(self):
        cache.clear()
        yield
        cache.clear()

    def test_video_link_lasts_three_hours(self, b2_settings):
        url = StorageService.video_view_url(f"{HOST}/ea-videos/ad_1")
        assert url.startswith(f"{HOST}/ea-videos/ad_1?")
        assert "X-Amz-Expires=10800" in url

    def test_recording_link_lasts_fifteen_minutes(self, b2_settings):
        url = StorageService.recording_view_url(f"{HOST}/ea-webcam/w.webm")
        assert "X-Amz-Expires=900" in url

    def test_expired_stored_link_is_replaced(self, b2_settings):
        old = f"{HOST}/ea-videos/ad_1?X-Amz-Expires=172800&X-Amz-Signature=old"
        url = StorageService.video_view_url(old)
        assert "X-Amz-Signature=old" not in url
        assert "X-Amz-Expires=10800" in url

    def test_video_link_is_reused_but_recording_link_is_not(self, b2_settings):
        with patch.object(StorageService, "generate_presigned_url", side_effect=["a", "b", "c"]):
            video = f"{HOST}/ea-videos/ad_1"
            assert [StorageService.video_view_url(video) for _ in range(2)] == ["a", "a"]
            recording = f"{HOST}/ea-webcam/w.webm"
            assert [StorageService.recording_view_url(recording) for _ in range(2)] == ["b", "c"]

    @pytest.mark.parametrize("url", ["https://example.com/v.mp4", "", None])
    def test_non_storage_urls_pass_through(self, b2_settings, url):
        assert StorageService.video_view_url(url) == url

    def test_unconfigured_storage_does_not_break_lists(self, b2_settings):
        b2_settings.B2_KEY_ID = None
        url = f"{HOST}/ea-videos/ad_1"
        assert StorageService.video_view_url(url) == url


class TestConfiguration:
    @pytest.mark.parametrize("name", ["B2_ENDPOINT_URL", "B2_KEY_ID", "B2_APPLICATION_KEY", "B2_WEBCAM_BUCKET"])
    def test_missing_setting_never_falls_back_to_aws(self, b2_settings, name):
        setattr(b2_settings, name, None)
        assert StorageService.is_configured() is False
        with pytest.raises(RuntimeError):
            StorageService.get_client()


class TestObjectAccess:
    @pytest.mark.parametrize("url", [
        "https://acct.blob.core.windows.net/webcam/x.webm?sas",
        "https://example.com/recordings/x.webm",
        "",
        None,
    ])
    def test_foreign_or_empty_url_is_ignored(self, b2_settings, url):
        with patch.object(StorageService, "get_client") as get_client:
            assert StorageService.parse_object_url(url) is None
            assert StorageService.delete_blob_from_url(url) is False
            assert StorageService.download_blob_from_url(url) is None
            assert StorageService.download_blob_to_tempfile(url) is None
            get_client.assert_not_called()

    def test_delete_targets_bucket_and_key(self, b2_settings):
        _, view = StorageService.get_video_urls("ad_1")
        with patch.object(StorageService, "get_client") as get_client:
            assert StorageService.delete_blob_from_url(view) is True
            get_client.return_value.delete_object.assert_called_once_with(Bucket="ea-videos", Key="ad_1")

    def test_download_empty_object_returns_none(self, b2_settings):
        _, view = StorageService.get_emotion_urls("w.webm")
        with patch.object(StorageService, "get_client") as get_client:
            get_client.return_value.head_object.return_value = {"ContentLength": 0}
            assert StorageService.download_blob_from_url(view) is None

    def test_tempfile_contains_streamed_content(self, b2_settings):
        _, view = StorageService.get_emotion_urls("w.webm")
        with patch.object(StorageService, "get_client") as get_client:
            body = get_client.return_value.get_object.return_value.__getitem__.return_value
            body.iter_chunks.return_value = [b"ab", b"cd"]
            path = StorageService.download_blob_to_tempfile(view)
        try:
            with open(path, "rb") as handle:
                assert handle.read() == b"abcd"
        finally:
            os.unlink(path)

    def test_tempfile_removed_on_stream_error(self, b2_settings):
        _, view = StorageService.get_emotion_urls("w.webm")
        with patch.object(StorageService, "get_client") as get_client, patch(
            "api.services.storage_service.os.unlink", wraps=os.unlink
        ) as unlink:
            get_client.return_value.get_object.side_effect = Exception("boom")
            assert StorageService.download_blob_to_tempfile(view) is None
            unlink.assert_called_once()
            assert not os.path.exists(unlink.call_args[0][0])
