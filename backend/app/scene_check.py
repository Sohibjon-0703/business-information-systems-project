"""Automatic checks on a Layer 1 scene before any money is spent on Layer 2.

These are cheap heuristics, not a judgement of quality. They catch the failure modes seen
in the prototype tests: the scene naming or explaining the word instead of describing what
is visible, Markdown/list formatting, and quoted text that image models tend to draw.
Human review of the final image is still required.
"""

from __future__ import annotations

import re

MIN_WORDS = 50
MAX_WORDS = 150

EXPLANATORY_PHRASES = (
    "this scene",
    "this image",
    "the image shows",
    "symboliz",
    "symbolis",
    "represents",
    "illustrates",
    "definition",
    "the word",
    "meaning of",
    "the concept of",
    "here is",
)


def target_word_pattern(word: str) -> re.Pattern[str]:
    """Match the word and its common derived forms (inevitable -> inevitably, inevitability).

    For longer words the last two letters are dropped to form a stem; short words are
    matched as a prefix. This is a heuristic and can occasionally over-match.
    """
    w = word.strip().lower()
    stem = w[:-2] if len(w) > 7 else w
    return re.compile(rf"\b{re.escape(stem)}\w*", re.IGNORECASE)


def check_scene(scene: str, word: str) -> list[str]:
    """Return a list of problems. An empty list means the scene passed."""
    text = (scene or "").strip()
    if not text:
        return ["The scene is empty."]

    problems: list[str] = []

    if target_word_pattern(word).search(text):
        problems.append("It mentions the target word or a form of it.")

    count = len(text.split())
    if count < MIN_WORDS:
        problems.append(f"It is too short ({count} words; aim for 80-130).")
    elif count > MAX_WORDS:
        problems.append(f"It is too long ({count} words; aim for 80-130).")

    if "\n\n" in text or re.search(r"^\s*(#|[-*•]|\d+[.)])\s", text, re.MULTILINE):
        problems.append("It must be one plain paragraph with no headings or lists.")
    if "**" in text or "__" in text:
        problems.append("It contains Markdown formatting.")
    if re.search(r'["“”]', text):
        problems.append("It contains quotation marks, which can make the image model draw text.")

    lowered = text.lower()
    found = [p for p in EXPLANATORY_PHRASES if p in lowered]
    if found:
        problems.append(
            "It explains the meaning instead of only describing what is visible "
            f"(found: {', '.join(found)})."
        )

    return problems
