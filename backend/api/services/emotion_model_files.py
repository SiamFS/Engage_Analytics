import hashlib
import logging
from pathlib import Path
from typing import Optional

import requests
from django.conf import settings

from api.models import Notification
from api.services.notification_service import NotificationService

logger = logging.getLogger(__name__)

MODEL_NAME = "trpakov/vit-face-expression"
MODEL_REVISION = "ef0bc6fc34241b6587e7e009e7711357be28c024"
RELEASE_TAG = "emotion-model-v1"
FILE_HASHES = {
    "model.onnx": "e279a0eec58bba13c563598268768560c550c6e247676a2cb06bab644b39158a",
    "config.json": "5e8265589bf1b0c6f482cb4f7359fe787de3999e08d05d78edc15e86d8af28f4",
}
CHUNK_SIZE = 1024 * 1024


def _has_hash(path: Path, expected: str) -> bool:
    if not path.exists():
        return False
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected


def _download(url: str, path: Path) -> None:
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        with open(path, "wb") as handle:
            for chunk in response.iter_content(CHUNK_SIZE):
                handle.write(chunk)


def model_file(name: str) -> str:
    expected = FILE_HASHES[name]
    target = Path(settings.EMOTION_MODEL_DIR) / name
    if _has_hash(target, expected):
        return str(target)

    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{name}.part")
    sources = (
        f"https://github.com/{settings.GITHUB_REPO}/releases/download/{RELEASE_TAG}/{name}",
        f"https://huggingface.co/{MODEL_NAME}/resolve/{MODEL_REVISION}/onnx/{name}",
    )
    try:
        for url in sources:
            try:
                _download(url, partial)
            except requests.RequestException as exc:
                logger.warning(f"Could not download {url}: {exc}")
                continue
            if _has_hash(partial, expected):
                partial.replace(target)
                return str(target)
            logger.warning(f"The file at {url} is not the expected model")
    finally:
        partial.unlink(missing_ok=True)
    raise RuntimeError(f"Could not download the emotion model file {name}")


def _latest_model_hash() -> Optional[str]:
    response = requests.get(
        f"https://huggingface.co/api/models/{MODEL_NAME}", params={"blobs": "true"}, timeout=15
    )
    response.raise_for_status()
    for item in response.json().get("siblings", []):
        if item.get("rfilename") == "onnx/model.onnx":
            return (item.get("lfs") or {}).get("sha256")
    return None


def notify_if_model_changed() -> None:
    try:
        latest = _latest_model_hash()
    except (requests.RequestException, ValueError) as exc:
        logger.warning(f"Could not check for a new emotion model: {exc}")
        return
    if not latest or latest == FILE_HASHES["model.onnx"]:
        return
    if Notification.objects.filter(data__model_sha256=latest).exists():
        return
    NotificationService.notify_admins(
        notification_type="system_announcement",
        title="New emotion model available",
        message=(
            f"{MODEL_NAME} was updated. Your site still uses the old version. "
            "Test the new one before you switch, because scores can change."
        ),
        data={"model_sha256": latest},
    )
