#!/usr/bin/env python3
"""Reindex existing attachments into the RAG vector index.

Operator tool: it performs no ownership checks. It resets the selected
attachments to ``pending`` and enqueues them through the same service path the
API uses, so extraction and embedding happen in the Celery worker.

Examples:
    python scripts/reindex_rag.py --attachment 12 --attachment 34 --dry-run
    python scripts/reindex_rag.py --project 7 --limit 20 --yes
    python scripts/reindex_rag.py --all --limit 50 --yes
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.models.attachment import Attachment  # noqa: E402
from app.services.rag_service import rag_service  # noqa: E402

CONFIRM_THRESHOLD = 10


def _positive_int(value: str) -> int:
    """argparse type: reject zero and negative limits."""
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("debe ser un entero positivo")
    return number


def _unique_sorted(ids: Sequence[int]) -> list[int]:
    return sorted({int(attachment_id) for attachment_id in ids})


def _all_attachment_ids(db: Session, limit: int) -> list[int]:
    stmt = select(Attachment.id).order_by(Attachment.id.asc()).limit(limit)
    return [int(row[0]) for row in db.execute(stmt).all()]


def _collect_ids(db: Session, args: argparse.Namespace) -> list[int]:
    """Gather the target IDs from the requested source, ascending and unique."""
    if args.attachment:
        return _unique_sorted(args.attachment)
    if args.project is not None:
        return rag_service.project_attachment_ids(db, args.project, args.limit)
    return _all_attachment_ids(db, args.limit)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reindexa adjuntos existentes en el índice RAG.",
    )
    parser.add_argument(
        "--attachment",
        action="append",
        type=int,
        default=[],
        metavar="ID",
        help="ID de adjunto a reindexar (repetible).",
    )
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument(
        "--project",
        type=int,
        metavar="ID",
        help="Reindexar los adjuntos del proyecto (incluye fases y tareas).",
    )
    sources.add_argument(
        "--all",
        action="store_true",
        help="Reindexar todos los adjuntos, acotado por --limit.",
    )
    parser.add_argument(
        "--limit",
        type=_positive_int,
        default=50,
        help="Máximo de adjuntos para --project/--all (default: 50).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo mostrar los IDs seleccionados; no modifica nada.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=f"Confirmar lotes de más de {CONFIRM_THRESHOLD} adjuntos.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.attachment and args.project is None and not args.all:
        parser.error("Indique --attachment, --project o --all")
    if args.attachment and (args.project is not None or args.all):
        parser.error("--attachment no se combina con --project ni --all")

    db = SessionLocal()
    try:
        ids = _collect_ids(db, args)
        print(f"Adjuntos seleccionados ({len(ids)}): {ids}")

        if not ids:
            print(
                json.dumps(
                    {
                        "attachment_ids": [],
                        "dry_run": args.dry_run,
                        "queued": 0,
                        "failed": 0,
                        "disabled": 0,
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        if args.dry_run:
            print(
                json.dumps(
                    {
                        "attachment_ids": ids,
                        "dry_run": True,
                        "queued": 0,
                        "failed": 0,
                        "disabled": 0,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0

        if len(ids) > CONFIRM_THRESHOLD and not args.yes:
            parser.error(
                f"Reindexar {len(ids)} adjuntos requiere --yes "
                "(o use --dry-run para revisarlos)"
            )

        reset = rag_service.reset_indexing_status(db, ids)
        summary = rag_service.run_reindex(ids)
        print(
            json.dumps(
                {
                    "attachment_ids": ids,
                    "dry_run": False,
                    "reset": reset,
                    "queued": summary["queued"],
                    "failed": summary["failed"],
                    "disabled": summary["disabled"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
