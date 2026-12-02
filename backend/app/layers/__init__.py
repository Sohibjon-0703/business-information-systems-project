"""The two OpenAI layers. The API key stays on the server; the mobile app never sees it."""

from __future__ import annotations

from openai import OpenAI

from ..config import Settings
from ..models import GenerationError


def make_client(settings: Settings) -> OpenAI:
    if not settings.openai_api_key:
        raise GenerationError("OPENAI_API_KEY is not set, so new images cannot be generated.")
    return OpenAI(api_key=settings.openai_api_key, timeout=180, max_retries=2)
