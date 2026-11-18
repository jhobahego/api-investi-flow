# Feature: rag-quality-hardening — retrieval threshold, embedding-model isolation, prompt hardening, heading-aware chunking, reindex controls

File locator: `odd/tasks/rag-quality-hardening.md`

Branch: `feat/rag-quality-hardening` (from `develop`)

## Objective
Stop feeding irrelevant fragments to the LLM, make embedding spaces explicit so two models can never be compared silently, add a minimal prompt-injection boundary, make chunking respect document headings (theses, research papers), and give operators a way to rebuild indexes for existing documents.

## Problem
- `retrieve_context()` returns the top-k chunks unconditionally. When nothing is relevant, the LLM receives noise and answers anyway.
- The lexical fallback returns the *most recent* chunks with score `0.0` when no token matches — guaranteed noise.
- `document_chunks` has no record of which embedding model produced each vector. Changing `AI_MODEL_EMBEDDING` silently compares incompatible spaces.
- `format_rag_context()` injects raw chunk text into the system prompt with no delimiter and no instruction to treat it as data.
- Chunking is character-based over paragraphs. DOCX headings are flattened by `_extract_docx`; PDF text loses pages. A 3-page thesis section is split arbitrarily.
- There is no way to reindex an already-uploaded document, so chunking improvements never reach existing files.

## Why
Documents in this product are theses, research papers and academic drafts. Section structure carries most of the retrieval signal. Without headings and without a relevance floor, RAG degrades the answer rather than helping it.

## Scope
### In scope
1. `RAG_MIN_SIMILARITY` (default `0.55`, calibrated on this corpus), applied in the PostgreSQL and Python retrieval paths; `[]` when nothing passes; lexical fallback no longer returns unmatched chunks.
2. `embedding_model` + `embedding_dimension` on `document_chunks`, retrieval scoped to the active model, explicit dimension guard, migration with backfill.
3. Delimited, sanitized RAG context plus explicit "this is data, not instructions" rules and an explicit "no relevant fragments" behaviour in the prompt.
4. Heading-aware chunking with `heading_path`, `char_start`, `char_end`, `page_number`, and tables kept together.
5. Reindex controls: one attachment, one project, and a CLI; async, owner-scoped.
6. Tests and verification.

### Out of scope
- Evaluation harness (`rag_eval_*`), user feedback, `source_hash`, admin console, periodic reconciliation, object storage, task time limits, metrics dashboards, production rollout, README.
- Multi-dimension coexistence (child table + untyped `vector` + partial indexes). Documented as the future path in code, not implemented.
- Frontend.

## Constraints
### Performance (non-negotiable)
- The chat path must not gain round-trips. Retrieval may run **at most**: 1 embedding call, 1 primary chunk query, 1 batched attachment query, and 1 diagnostic count query only when results are empty.
- Remove the existing N+1: `_chunk_to_result` currently does `db.get(Attachment, ...)` per chunk.
- The threshold is applied **in SQL before `LIMIT`**. No over-fetch, no Python post-filter in the Postgres path.
- Keep the HNSW index in use. Add a composite btree `(project_id, embedding_model)` for the model filter.
- Chunking is linear, single pass, and runs only in the indexing path (never in a request).
- Reindex endpoints return immediately; extraction/enqueue run in a Starlette background task (sync callable → threadpool). Never share the request session with that thread.
- RAG prompt stays bounded by `RAG_CONTEXT_MAX_CHARS = 8000`.

### Compatibility
- `chunk_text(text, chunk_size, overlap) -> list[str]` keeps its signature and return type; existing callers and tests stay valid.
- `retrieve_context(...)` keeps working without new required arguments.
- SQLite (tests) and PostgreSQL (production) must both work.

## Technical decisions
### Threshold semantics
The video's `0.6` is a cosine **distance**, and this codebase converts `similarity = 1 - distance`, so `0.4` is the video-equivalent floor. Measurement on the real corpus (`gemini-embedding-001`, 768 dims, one 7-chunk thesis document) showed that `0.4` is far too permissive for this model: unrelated queries reached `0.531` ("comprar un carro usado") while relevant ones started at `0.575` ("resumen"). The calibrated default is therefore **`0.55`**, which sits between those distributions. Postgres predicate: `distance <= 1 - RAG_MIN_SIMILARITY`. Clamp the configured value to `[0.0, 1.0]`.

