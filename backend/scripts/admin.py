"""Command-line tools for running the pilot. Run from the backend folder:

    python -m scripts.admin scene inevitable reluctant     # Layer 1 only: preview scenes (cheap)
    python -m scripts.admin generate --words inevitable    # both layers; asks before spending
    python -m scripts.admin generate --all
    python -m scripts.admin list --status pending
    python -m scripts.admin approve 3 4 5
    python -m scripts.admin reject 6 --note "shows the opposite meaning"
    python -m scripts.admin replace inevitable path/to/picture.png
    python -m scripts.admin stats
    python -m scripts.admin export ratings.csv             # sheet for the RQ1 raters
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from app import catalog, review
from app.config import Settings
from app.db import init_db, transaction
from app.layers.image import OpenAIImageGenerator
from app.layers.scene import OpenAISceneGenerator
from app.models import BudgetExceeded, GenerationError
from app.pipeline import ImageService, total_spent
from app.scene_check import check_scene


def bootstrap() -> Settings:
    settings = Settings.from_env()
    init_db(settings.db_path)
    with transaction(settings.db_path) as conn:
        catalog.sync_words(conn, catalog.load_word_file(settings.words_file))
    return settings


def _select_words(settings: Settings, ids: list[str] | None, use_all: bool) -> list:
    with transaction(settings.db_path) as conn:
        words = catalog.list_words_with_images(conn)
    if use_all:
        return words
    by_id = {w["id"]: w for w in words}
    unknown = [i for i in ids or [] if i not in by_id]
    if unknown:
        sys.exit(f"Unknown word id(s): {', '.join(unknown)}")
    return [by_id[i] for i in ids or []]


def cmd_scene(settings: Settings, args) -> None:
    generator = OpenAISceneGenerator(settings)
    for word in _select_words(settings, args.words, False):
        result = generator(word["word"], word["definition"], None)
        problems = check_scene(result.text, word["word"])
        print(f"\n=== {word['word']} ({len(result.text.split())} words)")
        print(result.text)
        print("CHECK:", "passed" if not problems else " ".join(problems))


def cmd_generate(settings: Settings, args) -> None:
    if not args.all and not args.words:
        sys.exit("Give --words a b c or --all.")
    service = ImageService(
        settings, OpenAISceneGenerator(settings), OpenAIImageGenerator(settings)
    )
    candidates = _select_words(settings, args.words, args.all)
    with transaction(settings.db_path) as conn:
        todo = [w for w in candidates if service.find_reusable(conn, w) is None]
        spent = total_spent(conn)
    if args.limit:
        todo = todo[: args.limit]

    skipped = len(candidates) - len(todo) if not args.limit else None
    estimate = len(todo) * settings.est_cost_per_image_usd
    print(
        f"{len(todo)} new image(s) to generate"
        + (f" ({skipped} already have an image and will be reused)" if skipped else "")
        + f". Model {settings.image_model}, quality {settings.image_quality}."
    )
    print(
        f"Estimated cost ${estimate:.2f}; estimated spent so far ${spent:.2f} "
        f"of ${settings.budget_usd:.2f} budget."
    )
    if not todo:
        return
    if not args.yes and input("Proceed? [y/N] ").strip().lower() != "y":
        print("Cancelled.")
        return

    for word in todo:
        try:
            outcome = service.ensure_image(word["id"])
        except BudgetExceeded as exc:
            print(f"STOP  {word['id']}: {exc}")
            break
        except GenerationError as exc:
            print(f"FAIL  {word['id']}: {exc}")
            continue
        image = review.get_image(settings, outcome.image_id)
        print(
            f"{outcome.outcome.upper():9} {word['id']:15} image #{image['id']} "
            f"({(image['scene_seconds'] or 0) + (image['image_seconds'] or 0):.1f}s) "
            f"-> {settings.images_dir / image['file_path']}"
        )
    print("\nNew images are 'pending'. Look at them, then run approve / reject.")


def cmd_list(settings: Settings, args) -> None:
    images = review.list_images(settings, status=args.status, word_id=args.word)
    for img in images:
        stale = "" if img["current_meaning"] else "  [old definition]"
        print(
            f"#{img['id']:<4} {img['word']:15} {img['status']:10} {img['source']:9} "
            f"{settings.images_dir / img['file_path']}{stale}"
        )
        if args.scenes and img["scene_text"]:
            print(f"      {img['scene_text']}\n")
    if not images:
        print("No images.")


def cmd_approve(settings: Settings, args) -> None:
    for image_id in args.ids:
        try:
            img = review.approve_image(settings, image_id, args.note)
            print(f"#{image_id} approved for '{img['word']}'.")
        except (LookupError, ValueError) as exc:
            print(f"#{image_id}: {exc}")


def cmd_reject(settings: Settings, args) -> None:
    for image_id in args.ids:
        try:
            img = review.reject_image(settings, image_id, args.note)
            print(f"#{image_id} rejected ('{img['word']}' falls back to definition only).")
        except LookupError as exc:
            print(f"#{image_id}: {exc}")


def cmd_replace(settings: Settings, args) -> None:
    data = Path(args.file).read_bytes()
    img = review.replace_with_upload(settings, args.word, data, args.note)
    print(f"Uploaded image #{img['id']} is now shown for '{img['word']}'.")


def cmd_stats(settings: Settings, args) -> None:
    print(json.dumps(review.stats(settings), indent=2))


def cmd_export(settings: Settings, args) -> None:
    images = review.list_images(settings, status=args.status)
    fields = [
        "id", "word", "definition", "status", "source", "scene_text", "file_path",
        "prompt_version", "text_model", "image_model", "image_quality", "image_size",
        "scene_seconds", "image_seconds", "est_cost_usd", "view_count", "created_at",
    ]
    rating_cols = ["rater", "accuracy_1to5", "clarity_1to5", "ambiguity_1to5", "comment"]
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(fields + rating_cols)
        for img in images:
            row = [img[k] for k in fields]
            row[fields.index("file_path")] = str(settings.images_dir / img["file_path"])
            writer.writerow(row + [""] * len(rating_cols))
    print(f"Wrote {len(images)} row(s) to {args.out}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m scripts.admin")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scene", help="Preview Layer 1 scenes only (no image cost, nothing saved)")
    p.add_argument("words", nargs="+")
    p.set_defaults(func=cmd_scene)

    p = sub.add_parser("generate", help="Run both layers for words that have no image yet")
    p.add_argument("--words", nargs="+")
    p.add_argument("--all", action="store_true")
    p.add_argument("--limit", type=int, help="Generate at most this many")
    p.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("list", help="List images")
    p.add_argument("--status", choices=["pending", "approved", "rejected", "superseded"])
    p.add_argument("--word")
    p.add_argument("--scenes", action="store_true", help="Also print the scene text")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("approve", help="Approve image(s) so learners see them")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--note")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("reject", help="Reject image(s)")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--note")
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("replace", help="Replace a word's image with your own PNG/JPEG")
    p.add_argument("word")
    p.add_argument("file")
    p.add_argument("--note")
    p.set_defaults(func=cmd_replace)

    p = sub.add_parser("stats", help="Cost, timing and reuse numbers (RQ3)")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("export", help="CSV of images with empty rating columns (RQ1)")
    p.add_argument("out")
    p.add_argument("--status")
    p.set_defaults(func=cmd_export)

    args = parser.parse_args()
    args.func(bootstrap(), args)


if __name__ == "__main__":
    main()
