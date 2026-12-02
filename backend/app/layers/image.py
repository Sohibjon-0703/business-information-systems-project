"""Layer 2: scene description -> illustration (OpenAI image model)."""

from __future__ import annotations

import base64

from ..config import Settings
from ..models import GenerationError, ImageResult
from ..prompts import build_image_prompt
from . import make_client


class OpenAIImageGenerator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = None

    def __call__(self, scene: str) -> ImageResult:
        if self._client is None:
            self._client = make_client(self.settings)
        response = self._client.images.generate(
            model=self.settings.image_model,
            prompt=build_image_prompt(scene),
            size=self.settings.image_size,
            quality=self.settings.image_quality,
            n=1,
        )
        b64 = response.data[0].b64_json if response.data else None
        if not b64:
            raise GenerationError("The image model returned no image data.")

        usage = getattr(response, "usage", None)
        if usage is not None and hasattr(usage, "model_dump"):
            usage = usage.model_dump()
        return ImageResult(image_bytes=base64.b64decode(b64), usage=usage or None)
