"""Teacher/administrator actions on images, and the numbers needed for RQ3."""

from __future__ import annotations

import sqlite3
import statistics
import uuid
from pathlib import Path

from . import catalog
from .config import Settings
from .db import transaction, utcnow
from .pipeline import total_spent

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

IMAGE_COLUMNS = """
    i.id, i.word_id, w.word, w.definition, i.source, i.status, i.prompt_version,
    i.text_model, i.image_model, i.image_quality, i.image_size, i.scene_text, i.file_path,
    i.scene_seconds, i.image_seconds, i.text_input_tokens, i.text_output_tokens,
    i.image_usage_json, i.est_cost_usd, i.view_count, i.review_note, i.created_at,
    i.reviewed_at, (i.meaning_hash = w.meaning_hash) AS current_meaning
"""


def _image_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["current_meaning"] = bool(data["current_meaning"])
    return data


def get_image(settings: Settings, image_id: int) -> dict | None:
    with transaction(settings.db_path) as conn:
        row = conn.execute(
            f"SELECT {IMAGE_COLUMNS} FROM images i JOIN words w ON w.id = i.word_id WHERE i.id = ?",
            (image_id,),
        ).fetchone()
    return _image_dict(row) if row else None


def list_images(
    settings: Settings, *, status: str | None = None, word_id: str | None = None
) -> list[dict]:
    sql = f"SELECT {IMAGE_COLUMNS} FROM images i JOIN words w ON w.id = i.word_id WHERE 1 = 1"
    params: list = []
    if status:
        sql += " AND i.status = ?"
        params.append(status)
    if word_id:
        sql += " AND i.word_id = ?"
        params.append(word_id)
    sql += " ORDER BY i.id"
    with transaction(settings.db_path) as conn:
        return [_image_dict(r) for r in conn.execute(sql, params).fetchall()]


def approve_image(settings: Settings, image_id: int, note: str | None = None) -> dict:
    """Make this the word's shown image. Any previously approved image becomes 'superseded'."""
    now = utcnow()
    with transaction(settings.db_path) as conn:
        image = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        if image is None:
            raise LookupError(f"Unknown image: {image_id}")
        word = catalog.get_word(conn, image["word_id"], active_only=False)
        if image["meaning_hash"] != word["meaning_hash"]:
            raise ValueError(
                "This image was made for an older definition of the word; generate a new one."
            )
        if image["status"] != "approved":
            conn.execute(
                "UPDATE images SET status = 'superseded', reviewed_at = ? "
                "WHERE word_id = ? AND status = 'approved'",
                (now, image["word_id"]),
            )
            try:
                conn.execute(
                    "UPDATE images SET status = 'approved', reviewed_at = ?, review_note = ? "
                    "WHERE id = ?",
                    (now, note, image_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(
                    "Another pending or approved image has the same reuse key. "
                    "Reject that one first."
                ) from exc
    return get_image(settings, image_id)


def reject_image(settings: Settings, image_id: int, note: str | None = None) -> dict:
    """Hide an image from learners. The word falls back to definition-only until replaced."""
    with transaction(settings.db_path) as conn:
        updated = conn.execute(
            "UPDATE images SET status = 'rejected', reviewed_at = ?, review_note = ? WHERE id = ?",
            (utcnow(), note, image_id),
        ).rowcount
    if not updated:
        raise LookupError(f"Unknown image: {image_id}")
    return get_image(settings, image_id)


def replace_with_upload(
    settings: Settings, word_id: str, data: bytes, note: str | None = None
) -> dict:
    """A teacher supplies their own picture. It is approved immediately."""
    if data.startswith(PNG_MAGIC):
        suffix = ".png"
    elif data.startswith(JPEG_MAGIC):
        suffix = ".jpg"
    else:
        raise ValueError("Only PNG or JPEG images can be uploaded.")

    now = utcnow()
    with transaction(settings.db_path) as conn:
        word = catalog.get_word(conn, word_id)
        if word is None:
            raise LookupError(f"Unknown word: {word_id}")
        relative = Path(word_id) / f"upload-{uuid.uuid4().hex[:12]}{suffix}"
        absolute = settings.images_dir / relative
        absolute.parent.mkdir(parents=True, exist_ok=True)
        absolute.write_bytes(data)
        conn.execute(
            "UPDATE images SET status = 'superseded', reviewed_at = ? "
            "WHERE word_id = ? AND status = 'approved'",
            (now, word_id),
        )
        image_id = conn.execute(
            """
            INSERT INTO images (word_id, cache_key, meaning_hash, source, status, file_path,
                                review_note, created_at, reviewed_at)
            VALUES (?, ?, ?, 'uploaded', 'approved', ?, ?, ?, ?)
            """,
            (
                word_id,
                f"upload-{uuid.uuid4().hex}",
                word["meaning_hash"],
                relative.as_posix(),
                note,
                now,
                now,
            ),
        ).lastrowid
    return get_image(settings, image_id)


def _summary(values: list[float]) -> dict | None:
    if not values:
        return None
    return {
        "count": len(values),
        "mean": round(statistics.mean(values), 2),
        "median": round(statistics.median(values), 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
    }


def stats(settings: Settings) -> dict:
    with transaction(settings.db_path) as conn:
        images_by_status = {
            r[0]: r[1]
            for r in conn.execute("SELECT status, COUNT(*) FROM images GROUP BY status")
        }
        requests_by_outcome = {
            r[0]: r[1]
            for r in conn.execute("SELECT outcome, COUNT(*) FROM generation_log GROUP BY outcome")
        }
        spent = total_spent(conn)
        timings = conn.execute(
            "SELECT scene_seconds, image_seconds FROM images WHERE source = 'generated'"
        ).fetchall()
        tokens = conn.execute(
            "SELECT COALESCE(SUM(text_input_tokens), 0), COALESCE(SUM(text_output_tokens), 0) "
            "FROM images"
        ).fetchone()
        views = conn.execute("SELECT COALESCE(SUM(view_count), 0) FROM images").fetchone()[0]
        words_total = conn.execute("SELECT COUNT(*) FROM words WHERE active = 1").fetchone()[0]
        words_with_image = conn.execute(
            """
            SELECT COUNT(*) FROM words w JOIN images i
              ON i.word_id = w.id AND i.status = 'approved' AND i.meaning_hash = w.meaning_hash
            WHERE w.active = 1
            """
        ).fetchone()[0]

    scene_s = [r[0] for r in timings if r[0] is not None]
    image_s = [r[1] for r in timings if r[1] is not None]
    total_s = [r[0] + r[1] for r in timings if r[0] is not None and r[1] is not None]
    per_image = settings.est_cost_per_image_usd
    return {
        "words": {"active": words_total, "with_approved_image": words_with_image},
        "images_by_status": images_by_status,
        "generation_requests": requests_by_outcome,
        "cost": {
            "estimated_spent_usd": round(spent, 2),
            "budget_usd": settings.budget_usd,
            "budget_remaining_usd": round(settings.budget_usd - spent, 2),
            "est_cost_per_image_usd": per_image,
            "text_input_tokens": tokens[0],
            "text_output_tokens": tokens[1],
        },
        "seconds_per_new_image": {
            "scene": _summary(scene_s),
            "image": _summary(image_s),
            "total": _summary(total_s),
        },
        "reuse": {
            "learner_image_views": views,
            # What the same views would have cost if every view generated a fresh image.
            "hypothetical_cost_without_reuse_usd": round(views * per_image, 2),
        },
        "settings": {
            "text_model": settings.text_model,
            "image_model": settings.image_model,
            "image_quality": settings.image_quality,
            "image_size": settings.image_size,
        },
    }
