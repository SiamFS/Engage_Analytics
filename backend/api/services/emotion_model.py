import json
from functools import lru_cache
from typing import Dict, List

from django.conf import settings


@lru_cache(maxsize=1)
def load_emotion_model():
    try:
        import onnxruntime
    except ImportError as exc:
        raise RuntimeError(
            "onnxruntime is not installed; run: pip install -r requirements-analysis.txt"
        ) from exc
    from huggingface_hub import hf_hub_download

    def fetch(name: str) -> str:
        return hf_hub_download(
            settings.HF_EMOTION_MODEL, name, revision=settings.HF_EMOTION_MODEL_REVISION, token=False
        )

    with open(fetch("onnx/config.json"), encoding="utf-8") as handle:
        id2label = json.load(handle)["id2label"]
    session = onnxruntime.InferenceSession(
        fetch("onnx/model.onnx"), providers=["CPUExecutionProvider"]
    )
    return session, [id2label[str(i)] for i in range(len(id2label))]


def classify_face(face_image) -> List[Dict]:
    import numpy as np
    from PIL import Image

    session, labels = load_emotion_model()
    resized = face_image.convert("RGB").resize((224, 224), Image.BILINEAR)
    pixels = (np.asarray(resized, dtype=np.float32) / 255.0 - 0.5) / 0.5
    logits = session.run(None, {"pixel_values": pixels.transpose(2, 0, 1)[None]})[0][0]
    scores = np.exp(logits - logits.max())
    scores = scores / scores.sum()
    return [{"label": label, "score": float(score)} for label, score in zip(labels, scores)]
