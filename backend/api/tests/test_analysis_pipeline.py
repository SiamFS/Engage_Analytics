import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from api.models import EmotionFrame, Notification, User, Video, VideoEmotionSummary, WebcamRecording
from api.services import EmotionAnalysisService as Service
from api.services import WebcamUploadService

CHROME_RECORDING = Path(__file__).parent / "fixtures" / "chrome_recording.webm"


def make_user(role, name):
    return User.objects.create_user(email=f"{name}@an.test", firebase_uid=f"an-{name}", password="x", role=role)


@pytest.fixture
def video(db):
    return Video.objects.create(
        title="Ad", uploader=make_user("company", "c"), visibility="public", video_url="https://x.test/v/ad"
    )


@pytest.fixture
def viewer(db):
    return make_user("user", "v")


def record(video, viewer, **fields):
    return WebcamRecording.objects.create(
        video=video, recorder=viewer, filename="f", recording_url="https://x.test/w/f",
        **{"upload_status": "completed", **fields},
    )


def add_frames(recording, *frames):
    for second, scores in frames:
        dominant = max(scores, key=scores.get)
        EmotionFrame.objects.create(
            recording=recording, video=recording.video, viewer=recording.recorder,
            t_seconds=second, dominant=dominant, confidence=scores[dominant], **scores,
        )


def run(faces=((0.0, "a"), (1.0, "b")), classify=None, trigger="cron", download="path"):
    result = classify or (lambda _: [{"label": "happy", "score": 1.0}])
    with patch.object(Service, "_load_model"), patch.object(
        Service, "_download_recording", return_value=download
    ), patch.object(Service, "_extract_faces", return_value=list(faces)), patch.object(
        Service, "_classify_face", side_effect=result
    ), patch.object(WebcamUploadService, "generate_thumbnail") as thumbnail:
        log = Service.run(trigger=trigger)
    return log, thumbnail


class TestReadingFrames:
    def test_real_chrome_recording_gives_one_frame_per_second(self, tmp_path):
        path = tmp_path / "r.webm"
        shutil.copy(CHROME_RECORDING, path)
        times = [t for t, _ in Service._read_frames(str(path), 1)]
        assert len(times) == 6
        assert all(abs(t - second) < 0.15 for second, t in enumerate(times))

    def test_recording_without_a_person_gives_no_faces(self, tmp_path):
        path = tmp_path / "r.webm"
        shutil.copy(CHROME_RECORDING, path)
        assert Service._extract_faces(str(path), 1) == []

    def test_unreadable_file_is_an_error(self, tmp_path):
        path = tmp_path / "r.webm"
        path.write_bytes(b"not a video" * 100)
        with pytest.raises(ValueError):
            list(Service._read_frames(str(path), 1))


class TestFaceCrop:
    def test_crop_is_square_and_stays_inside_the_picture(self):
        import numpy as np

        frame = np.zeros((480, 640, 3), np.uint8)
        for box in ((300, 200, 100, 140), (0, 0, 80, 100), (600, 400, 40, 80), (0, 0, 640, 480)):
            height, width = Service._crop_face(frame, box).shape[:2]
            assert height == width > 0

    def test_keeps_following_the_same_person(self):
        left, right = (50, 100, 100, 100), (400, 100, 110, 110)
        assert Service._choose_face([left, right], None) == right
        assert Service._choose_face([left, right], left) == left

    def test_small_background_face_is_not_followed(self):
        small, large = (50, 100, 20, 20), (400, 100, 110, 110)
        assert Service._choose_face([small, large], small) == large


class TestAdTime:
    def test_maps_recording_time_to_ad_time(self):
        time_map = [[0, 2.0], [5.0, 12.0]]
        assert [Service._ad_time(time_map, t) for t in (0, 3, 5, 6)] == [2.0, 5.0, 12.0, 13.0]
        assert Service._ad_time([], 4) == 4

    def test_frames_are_saved_with_ad_time(self, video, viewer):
        recording = record(video, viewer, time_map=[[0, 3.0]])
        run()
        assert list(recording.emotion_frames.values_list("t_seconds", flat=True)) == [3.0, 4.0]

    def test_rewinding_does_not_break_saving(self, video, viewer):
        recording = record(video, viewer, time_map=[[0, 0], [1.0, 0]])
        run()
        recording.refresh_from_db()
        assert (recording.analysis_status, recording.emotion_frames.count()) == ("completed", 1)


