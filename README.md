# Visual Vocabulary

Final-year project (6COSC031C): a mobile app that turns abstract English words into
concrete AI-generated scenes, using two layers:

1. **Layer 1 (text model):** word + definition → one concrete scene description.
2. **Layer 2 (image model):** scene → illustration.

Every image is saved and reused, so no image is ever paid for twice. New images
stay *pending* until a teacher or administrator approves them. Until then, learners
see the definition and example only.

```
backend/    FastAPI server, SQLite store, both OpenAI layers, admin CLI, tests
mobile/     Flutter app (not started yet)
```

## Backend setup (Windows PowerShell)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # then edit .env: OPENAI_API_KEY, ADMIN_TOKEN, BUDGET_USD...
python -m pytest            # uses fake layers: no API calls, no cost
uvicorn app.main:create_app --factory --reload
```

Open http://127.0.0.1:8000/docs for interactive API documentation.

## Generating and reviewing images

Run these from `backend/`. Commands that call OpenAI are marked.

```powershell
python -m scripts.admin scene inevitable reluctant    # OpenAI, Layer 1 only: cheap, saves nothing
python -m scripts.admin generate --words inevitable   # OpenAI, both layers: shows cost, asks first
python -m scripts.admin generate --all                # only words without an image are generated
python -m scripts.admin list --status pending --scenes
python -m scripts.admin approve 1 2 3
python -m scripts.admin reject 4 --note "shows the opposite meaning"
python -m scripts.admin generate --words <word>       # after a reject: makes a new image
python -m scripts.admin replace inevitable my.png     # use your own picture instead
python -m scripts.admin stats                         # cost, timing, reuse (RQ3)
python -m scripts.admin export ratings.csv            # rating sheet for raters (RQ1)
```

Generated images are saved in `backend/storage/images/`, and the database is
`backend/storage/app.db`. Both are git-ignored, so **back them up**: they cost
money to recreate.

## API

| Endpoint | Who | Purpose |
|---|---|---|
| `GET /words`, `GET /words/{id}` | learner | Word cards. `image` is `null` when there is no approved image (fallback). |
| `GET /images/{id}` | learner | Approved image file (long-lived cache headers). |
| `GET /quiz?count=10&ids=a,b` | learner | Multiple-choice recall questions. |
| `POST /admin/words/{id}/generate` | admin | Reuse, or run both layers. 409 when over budget, 502 when generation fails. |
| `GET /admin/images?status=pending` | admin | Images and their details. |
| `GET /admin/images/{id}/file` | admin | Any image, including pending ones. |
| `POST /admin/images/{id}/approve` / `reject` | admin | Review, with an optional `{"note": "..."}`. |
| `GET /admin/stats` | admin | Cost, timing and reuse numbers. |

Admin endpoints need the `X-Admin-Token` header. The app should send an
`X-Device-Id` header, which is used for the per-device rate limit.

## Design notes

- **Reuse key:** meaning hash (word + definition) + prompt version + image model +
  quality + size. Changing any of these makes a new image. Editing a word's
  definition hides its old image, because that image was made for a different meaning.
- **Duplicate prevention:** a lock per reuse key within the process, plus a unique
  database index that allows only one pending or approved image per key.
- **Scene checks** (`app/scene_check.py`) run before any image is paid for. They
  reject scenes that name or explain the word, use lists or Markdown, contain
  quotation marks, or are the wrong length. A failed scene is retried once, with feedback.
- **Budget:** generation stops once the estimated spend would pass `BUDGET_USD`.
  The cost per image is an *estimate* (`EST_COST_PER_IMAGE_USD`). The real token
  usage is stored with each image, so you can work out exact costs from OpenAI's
  current pricing.
- **Prompts** are versioned in `app/prompts.py`. Change the prompt → bump `PROMPT_VERSION`.
- **The word list** is `backend/data/words.json`. It is a draft and must be checked
  before the experiment.
