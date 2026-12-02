"""SQLite storage: words, generated images (with review status) and a generation log."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
    id              TEXT PRIMARY KEY,
    word            TEXT NOT NULL,
    part_of_speech  TEXT,
    definition      TEXT NOT NULL,
    example         TEXT NOT NULL,
    -- Hash of word + definition. If the definition changes, old images stop being served.
    meaning_hash    TEXT NOT NULL,
    active          INTEGER NOT NULL DEFAULT 1,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS images (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    word_id             TEXT NOT NULL REFERENCES words(id),
    -- Reuse key: meaning + prompt version + image model + quality + size.
    cache_key           TEXT NOT NULL,
    meaning_hash        TEXT NOT NULL,
    source              TEXT NOT NULL CHECK (source IN ('generated', 'uploaded')),
    status              TEXT NOT NULL
                        CHECK (status IN ('pending', 'approved', 'rejected', 'superseded')),
    prompt_version      TEXT,
    text_model          TEXT,
    image_model         TEXT,
    image_quality       TEXT,
    image_size          TEXT,
    scene_text          TEXT,
    file_path           TEXT NOT NULL,
    scene_seconds       REAL,
    image_seconds       REAL,
    text_input_tokens   INTEGER,
    text_output_tokens  INTEGER,
    image_usage_json    TEXT,
    est_cost_usd        REAL NOT NULL DEFAULT 0,
    view_count          INTEGER NOT NULL DEFAULT 0,
    review_note         TEXT,
    created_at          TEXT NOT NULL,
    reviewed_at         TEXT
);

-- Duplicate prevention: at most one live (pending or approved) image per reuse key.
CREATE UNIQUE INDEX IF NOT EXISTS ux_images_live_key
    ON images(cache_key) WHERE status IN ('pending', 'approved');

-- A word shows at most one approved image at a time.
CREATE UNIQUE INDEX IF NOT EXISTS ux_images_one_approved
    ON images(word_id) WHERE status = 'approved';

CREATE TABLE IF NOT EXISTS generation_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    word_id       TEXT NOT NULL,
    cache_key     TEXT NOT NULL,
    outcome       TEXT NOT NULL
                  CHECK (outcome IN ('generated', 'reused', 'failed', 'budget_blocked')),
    image_id      INTEGER,
    error         TEXT,
    seconds       REAL,
    est_cost_usd  REAL NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a connection, commit on success, roll back on any exception."""
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()