class TestResults:
    def test_no_face_tells_the_viewer_and_keeps_thumbnail(self, video, viewer):
        recording = record(video, viewer)
        _, thumbnail = run(faces=())
        recording.refresh_from_db()
        assert recording.analysis_status == "completed"
        assert "face" in Notification.objects.get(recipient=viewer).title.lower()
        thumbnail.assert_called_once()

    def test_broken_thumbnail_does_not_stop_the_analysis(self, video, viewer):
        recording = record(video, viewer)
        assert WebcamUploadService.generate_thumbnail(recording, b"not a path") is False

    def test_unknown_labels_fail_instead_of_saving_a_guess(self, video, viewer):
        recording = record(video, viewer)
        run(classify=lambda _: [{"label": "LABEL_0", "score": 1.0}])
        recording.refresh_from_db()
        assert (recording.analysis_status, EmotionFrame.objects.count()) == ("failed", 0)


class TestRetries:
    def test_daily_run_retries_a_failure_up_to_three_times(self, video, viewer):
        recording = record(video, viewer)
        totals = [run(download=None)[0].total for _ in range(4)]
        recording.refresh_from_db()
        assert totals == [1, 1, 1, 0]
        assert (recording.analysis_status, recording.analysis_attempts) == ("failed", 3)

    def test_recording_that_keeps_crashing_the_job_is_given_up(self, video, viewer):
        recording = record(video, viewer, analysis_attempts=3)
        assert run()[0].total == 0
        recording.refresh_from_db()
        assert recording.analysis_status == "failed"

    def test_admin_can_always_try_again(self, video, viewer):
        recording = record(video, viewer, analysis_status="failed", analysis_attempts=3)
        run(trigger="manual")
        recording.refresh_from_db()
        assert recording.analysis_status == "completed"


class TestFairSummary:
    def test_every_viewer_counts_equally(self, video, viewer):
        other = make_user("user", "o")
        add_frames(record(video, viewer), *[(t, {"happy": 1.0}) for t in range(9)])
        add_frames(record(video, viewer), *[(t, {"happy": 1.0}) for t in range(9)])
        add_frames(record(video, other), (0, {"sad": 1.0}))
        Service._aggregate_video(video.id)
        summary = VideoEmotionSummary.objects.get(video=video)
        assert (summary.distribution["happy"], summary.distribution["sad"]) == (0.5, 0.5)
        assert (summary.timeline[0]["happy"], summary.timeline[0]["sad"]) == (0.5, 0.5)
        assert summary.analyzed_recordings == 3

    def test_weak_guesses_are_left_out(self, video, viewer):
        add_frames(record(video, viewer), (0, {"happy": 0.9}), (1, {"sad": 0.25, "angry": 0.2}))
        Service._aggregate_video(video.id)
        summary = VideoEmotionSummary.objects.get(video=video)
        assert (summary.total_frames, summary.distribution["sad"]) == (1, 0)

    def test_deleting_a_recording_updates_the_chart(self, video, viewer, django_capture_on_commit_callbacks):
        first, second = record(video, viewer), record(video, make_user("user", "o"))
        add_frames(first, (0, {"happy": 1.0}))
        add_frames(second, (0, {"sad": 1.0}))
        Service._aggregate_video(video.id)
        with django_capture_on_commit_callbacks(execute=True):
            first.delete()
        assert VideoEmotionSummary.objects.get(video=video).distribution["happy"] == 0
        with django_capture_on_commit_callbacks(execute=True):
            second.delete()
        assert not VideoEmotionSummary.objects.filter(video=video).exists()

    def test_deleting_a_video_with_recordings_works(self, video, viewer, django_capture_on_commit_callbacks):
        add_frames(record(video, viewer), (0, {"happy": 1.0}))
        with django_capture_on_commit_callbacks(execute=True):
            video.delete()
        assert not VideoEmotionSummary.objects.exists()
