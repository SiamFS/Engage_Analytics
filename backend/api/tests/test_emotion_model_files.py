import hashlib
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.core.management import call_command

from api.models import Notification, User
from api.services import emotion_model_files as files
from api.services import EmotionAnalysisService

GOOD = b"the real model"


@pytest.fixture
def model_dir(settings, tmp_path):
    settings.EMOTION_MODEL_DIR = str(tmp_path / "model")
    settings.GITHUB_REPO = "o/r"
    with patch.dict(files.FILE_HASHES, {"model.onnx": hashlib.sha256(GOOD).hexdigest()}):
        yield tmp_path / "model"


def answer(content):
    response = MagicMock()
    response.__enter__.return_value = response
    response.iter_content.return_value = [content]
    return response


class TestModelFile:
    def test_uses_our_copy_first(self, model_dir):
        with patch.object(files.requests, "get", return_value=answer(GOOD)) as get:
            path = files.model_file("model.onnx")
        assert open(path, "rb").read() == GOOD
        assert get.call_count == 1
        assert get.call_args.args[0] == (
            f"https://github.com/o/r/releases/download/{files.RELEASE_TAG}/model.onnx"
        )

    def test_saved_file_is_not_downloaded_again(self, model_dir):
        model_dir.mkdir()
        (model_dir / "model.onnx").write_bytes(GOOD)
        with patch.object(files.requests, "get") as get:
            files.model_file("model.onnx")
        get.assert_not_called()

    @pytest.mark.parametrize("first", [answer(b"broken"), requests.ConnectionError("x")])
    def test_falls_back_to_hugging_face(self, model_dir, first):
        with patch.object(files.requests, "get", side_effect=[first, answer(GOOD)]) as get:
            path = files.model_file("model.onnx")
        assert open(path, "rb").read() == GOOD
        assert get.call_args.args[0] == (
            f"https://huggingface.co/{files.MODEL_NAME}/resolve/{files.MODEL_REVISION}/onnx/model.onnx"
        )

    def test_damaged_saved_file_is_replaced(self, model_dir):
        model_dir.mkdir()
        (model_dir / "model.onnx").write_bytes(b"half a file")
        with patch.object(files.requests, "get", return_value=answer(GOOD)):
            path = files.model_file("model.onnx")
        assert open(path, "rb").read() == GOOD

    def test_never_uses_a_file_with_the_wrong_fingerprint(self, model_dir):
        with patch.object(files.requests, "get", side_effect=[answer(b"a"), answer(b"b")]):
            with pytest.raises(RuntimeError):
                files.model_file("model.onnx")
        assert list(model_dir.iterdir()) == []


def hub(sha):
    response = MagicMock()
    response.json.return_value = {
        "siblings": [{"rfilename": "README.md"}, {"rfilename": "onnx/model.onnx", "lfs": {"sha256": sha}}]
    }
    return response


@pytest.mark.django_db
class TestModelUpdate:
    @pytest.fixture(autouse=True)
    def admin(self):
        return User.objects.create_user(email="a@files.test", firebase_uid="files-admin", password="x", role="admin")

    def test_same_model_tells_nobody(self):
        with patch.object(files.requests, "get", return_value=hub(files.FILE_HASHES["model.onnx"])):
            files.notify_if_model_changed()
        assert not Notification.objects.exists()

    def test_new_model_is_announced_once(self):
        with patch.object(files.requests, "get", return_value=hub("new")):
            files.notify_if_model_changed()
            files.notify_if_model_changed()
        assert Notification.objects.get().data["model_sha256"] == "new"

    @pytest.mark.parametrize("problem", [
        {"side_effect": requests.ConnectionError("x")},
        {"return_value": MagicMock(json=MagicMock(return_value={}))},
        {"return_value": MagicMock(json=MagicMock(side_effect=ValueError("not json")))},
    ])
    def test_problem_while_checking_is_ignored(self, problem):
        with patch.object(files.requests, "get", **problem):
            files.notify_if_model_changed()
        assert not Notification.objects.exists()

    def test_daily_command_checks_for_a_new_model(self):
        with patch.object(EmotionAnalysisService, "_load_model"), patch.object(
            files.requests, "get", return_value=hub("new")
        ):
            call_command("run_emotion_analysis")
        assert Notification.objects.filter(data__model_sha256="new").count() == 1
