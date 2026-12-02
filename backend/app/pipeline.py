"""The two-layer generation pipeline with image reuse.

ensure_image(word_id):
  1. Look for a reusable image (same reuse key, or an approved image for this meaning).
     If found, return it: no API call and no cost.
  2. Refuse if the estimated spend would pass the budget.
  3. Layer 1: word + definition -> scene. Check the scene; retry once with feedback.
  4. Layer 2: scene -> image.
  5. Save the file and its details with status 'pending' (a human must approve it before
     learners see it). Every attempt, including reuse and failures, goes in generation_log.

The two layers are passed in as plain callables, so tests can use fakes that cost nothing.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import catalog
from .config import Settings
from .db import transaction, utcnow
from .models import (
    BudgetExceeded,
    GenerationError,
    ImageGenerator,
    SceneGenerator,
    SceneRejected,
    SceneResult,
)
from .prompts import PROMPT_VERSION
from .scene_check import check_scene


def make_cache_key(meaning_hash: str, settings: Settings) -> str:
    raw = "|".join(
        [
            meaning_hash,
            PROMPT_VERSION,
            settings.image_model,
            settings.image_quality,
            settings.image_size,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def total_spent(conn: sqlite3.Connection) -> float:
    return conn.execute("SELECT COALESCE(SUM(est_cost_usd), 0) FROM generation_log").fetchone()[0]


@dataclass
class GenerationOutcome:
    outcome: str  # 'generated' or 'reused'
    image_id: int


class ImageService:
    MAX_SCENE_ATTEMPTS = 2

    def __init__(
        self,
        settings: Settings,
        scene_generator: SceneGenerator,
        image_generator: ImageGenerator,
    ) -> None:
        self.settings = settings
        self.scene_generator = scene_generator
        self.image_generator = image_generator
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # -- public -----------------------------------------------------------------------

    def find_reusable(self, conn: sqlite3.Connection, word: sqlite3.Row):
        """An existing image that makes generation unnecessary, or None."""
        key = make_cache_key(word["meaning_hash"], self.settings)
        live = conn.execute(
            "SELECT * FROM images WHERE cache_key = ? AND status IN ('pending', 'approved')",
            (key,),
        ).fetchone()
        return live if live is not None else catalog.approved_image(conn, word)

    def ensure_image(self, word_id: str) -> GenerationOutcome:
        db = self.settings.db_path
        with transaction(db) as conn:
            word = catalog.get_word(conn, word_id)
        if word is None:
            raise LookupError(f"Unknown word: {word_id}")

        key = make_cache_key(word["meaning_hash"], self.settings)
        # One generation per key at a time inside this process; the unique index on
        # images(cache_key) is the backstop across processes.
        with self._lock_for(key):
            reuse_id: int | None = None
            blocked: str | None = None
            with transaction(db) as conn:
                existing = self.find_reusable(conn, word)
                if existing is not None:
                    reuse_id = existing["id"]
                    self._log(conn, word_id, key, "reused", image_id=reuse_id)
                else:
                    spent = total_spent(conn)
                    if spent + self.settings.est_cost_per_image_usd > self.settings.budget_usd:
                        blocked = (
                            f"Budget reached: estimated spend ${spent:.2f} of "
                            f"${self.settings.budget_usd:.2f}."
                        )
                        self._log(conn, word_id, key, "budget_blocked", error=blocked)

            if reuse_id is not None:
                return GenerationOutcome("reused", reuse_id)
            if blocked is not None:
                raise BudgetExceeded(blocked)
            return self._generate(word, key)

    # -- internals --------------------------------------------------------------------

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _make_scene(self, word: sqlite3.Row) -> tuple[SceneResult, float]:
        started = time.perf_counter()
        feedback: list[str] | None = None
        input_tokens = output_tokens = 0
        for _ in range(self.MAX_SCENE_ATTEMPTS):
            result = self.scene_generator(word["word"], word["definition"], feedback)
            input_tokens += result.input_tokens or 0
            output_tokens += result.output_tokens or 0
            problems = check_scene(result.text, word["word"])
            if not problems:
                scene = SceneResult(result.text.strip(), input_tokens, output_tokens)
                return scene, time.perf_counter() - started
            feedback = problems
        raise SceneRejected(
            f"Scene failed the automatic checks {self.MAX_SCENE_ATTEMPTS} times: "
            + " ".join(feedback or [])
        )

    def _generate(self, word: sqlite3.Row, key: str) -> GenerationOutcome:
        db = self.settings.db_path
        started = time.perf_counter()
        try:
            scene, scene_seconds = self._make_scene(word)
            image_started = time.perf_counter()
            image = self.image_generator(scene.text)
            image_seconds = time.perf_counter() - image_started
            if not image.image_bytes:
                raise GenerationError("The image model returned no image data.")
        except Exception as exc:
            with transaction(db) as conn:
                self._log(
                    conn,
                    word["id"],
                    key,
                    "failed",
                    error=f"{type(exc).__name__}: {exc}",
                    seconds=time.perf_counter() - started,
                )
            if isinstance(exc, GenerationError):
                raise
            raise GenerationError(str(exc)) from exc

        relative = Path(word["id"]) / f"{key[:12]}-{uuid.uuid4().hex[:8]}.png"
        absolute = self.settings.images_dir / relative
        absolute.parent.mkdir(parents=True, exist_ok=True)
        absolute.write_bytes(image.image_bytes)

        cost = self.settings.est_cost_per_image_usd
        with transaction(db) as conn:
            cursor = conn.execute(
                """
                INSERT INTO images (
                    word_id, cache_key, meaning_hash, source, status, prompt_version,
                    text_model, image_model, image_quality, image_size, scene_text,
                    file_path, scene_seconds, image_seconds, text_input_tokens,
                    text_output_tokens, image_usage_json, est_cost_usd, created_at
                ) VALUES (?, ?, ?, 'generated', 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    word["id"],
                    key,
                    word["meaning_hash"],
                    PROMPT_VERSION,
                    self.settings.text_model,
                    self.settings.image_model,
                    self.settings.image_quality,
                    self.settings.image_size,
                    scene.text,
                    relative.as_posix(),
                    round(scene_seconds, 3),
                    round(image_seconds, 3),
                    scene.input_tokens,
                    scene.output_tokens,
                    json.dumps(image.usage) if image.usage else None,
                    cost,
                    utcnow(),
                ),
            )
            image_id = cursor.lastrowid
            self._log(
                conn,
                word["id"],
                key,
                "generated",
                image_id=image_id,
                seconds=time.perf_counter() - started,
                est_cost_usd=cost,
            )
        return GenerationOutcome("generated", image_id)

    @staticmethod
    def _log(
        conn: sqlite3.Connection,
        word_id: str,
        key: str,
        outcome: str,
        *,
        image_id: int | None = None,
        error: str | None = None,
        seconds: float | None = None,
        est_cost_usd: float = 0.0,
    ) -> None:
        conn.execute(
            """
            INSERT INTO generation_log
                (word_id, cache_key, outcome, image_id, error, seconds, est_cost_usd, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                word_id,
                key,
                outcome,
                image_id,
                error,
                round(seconds, 3) if seconds is not None else None,
                est_cost_usd,
                utcnow(),
            ),
        )
