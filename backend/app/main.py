"""HTTP API for the Visual Vocabulary mobile app.

Run with:  uvicorn app.main:create_app --factory --reload

Learner endpoints only read data and never call OpenAI. Generation is an admin action
(the word list is curated), and every new image must be approved before learners see it.
"""

from __future__ import annotations

import random
import secrets

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import catalog, review
from .config import Settings
from .db import init_db, transaction
from .layers.image import OpenAIImageGenerator
from .layers.scene import OpenAISceneGenerator
from .models import BudgetExceeded, GenerationError, ImageGenerator, SceneGenerator
from .pipeline import ImageService
from .quiz import build_quiz
from .ratelimit import RateLimiter


class ReviewNote(BaseModel):
    note: str | None = None


def create_app(
    settings: Settings | None = None,
    *,
    scene_generator: SceneGenerator | None = None,
    image_generator: ImageGenerator | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    init_db(settings.db_path)
    with transaction(settings.db_path) as conn:
        catalog.sync_words(conn, catalog.load_word_file(settings.words_file))

    service = ImageService(
        settings,
        scene_generator or OpenAISceneGenerator(settings),
        image_generator or OpenAIImageGenerator(settings),
    )
    limiter = RateLimiter(settings.rate_limit_per_minute)

    app = FastAPI(title="Visual Vocabulary API", version="0.1.0")
    app.state.settings = settings
    app.state.service = service

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        if request.url.path != "/health":
            client = request.headers.get("x-device-id") or (
                request.client.host if request.client else "unknown"
            )
            if not limiter.allow(client):
                return JSONResponse(
                    {"detail": "Too many requests. Please wait a moment."},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
        return await call_next(request)

    # ---------------------------------------------------------------- learner endpoints

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    def _all_words() -> list[dict]:
        with transaction(settings.db_path) as conn:
            return [catalog.word_to_dict(r) for r in catalog.list_words_with_images(conn)]

    @app.get("/words")
    def list_words() -> dict:
        return {"words": _all_words()}

    @app.get("/words/{word_id}")
    def get_word(word_id: str) -> dict:
        for word in _all_words():
            if word["id"] == word_id:
                return word
        raise HTTPException(404, "Unknown word.")

    @app.get("/images/{image_id}")
    def get_image_file(image_id: int):
        """Only approved images for a word's current meaning are served to learners."""
        with transaction(settings.db_path) as conn:
            row = conn.execute(
                """
                SELECT i.file_path FROM images i JOIN words w ON w.id = i.word_id
                WHERE i.id = ? AND i.status = 'approved' AND i.meaning_hash = w.meaning_hash
                """,
                (image_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Image not found.")
            conn.execute("UPDATE images SET view_count = view_count + 1 WHERE id = ?", (image_id,))
        path = settings.images_dir / row["file_path"]
        if not path.is_file():
            raise HTTPException(404, "Image file is missing on the server.")
        # A replaced image gets a new id, so a given URL never changes content.
        return FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/quiz")
    def quiz(
        count: int = Query(10, ge=1, le=50),
        ids: str | None = Query(None, description="Comma-separated word ids, e.g. saved words"),
        seed: int | None = Query(None, description="Fix the random order (useful for tests)"),
    ) -> dict:
        target_ids = [i.strip() for i in ids.split(",") if i.strip()] if ids else None
        try:
            questions = build_quiz(_all_words(), count, random.Random(seed), target_ids)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"questions": questions}

    # ------------------------------------------------------------------ admin endpoints

    def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
        if not settings.admin_token:
            raise HTTPException(503, "Admin endpoints are disabled: set ADMIN_TOKEN.")
        if not x_admin_token or not secrets.compare_digest(x_admin_token, settings.admin_token):
            raise HTTPException(401, "Invalid admin token.")

    admin = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])

    @admin.get("/images")
    def admin_list_images(status: str | None = None, word_id: str | None = None) -> dict:
        return {"images": review.list_images(settings, status=status, word_id=word_id)}

    @admin.get("/images/{image_id}/file")
    def admin_image_file(image_id: int):
        image = review.get_image(settings, image_id)
        if image is None:
            raise HTTPException(404, "Unknown image.")
        path = settings.images_dir / image["file_path"]
        if not path.is_file():
            raise HTTPException(404, "Image file is missing on the server.")
        return FileResponse(path)

    @admin.post("/words/{word_id}/generate")
    def admin_generate(word_id: str) -> dict:
        try:
            outcome = service.ensure_image(word_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except BudgetExceeded as exc:
            raise HTTPException(409, str(exc)) from exc
        except GenerationError as exc:
            raise HTTPException(502, f"Generation failed: {exc}") from exc
        return {"outcome": outcome.outcome, "image": review.get_image(settings, outcome.image_id)}

    @admin.post("/images/{image_id}/approve")
    def admin_approve(image_id: int, body: ReviewNote | None = None) -> dict:
        try:
            return review.approve_image(settings, image_id, body.note if body else None)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @admin.post("/images/{image_id}/reject")
    def admin_reject(image_id: int, body: ReviewNote | None = None) -> dict:
        try:
            return review.reject_image(settings, image_id, body.note if body else None)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @admin.get("/stats")
    def admin_stats() -> dict:
        return review.stats(settings)

    app.include_router(admin)
    return app
