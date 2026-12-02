from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

from .conftest import FakeImage, FakeScene

ADMIN = {"X-Admin-Token": "test-admin-token"}


@pytest.fixture
def fakes():
    return FakeScene(), FakeImage()


@pytest.fixture
def client(settings, fakes):
    scene, image = fakes
    return TestClient(create_app(settings, scene_generator=scene, image_generator=image))


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_words_have_definition_only_fallback(client):
    words = client.get("/words").json()["words"]
    assert [w["id"] for w in words][:2] == ["candid", "consistent"]  # alphabetical
    assert all(w["image"] is None for w in words)
    assert client.get("/words/reluctant").json()["definition"].startswith("Unwilling")
    assert client.get("/words/nope").status_code == 404


def test_admin_requires_token(client):
    assert client.get("/admin/stats").status_code == 401
    assert client.get("/admin/stats", headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.get("/admin/stats", headers=ADMIN).status_code == 200


def test_admin_disabled_without_token(settings, fakes):
    app = create_app(replace(settings, admin_token=None),
                     scene_generator=fakes[0], image_generator=fakes[1])
    assert TestClient(app).get("/admin/stats", headers=ADMIN).status_code == 503


def test_generate_review_and_serve(client, fakes):
    r = client.post("/admin/words/inevitable/generate", headers=ADMIN)
    assert r.status_code == 200 and r.json()["outcome"] == "generated"
    image_id = r.json()["image"]["id"]

    # Pending: not visible to learners, but visible to the admin.
    assert client.get(f"/images/{image_id}").status_code == 404
    assert client.get(f"/admin/images/{image_id}/file", headers=ADMIN).status_code == 200
    assert len(client.get("/admin/images?status=pending", headers=ADMIN).json()["images"]) == 1

    assert client.post(f"/admin/images/{image_id}/approve", headers=ADMIN).status_code == 200
    card = client.get("/words/inevitable").json()
    assert card["image"] == {"id": image_id, "url": f"/images/{image_id}"}
    served = client.get(card["image"]["url"])
    assert served.status_code == 200 and served.content.startswith(b"\x89PNG")
    assert "immutable" in served.headers["cache-control"]

    # Asking again reuses the stored image; the fake API was called once.
    again = client.post("/admin/words/inevitable/generate", headers=ADMIN).json()
    assert again["outcome"] == "reused"
    assert len(fakes[1].calls) == 1

    stats = client.get("/admin/stats", headers=ADMIN).json()
    assert stats["reuse"]["learner_image_views"] == 1

    r = client.post(f"/admin/images/{image_id}/reject", headers=ADMIN, json={"note": "unclear"})
    assert r.json()["status"] == "rejected" and r.json()["review_note"] == "unclear"
    assert client.get("/words/inevitable").json()["image"] is None


def test_generation_errors_map_to_http(settings):
    app = create_app(settings, scene_generator=FakeScene(), image_generator=FakeImage(fail=True))
    c = TestClient(app)
    assert c.post("/admin/words/nope/generate", headers=ADMIN).status_code == 404
    assert c.post("/admin/words/inevitable/generate", headers=ADMIN).status_code == 502


def test_budget_exceeded_is_409(settings, fakes):
    app = create_app(replace(settings, budget_usd=0.1),
                     scene_generator=fakes[0], image_generator=fakes[1])
    r = TestClient(app).post("/admin/words/inevitable/generate", headers=ADMIN)
    assert r.status_code == 409


def test_quiz(client):
    questions = client.get("/quiz?count=3&seed=1").json()["questions"]
    assert len(questions) == 3
    for q in questions:
        assert len(q["options"]) == 4
        assert q["answer_word_id"] in [o["word_id"] for o in q["options"]]
    only = client.get("/quiz?ids=hesitate&seed=2").json()["questions"]
    assert [q["word_id"] for q in only] == ["hesitate"]
    assert "_____" in only[0]["example_blanked"]


def test_rate_limit(settings, fakes):
    app = create_app(replace(settings, rate_limit_per_minute=3),
                     scene_generator=fakes[0], image_generator=fakes[1])
    c = TestClient(app)
    codes = [c.get("/words", headers={"X-Device-Id": "a"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert c.get("/words", headers={"X-Device-Id": "b"}).status_code == 200
    assert c.get("/health", headers={"X-Device-Id": "a"}).status_code == 200
