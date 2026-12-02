from app.quiz import blank_example
from app.scene_check import check_scene

from .conftest import GOOD_SCENE


def test_good_scene_passes():
    assert check_scene(GOOD_SCENE, "inevitable") == []


def test_empty_scene_fails():
    assert check_scene("   ", "inevitable") == ["The scene is empty."]


def test_target_word_and_derived_forms_are_caught():
    for form in ("inevitable", "Inevitably", "inevitability"):
        problems = check_scene(GOOD_SCENE + f" It is {form}.", "inevitable")
        assert any("target word" in p for p in problems), form


def test_short_word_matched_as_prefix():
    assert any("target word" in p for p in check_scene(GOOD_SCENE + " Candidly.", "candid"))


def test_too_short():
    assert any("too short" in p for p in check_scene("A glass falls off a table.", "inevitable"))


def test_lists_markdown_and_quotes_rejected():
    assert any("one plain paragraph" in p for p in check_scene("# Scene\n" + GOOD_SCENE, "x-word"))
    assert any("one plain paragraph" in p for p in check_scene("- " + GOOD_SCENE, "x-word"))
    assert any("Markdown" in p for p in check_scene("**" + GOOD_SCENE, "x-word"))
    assert any("quotation" in p for p in check_scene(GOOD_SCENE + ' A sign says "stop".', "x-word"))


def test_explanatory_wording_rejected():
    problems = check_scene(GOOD_SCENE + " This scene symbolizes fate.", "inevitable")
    assert any("explains the meaning" in p for p in problems)


def test_image_prompt_adds_no_text_rule():
    from app.prompts import build_image_prompt

    prompt = build_image_prompt("  A glass tips over.  ")
    assert prompt.startswith("A glass tips over.\n\n")
    assert "no text of any kind" in prompt


def test_blank_example_hides_word_forms():
    assert blank_example("She hesitated at the edge.", "hesitate") == "She _____ at the edge."