### Embedding-model isolation
- One fixed `vector(768)` column stays. `gemini-embedding-001` and `gemini-embedding-2` both accept `output_dimensionality=768` (MRL), so a Gemini model swap stays valid at the schema level — but the spaces are incompatible, so the data must still be re-embedded.
- A model with a different dimension would fail loudly: `ERROR: expected 768 dimensions, not N`. Failing closed is the desired behaviour; the app raises `RAGServiceError` naming the active model before reaching the DB.
- Future path if two dimensions must coexist: `document_chunk_embeddings(chunk_id, model, embedding vector)` with a partial expression HNSW index per model. Document this in the model docstring; do not implement.

### Chunking
- `TextChunk` dataclass: `content`, `heading_path`, `char_start`, `char_end`, `page_number`, plus `embedding_text` = `f"{heading_path}\n\n{content}"` when a heading exists.
- Store `content`; embed `embedding_text`. No duplicated text in the database.
- Heading sources: Markdown `#`, DOCX paragraph styles (`Heading N`, `Título N`, `Title`), and PDF heuristics (numbered `1.` / `1.1`, `CAPÍTULO|SECCIÓN|ANEXO|...`, short ALL-CAPS lines).
- PDF pages: a new additive extractor joins pages with `\f`; chunking uses it to fill `page_number`. DOCX has no page info (`page_number = None`).
- Oversized paragraphs still use the existing size-based splitter with overlap.
- DOCX tables are extracted as one block (`" | ".join(cells)` per row) so a table under the size budget stays in one chunk.

## Checklist

- [x] **T1 — Threshold and no-noise retrieval.** `RAG_MIN_SIMILARITY` in `config.py` + `.env.example`; optional `min_similarity` argument; SQL predicate in `_retrieve_postgres`; Python filter in `_retrieve_python`; `_retrieve_lexical` returns `[]` when no token overlaps; one debug log with threshold and counts (no query text, no content).
  - Acceptance: below-threshold query returns `[]`; above-threshold returns the chunk; lexical fallback with zero overlap returns `[]`.

- [x] **T2 — Embedding-model metadata and query cost.** Columns `embedding_model`, `embedding_dimension`; retrieval filtered by `active_embedding_model()`; dimension guard message names the model; batched attachment lookup replaces the N+1; diagnostic count query only when results are empty.
  - Acceptance: mixed-model chunks are never returned together; a query with only foreign-model vectors returns `[]` and logs a reindex warning; one retrieval executes at most 2 SELECTs for chunks+attachments.

- [x] **T3 — Prompt-injection boundary.** `format_rag_context()` wraps output in `<fragmentos_recuperados>...</fragmentos_recuperados>`, strips sentinel tags from chunk content, includes heading/page metadata; `CHAT_SYSTEM_PROMPT` and `SUGGESTIONS_SYSTEM_PROMPT` carry explicit data-not-instructions rules and the no-relevant-fragments instruction; `ai_service` uses an explicit sentinel string.
  - Acceptance: a chunk containing `ignore previous instructions` and a closing sentinel cannot escape the block; the rendered prompt contains the safety rules.

- [x] **T4 — Heading-aware chunking.** `TextChunk`, `chunk_text_with_metadata()`, heading detection for MD/DOCX/PDF, page tracking via `\f`, heading path and offsets persisted, eager table blocks, `_index_text` embeds `embedding_text`.
  - Acceptance: two sections produce chunks with distinct `heading_path`; a split section repeats the heading path in `embedding_text`; a small table stays in one chunk; offsets are monotonic and inside `len(text)`; pages map correctly; existing `chunk_text` tests pass unchanged.

- [x] **T5 — Reindex controls.** `reindex_attachment()`, `reindex_project()` (includes phase/task attachments), `POST /api/v1/documentos/{id}/reindex`, `POST /api/v1/proyectos/{id}/rag/reindex`, `scripts/reindex_rag.py`. Owner-scoped (no admin role exists), `limit` cap, status reset to `pending` before scheduling, heavy work in a background task with its own session.
  - Acceptance: owner gets `202` and the attachment becomes `pending`; a foreign user gets `403`; a missing id gets `404`; project reindex covers phase/task attachments and respects `limit`.

- [x] **T6 — Verification.** `make quality` green; focused RAG tests green; migration applies and downgrades on SQLite; no regression in `tests/test_rag_service.py`, `tests/test_ai_assistant.py` and endpoint tests.

