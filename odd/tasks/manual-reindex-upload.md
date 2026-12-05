# Feature: manual-reindex-upload — reindex RAG by re-uploading the source file

File locator: `odd/tasks/manual-reindex-upload.md`

Branch: `feat/manual-reindex-upload`

## Objective
Allow the document owner to restore a missing physical file by uploading it through the API and immediately re-queue its RAG indexing, without adding file search or external storage.

## Problem
RAG extraction reads the attachment's `file_path` from local disk. On hosts with ephemeral `/uploads` (for example after a redeploy), the file is gone and both the text-based and file-based indexing tasks fail, leaving `indexing_status = error`. The database stores attachment metadata and chunks, not the document bytes, so there is no source to reindex until the file is restored.

## Scope
### In scope
1. Owner-scoped endpoint `POST /api/v1/documentos/{attachment_id}/reindex/upload` (multipart `file`) that overwrites the attachment's stored physical path, updates `file_name`, `file_size`, leaves `indexing_status = pending`, keeps `file_type`, and returns `202 {"attachment_id": ..., "status": "queued"}`.
2. Reuse the existing reindex scheduling path (`rag_service.run_reindex`) in a Starlette background task.
3. Tests for success, 404, 403, invalid file type, and restored bytes.

### Out of scope
- Any search/discovery of documents on disk or by name.
- Object storage, buckets, S3, or other storage backends.
- Frontend changes.
- Database migrations.

## Constraints
- Keep layer separation: endpoint validates ownership, service writes the file and metadata, RAG service schedules.
- Reject non-PDF/DOCX using the existing `FileUtils` validation and limits; same Spanish error style as the current endpoints.
- Do not change the existing non-upload reindex endpoint contract.
- Do not commit or push.

## Checklist

- [x] **T1 — Restore service.** `AttachmentService.replace_attachment_file(db, attachment, file)` validates type/size, overwrites `attachment.file_path` (creating parent directories), updates `file_name`, `file_size`, sets `indexing_status = pending`, keeps `file_type`, commits and refreshes; storage failures return 500.
  - Acceptance: missing file is recreated byte-for-byte at the stored path; `file_name`/`file_size` match upload; `file_type`/`file_path` stay consistent; status is `pending`.

- [x] **T2 — Upload reindex endpoint.** `POST /api/v1/documentos/{attachment_id}/reindex/upload` authorizes owner access through `rag_service.authorize_attachment_reindex` (add a `mark_pending: bool = True` flag so the service can set pending after the write), restores the file, schedules `run_reindex`, and returns 202.
  - Acceptance: owner 202 + `run_reindex` called once with `[attachment_id]`; foreign owner 403 with no write; missing attachment 404; invalid type 400.

- [x] **T3 — Tests and verification.** RED first on the new tests, then GREEN; targeted attachment and RAG tests pass; `black --check`, `isort --check-only`, `flake8`, and `mypy` pass for the changed code.
  - Acceptance: focused suites green and no regression in existing reindex tests.

## Verification

- RED: `.venv/bin/pytest tests/test_api/test_attachments.py -q -k reindex_upload` → 3 failed, 1 passed (unknown route 404).
- GREEN: `.venv/bin/pytest tests/test_api/test_attachments.py -q` → 46 passed.
- GREEN: `.venv/bin/pytest tests/test_services/test_rag_reindex.py tests/test_rag_service.py -q` → 75 passed.
- `black --check`, `isort --check-only`, `flake8` on the changed files → clean.
- `mypy app/` cannot run in this venv: Python 3.12.10 vs the pinned `python_version = 3.11`; it aborts on a third-party `deprecated/sphinx.py` syntax error. Pre-existing environment issue, unrelated to these changes. `mypy --python-version 3.12` on the changed modules reports no errors.
- Note: the two pytest suites share `sqlite:///./test.db`; run them sequentially.

## Route and delegation
| Task | Route | Trigger |
| --- | --- | --- |
| T1, T2, T3 | delegated writer | 2+ non-trivial files |
| Verification | same writer | required commands |

## Review-fix checklist

- [x] R1 — Run synchronous `authorize_attachment_reindex` and `replace_attachment_file` in a threadpool sequentially in `reindex_document_with_upload`; keep one DB session used one thread at a time; import `run_in_threadpool`.
- [x] R2 — Return a Pydantic `app/schemas/` response model with `attachment_id` + `status` and `response_model` for `POST /{attachment_id}/reindex/upload`; no `dict[str, Any]`.
- [x] R3 — Reject zero-byte uploads in `replace_attachment_file` with HTTP 400 before writing bytes or changing metadata; keep upper-size validation.
- [x] R4 — Stage replacement bytes separately in `replace_attachment_file`; keep existing file recoverable until metadata commit; restore previous file + metadata on write/commit failure; replace only after update succeeds.
- [x] R5 — Reject legacy `.doc` uploads in `replace_attachment_file` before saving; accept PDF/DOCX; keep `FileUtils.validate_file_type` unchanged.
- [x] R6 — Validate uploaded format compatible with stored path suffix before writing bytes and before `attachment.file_type`; reject HTTP 400 on mismatch; do not change `file_type`.

## Review-fix verification

- `.venv/bin/pytest tests/test_api/test_attachments.py tests/test_services/test_attachment_service.py -q` → 83 passed.
- `.venv/bin/pytest -q` → 634 passed.
- `.venv/bin/black` + `.venv/bin/isort` on changed files → clean.
- `make quality` → black/isort/flake8 passed; `mypy app` blocked by pre-existing venv/pinned-Python `deprecated/sphinx.py` syntax error. `mypy app --python-version 3.12` → 7 pre-existing `app/core/gemini_guard.py` errors. Changed modules with `--follow-imports=skip` → no issues.
- No work-unit commit created: `make quality` is not fully green in this environment and no commit was requested.

## Delivery
Forecast: ~150–220 authored changed lines. Under the 400-line heuristic. Strategy `ask-on-risk`; no slice boundary reached. No commit requested.
