import threading

import pytest

from app import catalog, review
from app.db import transaction
from app.models import BudgetExceeded, GenerationError, SceneRejected
from app.pipeline import ImageService

from .conftest import FakeImage, FakeScene, write_words, TEST_WORDS


def shown_image(settings, word_id):
    with transaction(settings.db_path) as conn:
        for row in catalog.list_words_with_images(conn):
            if row["id"] == word_id:
                return row["image_id"]
    raise AssertionError(word_id)


def log_outcomes(settings):
    with transaction(settings.db_path) as conn:
        return [r[0] for r in conn.execute("SELECT outcome FROM generation_log ORDER BY id")]


def test_first_request_generates_pending_image(settings):
    scene, image = FakeScene(), FakeImage()
    outcome = ImageService(settings, scene, image).ensure_image("inevitable")

    assert outcome.outcome == "generated"
    img = review.get_image(settings, outcome.image_id)
    assert img["status"] == "pending"
    assert img["scene_text"]
    assert img["prompt_version"] == "v1"
    assert img["est_cost_usd"] == pytest.approx(0.20)
    assert (settings.images_dir / img["file_path"]).read_bytes().startswith(b"\x89PNG")
    # Layer 2 receives exactly the checked scene that is stored.
    assert image.calls == [img["scene_text"]]
    # Pending images are not shown to learners.
    assert shown_image(settings, "inevitable") is None


def test_second_request_reuses_without_calling_the_api(settings):
    scene, image = FakeScene(), FakeImage()
    service = ImageService(settings, scene, image)
    first = service.ensure_image("inevitable")
    second = service.ensure_image("inevitable")

    assert second.outcome == "reused"
    assert second.image_id == first.image_id
    assert len(scene.calls) == 1 and len(image.calls) == 1
    assert log_outcomes(settings) == ["generated", "reused"]


def test_concurrent_requests_generate_once(settings):
    scene, image = FakeScene(), FakeImage()
    service = ImageService(settings, scene, image)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(service.ensure_image("reluctant")))
        for _ in range(5)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(image.calls) == 1
    assert sorted(r.outcome for r in results) == ["generated"] + ["reused"] * 4


def test_approve_shows_image_and_reject_falls_back(settings):
    service = ImageService(settings, FakeScene(), FakeImage())
    image_id = service.ensure_image("inevitable").image_id

    review.approve_image(settings, image_id)
    assert shown_image(settings, "inevitable") == image_id

    review.reject_image(settings, image_id, "misleading")
    assert shown_image(settings, "inevitable") is None


def test_rejected_image_can_be_regenerated(settings):
    image = FakeImage()
    service = ImageService(settings, FakeScene(), image)
    first = service.ensure_image("inevitable").image_id
    review.reject_image(settings, first)

    second = service.ensure_image("inevitable")
    assert second.outcome == "generated" and second.image_id != first
    assert len(image.calls) == 2


def test_approving_a_new_image_supersedes_the_old_one(settings):
    service = ImageService(settings, FakeScene(), FakeImage())
    first = service.ensure_image("inevitable").image_id
    review.approve_image(settings, first)

    uploaded = review.replace_with_upload(settings, "inevitable", b"\x89PNG\r\n\x1a\nmine")
    assert shown_image(settings, "inevitable") == uploaded["id"]
    assert review.get_image(settings, first)["status"] == "superseded"
    # The word already has an approved image, so no new generation happens.
    assert service.ensure_image("inevitable").outcome == "reused"


def test_upload_rejects_non_images(settings):
    with pytest.raises(ValueError):
        review.replace_with_upload(settings, "inevitable", b"not an image")


def test_scene_retried_once_with_feedback(settings):
    scene = FakeScene(responses=["It is inevitable."])  # bad first, then the good default
    outcome = ImageService(settings, scene, FakeImage()).ensure_image("inevitable")

    assert outcome.outcome == "generated"
    assert len(scene.calls) == 2
    assert scene.calls[0][1] is None
    assert any("target word" in p for p in scene.calls[1][1])
    img = review.get_image(settings, outcome.image_id)
    assert img["text_input_tokens"] == 200  # tokens from both attempts are counted


def test_scene_failing_twice_costs_no_image(settings):
    image = FakeImage()
    scene = FakeScene(responses=["Too short.", "Still inevitable."])
    with pytest.raises(SceneRejected):
        ImageService(settings, scene, image).ensure_image("inevitable")

    assert image.calls == []
    assert log_outcomes(settings) == ["failed"]
    assert review.list_images(settings) == []


def test_api_failure_is_logged_and_nothing_saved(settings):
    with pytest.raises(GenerationError, match="simulated API outage"):
        ImageService(settings, FakeScene(), FakeImage(fail=True)).ensure_image("inevitable")
    assert log_outcomes(settings) == ["failed"]
    assert review.list_images(settings) == []


def test_budget_blocks_generation_but_not_reuse(settings):
    # Budget 1.00 at 0.20 per image allows exactly five images.
    service = ImageService(settings, FakeScene(), FakeImage())
    ids = [w[0] for w in TEST_WORDS]
    for word_id in ids:
        service.ensure_image(word_id)
    review.reject_image(settings, 1)

    with pytest.raises(BudgetExceeded):
        service.ensure_image("inevitable")
    assert service.ensure_image("reluctant").outcome == "reused"
    assert log_outcomes(settings)[-2:] == ["budget_blocked", "reused"]


def test_changed_definition_hides_old_image(settings):
    service = ImageService(settings, FakeScene(), FakeImage())
    old = service.ensure_image("inevitable").image_id
    review.approve_image(settings, old)

    changed = [("inevitable", "adjective", "Sure to happen.", "It was inevitable.")] + TEST_WORDS[1:]
    write_words(settings.words_file, changed)
    with transaction(settings.db_path) as conn:
        catalog.sync_words(conn, catalog.load_word_file(settings.words_file))

    assert shown_image(settings, "inevitable") is None
    with pytest.raises(ValueError, match="older definition"):
        review.approve_image(settings, old)
    assert service.ensure_image("inevitable").outcome == "generated"


def test_unknown_word(settings):
    with pytest.raises(LookupError):
        ImageService(settings, FakeScene(), FakeImage()).ensure_image("nope")


def test_stats_report_cost_timing_and_reuse(settings):
    service = ImageService(settings, FakeScene(), FakeImage())
    image_id = service.ensure_image("inevitable").image_id
    service.ensure_image("inevitable")
    review.approve_image(settings, image_id)

    s = review.stats(settings)
    assert s["cost"]["estimated_spent_usd"] == pytest.approx(0.20)
    assert s["generation_requests"] == {"generated": 1, "reused": 1}
    assert s["seconds_per_new_image"]["total"]["count"] == 1
    assert s["words"] == {"active": 5, "with_approved_image": 1}