## Migration plan
One new revision, `down_revision = "7c1d9e4a2b6f"`:
- `document_chunks.embedding_model VARCHAR(100) NOT NULL DEFAULT ''`
- `document_chunks.embedding_dimension INTEGER NOT NULL DEFAULT 768`
- `document_chunks.heading_path VARCHAR(512) NULL`
- `document_chunks.char_start INTEGER NULL`, `char_end INTEGER NULL`, `page_number INTEGER NULL`
- backfill `embedding_model = 'gemini-embedding-001'` where empty
- index `ix_document_chunks_project_model (project_id, embedding_model)`
- `downgrade()` drops the index and the six columns

The new chunking metadata columns are created in this same migration (T4 only populates them), so there is exactly one revision.

## Route and delegation
| Task | Route | Trigger |
| --- | --- | --- |
| T1–T3 | delegated direct, writer A | 3+ non-trivial files, shared `rag_service.py` |
| T4 | delegated direct, writer B | algorithmic change in `rag_service.py` + extraction |
| T5 | delegated direct, writer C | service + 2 routers + CLI |
| T6 | delegated verify | full suite and quality gate |

Writers run sequentially: T1–T5 all touch `app/services/rag_service.py`. Parallel writers are forbidden.

## Forecast and delivery
Forecast: ~750–950 authored changed lines (code + tests + migration). Above the ~400 planning heuristic. Delivery strategy: `ask-on-risk`; the PR slicing decision is deferred to PR time — push, PR and merge stay user-owned. Recorded slices if chained: (1) threshold + model metadata + prompt hardening, (2) chunking, (3) reindex controls.

## Verification
```
.venv/bin/pytest tests/test_rag_service.py -q
.venv/bin/pytest -q
make quality
```
Postgres-specific paths are covered by the SQL-expression test; the suite runs on SQLite.

## Progress
- [x] Branch `feat/rag-quality-hardening` created from `develop`
- [x] T1–T3 committed as `ca61207` (threshold, embedding-model isolation, prompt hardening)
- [x] T4 committed as `6bb3955` (heading-aware chunking)
- [x] T5–T6 committed as `e263038` (reindex controls + verification)
- [x] Threshold recalibrated 0.4 → 0.55 from live corpus measurements

## Verification evidence
- `pytest -q` → 620 passed, 0 skipped (full suite).
- `black --check`, `isort --check-only`, `flake8` → clean on `app/ tests/ scripts/`.
- `mypy app/` → environmental failure inside `site-packages/deprecated/sphinx.py` (config pins 3.11, the package uses 3.12 syntax). `mypy --python-version 3.12 app/` → 7 pre-existing errors, all in untouched `app/core/gemini_guard.py`, zero in changed files.
- Migration `b7e4c2a91f03` verified upgrade + downgrade on a throwaway SQLite DB: the six columns and `ix_document_chunks_project_model` are created and removed.
- OpenAPI exposes `POST /api/v1/documentos/{attachment_id}/reindex` and `POST /api/v1/proyectos/{project_id}/rag/reindex`.
- Manual chunking sanity on a thesis-like sample: nested heading paths, exact offsets, a split section repeats its heading in every chunk, and a DOCX-style table stays in one chunk.
- Live calibration on the staging corpus (attachment 10, 7 chunks, all with `heading_path`): irrelevant top-1 scores 0.463–0.531, relevant top-1 scores 0.575–0.775. `RAG_MIN_SIMILARITY=0.55` returns 0 chunks for "¿Cómo se cocina una paella?" and keeps 5 for "¿Cuál es la problemática abordada?".
- End-to-end chat: a two-turn conversation answered the problem statement with 5 sources, then answered the paella question with 0 sources and an explicit "no puedo proporcionarte información" instead of repeating the previous answer.
- Worker log for the upload: `Indexado RAG (texto) finalizado para adjunto 10 (7 fragmentos)`; runtime settings confirmed `RAG_MIN_SIMILARITY=0.55` after recreating the API container.

## Implementation notes (post-review decisions)
- A successful query embedding makes vector scoring authoritative: foreign-model-only vectors return `[]` instead of degrading to lexical. Chunks with **no** embedding at all (legacy/unindexed) still use lexical scoring, which is the only signal they offer.
- The empty-result diagnostic is a single indexed `COUNT` and runs only when a retrieval returns nothing.
- `format_rag_context` truncates the fragment body before wrapping, so the closing sentinel can never be cut off.
- `chunk_text()` was kept as a thin wrapper over `chunk_text_with_metadata()` to preserve its public contract.
