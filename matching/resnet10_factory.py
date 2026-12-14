"""Factory for the project's default ResNet-10T image encoder."""

from __future__ import annotations

import os
from io import BytesIO
from threading import Lock
from typing import Any


class TimmResNet10Encoder:
    """Lazy-loaded ImageNet ResNet-10T pooled-feature encoder.

    ``timm`` supplies the checkpoint-specific resize, crop, interpolation, and
    normalization config. Model weights are cached by Hugging Face Hub after
    the first successful load.
    """

    def __init__(self, model_id: str | None = None) -> None:
        self.model_id = model_id or os.getenv(
            "RESNET10_MODEL_ID", "hf-hub:timm/resnet10t.c3_in1k@fef8ff3"
        )
        self._model: Any | None = None
        self._transform: Any | None = None
        self._torch: Any | None = None
        self._load_lock = Lock()

    def _load(self) -> None:
        if self._model is not None:
            return
        with self._load_lock:
            if self._model is not None:
                return
            try:
                import timm
                import torch
                from timm.data import create_transform, resolve_model_data_config
            except ImportError as exc:  # pragma: no cover - optional deployment dependency
                raise RuntimeError(
                    "Install matching image dependencies with `python3 -m pip install -r "
                    "ebay_negotiation_agent/requirements-image.txt`"
                ) from exc

            model = timm.create_model(self.model_id, pretrained=True, num_classes=0)
            model.eval().cpu()
            config = resolve_model_data_config(model)
            transform = create_transform(**config, is_training=False)
            self._model = model
            self._transform = transform
            self._torch = torch

    def __call__(self, image_bytes: bytes) -> list[float]:
        self._load()
        from PIL import Image

        with Image.open(BytesIO(image_bytes)) as image:
            image_tensor = self._transform(image.convert("RGB")).unsqueeze(0)
        with self._torch.inference_mode():
            vector = self._model(image_tensor).squeeze(0).float().cpu()
        return [float(value) for value in vector.tolist()]


def build_encoder() -> TimmResNet10Encoder:
    """Return the encoder callable expected by ``ResNet10ImageProvider``."""

    return TimmResNet10Encoder()
