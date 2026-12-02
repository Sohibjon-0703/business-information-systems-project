"""Layer 1: word + meaning -> one concrete scene description (OpenAI text model)."""

from __future__ import annotations

from ..config import Settings
from ..models import SceneResult
from ..prompts import SCENE_SYSTEM_PROMPT
from . import make_client


def build_scene_input(word: str, definition: str, feedback: list[str] | None = None) -> str:
    text = f"Word: {word.strip()}\nDefinition: {definition.strip()}"
    if feedback:
        problems = "\n".join(f"- {p}" for p in feedback)
        text += (
            "\n\nYour previous scene was rejected for these reasons:\n"
            f"{problems}\nWrite a new scene that fixes them and follows every rule."
        )
    return text


class OpenAISceneGenerator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = None

    def __call__(
        self, word: str, definition: str, feedback: list[str] | None = None
    ) -> SceneResult:
        if self._client is None:
            self._client = make_client(self.settings)
        response = self._client.responses.create(
            model=self.settings.text_model,
            instructions=SCENE_SYSTEM_PROMPT,
            input=build_scene_input(word, definition, feedback),
        )
        usage = getattr(response, "usage", None)
        return SceneResult(
            text=(getattr(response, "output_text", "") or "").strip(),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )
