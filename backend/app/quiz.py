"""A simple recall quiz: read a definition (and see the image, if any), pick the right word."""

from __future__ import annotations

import random

from .scene_check import target_word_pattern

OPTIONS_PER_QUESTION = 4


def blank_example(example: str, word: str) -> str:
    return target_word_pattern(word).sub("_____", example)


def build_quiz(
    words: list[dict],
    count: int,
    rng: random.Random,
    target_ids: list[str] | None = None,
) -> list[dict]:
    """words: learner-facing word dicts (see catalog.word_to_dict)."""
    if len(words) < OPTIONS_PER_QUESTION:
        raise ValueError(f"A quiz needs at least {OPTIONS_PER_QUESTION} words in the list.")

    if target_ids:
        wanted = set(target_ids)
        targets = [w for w in words if w["id"] in wanted]
    else:
        targets = list(words)
    rng.shuffle(targets)
    targets = targets[:count]

    questions = []
    for target in targets:
        others = [w for w in words if w["id"] != target["id"]]
        # Prefer distractors with the same part of speech so the answer is not obvious.
        same = [w for w in others if w["part_of_speech"] == target["part_of_speech"]]
        rest = [w for w in others if w["part_of_speech"] != target["part_of_speech"]]
        rng.shuffle(same)
        rng.shuffle(rest)
        options = [target] + (same + rest)[: OPTIONS_PER_QUESTION - 1]
        rng.shuffle(options)
        questions.append(
            {
                "word_id": target["id"],
                "definition": target["definition"],
                "example_blanked": blank_example(target["example"], target["word"]),
                "image": target["image"],
                "options": [{"word_id": o["id"], "word": o["word"]} for o in options],
                "answer_word_id": target["id"],
            }
        )
    return questions
