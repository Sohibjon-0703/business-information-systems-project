"""The curated word list: loading it from data/words.json and reading it from the database."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from .db import utcnow

REQUIRED_FIELDS = ("word", "definition", "example")


def slugify(word: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", word.strip().lower()).strip("-")


def meaning_hash(word: str, definition: str) -> str:
    """Identify one meaning of a word. Whitespace and letter case do not matter."""
    normalised = f"{word.strip().lower()}|{' '.join(definition.lower().split())}"
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:16]


def load_word_file(path: Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = data["words"] if isinstance(data, dict) else data

    words: list[dict] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        missing = [f for f in REQUIRED_FIELDS if not str(entry.get(f, "")).strip()]
        if missing:
            raise ValueError(
                f"Word entry {index} ({entry.get('word')!r}) is missing: {', '.join(missing)}"
            )
        word_id = entry.get("id") or slugify(entry["word"])
        if word_id in seen:
            raise ValueError(f"Duplicate word id in word list: {word_id}")
        seen.add(word_id)
        words.append(
            {
                "id": word_id,
                "word": entry["word"].strip(),
                "part_of_speech": (entry.get("part_of_speech") or "").strip() or None,
                "definition": " ".join(entry["definition"].split()),
                "example": " ".join(entry["example"].split()),
            }
        )
    return words


def sync_words(conn: sqlite3.Connection, words: list[dict]) -> None:
    """Make the database match the word file. Words removed from the file become inactive."""
    now = utcnow()
    conn.execute("UPDATE words SET active = 0")
    for w in words:
        conn.execute(
            """
            INSERT INTO words (id, word, part_of_speech, definition, example,
                               meaning_hash, active, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(id) DO UPDATE SET
                word = excluded.word,
                part_of_speech = excluded.part_of_speech,
                definition = excluded.definition,
                example = excluded.example,
                meaning_hash = excluded.meaning_hash,
                active = 1,
                updated_at = excluded.updated_at
            """,
            (
                w["id"],
                w["word"],
                w["part_of_speech"],
                w["definition"],
                w["example"],
                meaning_hash(w["word"], w["definition"]),
                now,
            ),
        )


def get_word(conn: sqlite3.Connection, word_id: str, *, active_only: bool = True):
    sql = "SELECT * FROM words WHERE id = ?" + (" AND active = 1" if active_only else "")
    return conn.execute(sql, (word_id,)).fetchone()


def list_words_with_images(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Active words, each with the id of its approved image for the current meaning (or NULL)."""
    return conn.execute(
        """
        SELECT w.*, i.id AS image_id
        FROM words w
        LEFT JOIN images i
               ON i.word_id = w.id
              AND i.status = 'approved'
              AND i.meaning_hash = w.meaning_hash
        WHERE w.active = 1
        ORDER BY w.word COLLATE NOCASE
        """
    ).fetchall()


def approved_image(conn: sqlite3.Connection, word: sqlite3.Row):
    return conn.execute(
        "SELECT * FROM images WHERE word_id = ? AND status = 'approved' AND meaning_hash = ?",
        (word["id"], word["meaning_hash"]),
    ).fetchone()


def word_to_dict(row: sqlite3.Row) -> dict:
    """The learner-facing card. 'image' is null when there is no approved image (fallback)."""
    image_id = row["image_id"] if "image_id" in row.keys() else None
    return {
        "id": row["id"],
        "word": row["word"],
        "part_of_speech": row["part_of_speech"],
        "definition": row["definition"],
        "example": row["example"],
        "image": {"id": image_id, "url": f"/images/{image_id}"} if image_id else None,
    }
