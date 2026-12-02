"""Runtime settings, read from environment variables (or backend/.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None = None
    admin_token: str | None = None

    text_model: str = "gpt-4.1-mini"
    image_model: str = "gpt-image-1"
    image_quality: str = "medium"
    image_size: str = "1024x1024"

    budget_usd: float = 20.0
    est_cost_per_image_usd: float = 0.20
    rate_limit_per_minute: int = 120

    storage_dir: Path = field(default=BACKEND_DIR / "storage")
    words_file: Path = field(default=BACKEND_DIR / "data" / "words.json")

    @property
    def db_path(self) -> Path:
        return self.storage_dir / "app.db"

    @property
    def images_dir(self) -> Path:
        return self.storage_dir / "images"

    @classmethod
    def from_env(cls) -> "Settings":
        defaults = cls()
        return cls(
            openai_api_key=_env("OPENAI_API_KEY"),
            admin_token=_env("ADMIN_TOKEN"),
            text_model=_env("TEXT_MODEL", defaults.text_model),
            image_model=_env("IMAGE_MODEL", defaults.image_model),
            image_quality=_env("IMAGE_QUALITY", defaults.image_quality),
            image_size=_env("IMAGE_SIZE", defaults.image_size),
            budget_usd=float(_env("BUDGET_USD", str(defaults.budget_usd))),
            est_cost_per_image_usd=float(
                _env("EST_COST_PER_IMAGE_USD", str(defaults.est_cost_per_image_usd))
            ),
            rate_limit_per_minute=int(
                _env("RATE_LIMIT_PER_MINUTE", str(defaults.rate_limit_per_minute))
            ),
            storage_dir=Path(_env("STORAGE_DIR", str(defaults.storage_dir))),
            words_file=Path(_env("WORDS_FILE", str(defaults.words_file))),
        )
