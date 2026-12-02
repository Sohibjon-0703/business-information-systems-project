"""Small shared types used by the pipeline and the two layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class SceneResult:
    """Output of Layer 1 (word + meaning -> scene description)."""

    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class ImageResult:
    """Output of Layer 2 (scene -> image)."""

    image_bytes: bytes
    usage: dict | None = None


# Layer 1: (word, definition, feedback from a failed check or None) -> SceneResult
SceneGenerator = Callable[[str, str, "list[str] | None"], SceneResult]
# Layer 2: scene text -> ImageResult
ImageGenerator = Callable[[str], ImageResult]


class GenerationError(RuntimeError):
    """Generation could not produce an image (API error, bad output, missing key...)."""


class BudgetExceeded(GenerationError):
    """Generating another image would exceed the configured budget."""


class SceneRejected(GenerationError):
    """Layer 1 kept producing scenes that failed the automatic checks."""
