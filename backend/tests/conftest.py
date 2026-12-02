"""Shared test fixtures. Tests use fake layers: they never call OpenAI or spend money."""

from __future__ import annotations

import json

import pytest

from app.config import Settings
from app.db import init_db, transaction
from app import catalog
from app.models import ImageResult, SceneResult

PNG = b"\x89PNG\r\n\x1a\n" + b"fake image bytes"

# 87 words, mentions none of the test words.
GOOD_SCENE = (
    "In a small kitchen at dusk, a tall glass of water sits right at the edge of a wooden "
    "table, already tilted past its balance point, with the first stream of water arcing "
    "toward the tiled floor. A young man across the room stretches one arm toward it, but "
    "his fingers are still a full metre away. A cat on the windowsill watches calmly. Warm "
    "lamplight falls across the table, showing the wet trail where the glass slid and the "
    "small puddle already forming on the floor below."
)

TEST_WORDS = [
    ("inevitable", "adjective", "Certain to happen; impossible to avoid.",
     "Flooding was inevitable once the river rose."),
    ("reluctant", "adjective", "Unwilling or hesitant to do something.",
     "She was reluctant to lend her bike."),
    ("consistent", "adjective", "Acting the same reliable way over time.",
     "His consistent practice paid off."),
    ("candid", "adjective", "Honest and direct.", "My coach gave me a candid opinion."),
    ("hesitate", "verb", "To pause before acting because of doubt.",
     "She hesitated at the edge of the diving board."),
]


class FakeScene:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[tuple[str, list[str] | None]] = []

    def __call__(self, word, definition, feedback=None):
        self.calls.append((word, feedback))
        text = self.responses.pop(0) if self.responses else GOOD_SCENE
        return SceneResult(text=text, input_tokens=100, output_tokens=120)


class FakeImage:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    def __call__(self, scene):
        self.calls.append(scene)
        if self.fail:
            raise RuntimeError("simulated API outage")
        return ImageResult(image_bytes=PNG, usage={"output_tokens": 1000})


def write_words(path, words=TEST_WORDS) -> None:
    path.write_text(
        json.dumps(
            {"words": [
                {"word": w, "part_of_speech": p, "definition": d, "example": e}
                for w, p, d, e in words
            ]}
        ),
        encoding="utf-8",
    )


@pytest.fixture
def settings(tmp_path) -> Settings:
    words_file = tmp_path / "words.json"
    write_words(words_file)
    s = Settings(
        openai_api_key=None,
        admin_token="test-admin-token",
        storage_dir=tmp_path / "storage",
        words_file=words_file,
        budget_usd=1.0,
        est_cost_per_image_usd=0.20,
        rate_limit_per_minute=0,
    )
    init_db(s.db_path)
    with transaction(s.db_path) as conn:
        catalog.sync_words(conn, catalog.load_word_file(words_file))
    return s
