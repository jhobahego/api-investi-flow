# Production release: RAG + worker hardening (develop → main)

## Objective

Promote the full RAG feature set from `develop` to production on Railway: API,
dependencies, production Neon migrations, a dedicated production Celery worker
and Redis wiring. Then merge the `develop → main` PR.

## Problem

`main` was 31 commits behind `develop`. It lacked `app/core/celery_app.py`,
`app/tasks/rag_tasks.py`, `app/services/rag_service.py` and the three RAG
migrations. Production Neon was at revision `e91e6743c3c1` (no
`document_chunks`), and production had no worker service at all.

## Scope

In scope:

- Release PR `develop → main` and merge.
- Production Neon migrations through `b7e4c2a91f03`.
- Production API configuration (Railway service `api`).
- New production Celery worker service on Railway, queue `rag_production`.
- End-to-end production smoke test.

Out of scope:

- Frontend changes (already published on Netlify).
- New RAG features or refactors.
- Backfill of existing documents. `POST /api/v1/proyectos/{project_id}/rag/reindex`
  selects 50 attachments by default and accepts up to 200 via `?limit=200`.
  Each call starts with the lowest attachment IDs across the project, its
  phases, and their tasks; repeating the call does not advance the batch.
  For a larger backfill, collect the attachment IDs from the project, phase,
  and task document endpoints (`GET /api/v1/{proyectos|fases|tareas}/{id}/documentos`)
  and queue each remaining attachment with
  `POST /api/v1/documentos/{attachment_id}/reindex` as the project owner.
  If the extracted text exceeds `MAX_TASK_TEXT_CHARS` (1,000,000 characters),
  the API falls back to the file-based `rag.index_attachment` task. The
  production worker cannot read the API's disk, so reindexing can fail even
  after the request is accepted.

  If the original file is missing from disk:

  - For PDF and DOCX attachments, use the multipart
    `POST /api/v1/documentos/{attachment_id}/reindex/upload` with the original
    document in the `file` form field.
  - For legacy `.doc` attachments, the upload route rejects the legacy format.
    If the attachment is recorded as DOCX and you have its HTML pages, send
    them as a JSON `pages` array of strings to
    `PUT /api/v1/documentos/{attachment_id}/content`. This regenerates DOCX
    content at the stored path without restoring the original bytes or
    changing the `.doc` filename. RAG indexing still skips that attachment.

## Constraints

- Production DB migrations must run before the new API code serves traffic
  (additive migrations, but the new code reads the new columns).
- The production worker must never consume `rag_staging`.
- Remote operations require explicit user authorization for destination,
  operation and credentials. Authorization for Railway production was granted
  by the user for this release.
- No secrets in the repository.
- Conventional Commits in English; no AI attribution.

## Tasks

- [x] T1 Pre-flight on `develop`: `black --check`, `isort --check-only`,
      `flake8` pass; `pytest -q` → **634 passed** in 393.77 s. `mypy` is
      ineffective in this environment (`python_version = 3.11` vs venv 3.12) and
      never analyzed `app/`; recorded as a known pre-existing gap, not a gate
      result.
- [x] T2 Rehearse the migration chain on a disposable `pgvector/pgvector:pg16`
      container: `e91e6743c3c1 → f3a9c1d7b2e4 → 7c1d9e4a2b6f → b7e4c2a91f03`,
      then full downgrade back to `e91e6743c3c1` and upgrade again.
- [x] T3 Open the `develop → main` release PR: **#43**, 32 commits (26
      non-merge), 59 files, +6 436 / −173.
- [x] T4 Configure production `api` variables in Railway:
      `CELERY_QUEUE_NAME=rag_production`, `AI_MODEL_EMBEDDING=gemini-embedding-001`,
      `RAG_INDEXING_ENABLED=true`, `RAG_MIN_SIMILARITY=0.55`.
- [x] T5 Create Neon branch `pre-rag-release-20261207` (`br-empty-base-bb0z2act`)
      as rollback point, then `alembic upgrade head` against production Neon:
      `e91e6743c3c1` → `b7e4c2a91f03 (head)`.
- [x] T6 Merge PR #43 (`23bd3a4`) and verify the production API. `/health` returns
      200; the new routes answer `401 Not authenticated`, proving they exist.
- [x] T7 Create Railway service `worker` (`5222f1ee-ed0d-47e4-b883-f152e5b62a02`)
      from `main` in `us-east4`, start command
      `celery -A app.core.celery_app.celery_app worker --loglevel=info --concurrency=1 --without-gossip --without-mingle --without-heartbeat -Q rag_production`,
      with variables referenced from the `api` service. Deploy logs confirm
      `[queues] .> rag_production` and `celery@… ready.`
- [x] T8 Production E2E: DOCX upload → `pending → indexing → indexed`, search
      returning 3 chunks (`0.6756 / 0.6640 / 0.6309`), chat with 3 sources
      (`0.6913 / 0.6853 / 0.6808`), project cleanup `204`.
- [x] T11 Add `.env.production-worker` to `.gitignore` (see Risks).

## Acceptance criteria

- [x] Production API serves the RAG endpoints and the production DB is at `head`.
- [x] The production worker consumes only `rag_production` and processes real
      tasks (`succeeded in 1.9654s: 3`).
- [x] A production document reaches `indexed` and the chat returns sources.
- [x] `origin/main` contains `develop` and PR #43 is merged.

## Checks

- `black --check app/`, `isort --check-only app/`, `flake8 app/` → pass
- `pytest -q` → 634 passed
- Migration rehearsal (upgrade/downgrade/upgrade) on disposable pgvector 16
- `alembic current` against production Neon → `b7e4c2a91f03 (head)`
- `GET /health` on `api-production-a2db676b.up.railway.app` → 200
- Authenticated `GET /api/v1/documentos/{id}/search` → 200 with 3 results
- Production worker deploy logs → task received, indexed, `succeeded in 1.9654s: 3`
- `celery inspect ping` from a workstation: **not possible** (private network),
  verified through deploy logs instead

## Progress

Release closed. Production runs `23bd3a4` on the `api` and `worker` services,
Redis `redis:8.2`, Neon at `b7e4c2a91f03`. E2E verified end to end and cleaned
up.

## Risks and notes

- `.env.production-worker` was not covered by `.gitignore` (only
  `.env.production` and `.env.staging-worker` were). Fixed in T11: a future
  `git add .` can no longer commit production worker secrets.
- Production and staging share one Redis service and are isolated only by queue
  name (`rag_production` / `rag_staging`). Cheap, but the blast radius depends
  entirely on both services keeping the right `CELERY_QUEUE_NAME`.
- Railway volumes cannot be shared between services, so only the text-payload
  indexing path is usable in production; the file-based
  `rag.index_attachment` fallback would need a shared disk.
- The production worker's first deploys retried the start command with
  `ModuleNotFoundError: No module named 'app.core.celery_app'` until the build
  left the package on the path. Harmless, but it makes a worker service look
  broken in the dashboard for a few seconds.
- `railway run --service api` injects variables locally but cannot resolve
  `redis.railway.internal`; verification of the worker must come from service
  logs, not local commands.
- `mypy` remains ineffective repository-wide (config targets 3.11, venv is
  3.12.10). Running `mypy --python-version 3.12 app/` surfaces 7 errors in
  `app/core/gemini_guard.py`. Tracked as a follow-up outside this release.
- Production `BACKEND_CORS_ORIGIN` is already `https://investi-flow.netlify.app`,
  so no CORS change was needed.
