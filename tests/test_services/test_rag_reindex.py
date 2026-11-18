"""Tests for the RAG reindex controls: id collection, authorization and runs."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.models.attachment import Attachment, FileType, IndexingStatus
from app.models.project import Project
from app.models.user import User
from app.services.rag_service import rag_service
from tests.test_db_config import TestingSessionLocal


def _make_attachment(db_session, **kwargs) -> Attachment:
    """Create and persist a minimal attachment for the given parent."""
    attachment = Attachment(
        file_name=kwargs.pop("file_name", "documento.docx"),
        file_path=kwargs.pop("file_path", "/tmp/documento.docx"),
        file_type=kwargs.pop("file_type", FileType.DOCX),
        file_size=kwargs.pop("file_size", 1024),
        **kwargs,
    )
    db_session.add(attachment)
    db_session.commit()
    db_session.refresh(attachment)
    return attachment


def _make_foreign_user(db_session, email: str = "other@example.com") -> User:
    user = User(
        email=email,
        full_name="Other User",
        hashed_password="hashed_password",
        phone_number="+573009998877",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_project(db_session, owner_id: int, name: str = "Other Project") -> Project:
    project = Project(name=name, owner_id=owner_id)
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


def _bind_session(monkeypatch) -> None:
    """Route the service's SessionLocal to the test database."""
    monkeypatch.setattr("app.services.rag_service.SessionLocal", TestingSessionLocal)


# ------------------------------------------------- project_attachment_ids
def test_project_attachment_ids_collects_project_phase_and_task(
    db_session, test_project, test_phase, test_task
):
    project_attachment = _make_attachment(db_session, project_id=test_project.id)
    phase_attachment = _make_attachment(db_session, phase_id=test_phase.id)
    task_attachment = _make_attachment(db_session, task_id=test_task.id)
    other_project = _make_project(db_session, test_project.owner_id)
    other_attachment = _make_attachment(db_session, project_id=other_project.id)

    ids = rag_service.project_attachment_ids(db_session, test_project.id)

    expected = sorted([project_attachment.id, phase_attachment.id, task_attachment.id])
    assert ids == expected
    assert other_attachment.id not in ids


def test_project_attachment_ids_respects_limit(
    db_session, test_project, test_phase, test_task
):
    created = [
        _make_attachment(db_session, project_id=test_project.id).id,
        _make_attachment(db_session, phase_id=test_phase.id).id,
        _make_attachment(db_session, task_id=test_task.id).id,
    ]

    ids = rag_service.project_attachment_ids(db_session, test_project.id, limit=2)

    assert ids == sorted(created)[:2]


def test_project_attachment_ids_returns_empty_for_other_project(
    db_session, test_project
):
    other_project = _make_project(db_session, test_project.owner_id)

    assert rag_service.project_attachment_ids(db_session, other_project.id) == []


# ----------------------------------------------------- reset_indexing_status
def test_reset_indexing_status_updates_only_the_given_rows(
    db_session, test_project, test_phase, test_task
):
    target = [
        _make_attachment(
            db_session, project_id=test_project.id, indexing_status="indexed"
        ),
        _make_attachment(db_session, phase_id=test_phase.id, indexing_status="error"),
        _make_attachment(db_session, task_id=test_task.id, indexing_status="indexed"),
    ]
    other_project = _make_project(db_session, test_project.owner_id)
    untouched = _make_attachment(
        db_session, project_id=other_project.id, indexing_status="indexed"
    )

    count = rag_service.reset_indexing_status(db_session, [row.id for row in target])

    assert count == len(target)
    for row in target:
        db_session.refresh(row)
        assert row.indexing_status == IndexingStatus.PENDING.value
    db_session.refresh(untouched)
    assert untouched.indexing_status == IndexingStatus.INDEXED.value


def test_reset_indexing_status_with_no_ids_updates_nothing(db_session):
    assert rag_service.reset_indexing_status(db_session, []) == 0


# ------------------------------------------------ authorize_attachment_reindex
def test_authorize_attachment_reindex_missing_returns_404(db_session, test_user):
    with pytest.raises(HTTPException) as exc_info:
        rag_service.authorize_attachment_reindex(db_session, 999999, test_user.id)

    assert exc_info.value.status_code == 404


def test_authorize_attachment_reindex_foreign_owner_returns_403(
    db_session, test_project
):
    attachment = _make_attachment(db_session, project_id=test_project.id)
    foreign_user = _make_foreign_user(db_session)

    with pytest.raises(HTTPException) as exc_info:
        rag_service.authorize_attachment_reindex(
            db_session, attachment.id, foreign_user.id
        )

    assert exc_info.value.status_code == 403


def test_authorize_attachment_reindex_deleted_project_returns_403(
    db_session, test_project, test_user
):
    attachment = _make_attachment(db_session, project_id=test_project.id)
    test_project.deleted_at = datetime.now(timezone.utc)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        rag_service.authorize_attachment_reindex(
            db_session, attachment.id, test_user.id
        )

    assert exc_info.value.status_code == 403


def test_authorize_attachment_reindex_owner_sets_pending(
    db_session, test_project, test_user
):
    attachment = _make_attachment(
        db_session, project_id=test_project.id, indexing_status="indexed"
    )

    result = rag_service.authorize_attachment_reindex(
        db_session, attachment.id, test_user.id
    )

    assert result.id == attachment.id
    assert result.indexing_status == IndexingStatus.PENDING.value
    db_session.refresh(attachment)
    assert attachment.indexing_status == IndexingStatus.PENDING.value


def test_authorize_attachment_reindex_resolves_task_parent(
    db_session, test_task, test_user
):
    attachment = _make_attachment(
        db_session, task_id=test_task.id, indexing_status="indexed"
    )

    result = rag_service.authorize_attachment_reindex(
        db_session, attachment.id, test_user.id
    )

    assert result.indexing_status == IndexingStatus.PENDING.value


# -------------------------------------------------- authorize_project_reindex
def test_authorize_project_reindex_unknown_returns_404(db_session, test_user):
    with pytest.raises(HTTPException) as exc_info:
        rag_service.authorize_project_reindex(db_session, 999999, test_user.id)

    assert exc_info.value.status_code == 404


def test_authorize_project_reindex_soft_deleted_returns_404(
    db_session, test_project, test_user
):
    test_project.deleted_at = datetime.now(timezone.utc)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        rag_service.authorize_project_reindex(db_session, test_project.id, test_user.id)

    assert exc_info.value.status_code == 404


def test_authorize_project_reindex_foreign_owner_returns_403(db_session, test_project):
    foreign_user = _make_foreign_user(db_session)

    with pytest.raises(HTTPException) as exc_info:
        rag_service.authorize_project_reindex(
            db_session, test_project.id, foreign_user.id
        )

    assert exc_info.value.status_code == 403


def test_authorize_project_reindex_resets_every_parent(
    db_session, test_project, test_phase, test_task, test_user
):
    attachments = [
        _make_attachment(
            db_session, project_id=test_project.id, indexing_status="indexed"
        ),
        _make_attachment(db_session, phase_id=test_phase.id, indexing_status="error"),
        _make_attachment(db_session, task_id=test_task.id, indexing_status="indexed"),
    ]

    ids = rag_service.authorize_project_reindex(
        db_session, test_project.id, test_user.id
    )

    assert ids == sorted(row.id for row in attachments)
    for row in attachments:
        db_session.refresh(row)
        assert row.indexing_status == IndexingStatus.PENDING.value


# --------------------------------------------------------------- run_reindex
def test_run_reindex_counts_queued(
    db_session, test_project, test_phase, test_task, monkeypatch
):
    attachments = [
        _make_attachment(db_session, project_id=test_project.id),
        _make_attachment(db_session, phase_id=test_phase.id),
        _make_attachment(db_session, task_id=test_task.id),
    ]
    _bind_session(monkeypatch)
    monkeypatch.setattr(rag_service, "indexing_enabled", lambda: True)
    recorded: list[int] = []

    def _enqueue(attachment: Attachment) -> bool:
        recorded.append(attachment.id)
        return True

    monkeypatch.setattr(rag_service, "enqueue_attachment_text_indexing", _enqueue)

    summary = rag_service.run_reindex([row.id for row in attachments])

    assert summary == {"queued": 3, "failed": 0, "disabled": 0}
    assert sorted(recorded) == sorted(row.id for row in attachments)


def test_run_reindex_continues_after_item_failure(
    db_session, test_project, test_phase, test_task, monkeypatch
):
    attachments = [
        _make_attachment(db_session, project_id=test_project.id),
        _make_attachment(db_session, phase_id=test_phase.id),
        _make_attachment(db_session, task_id=test_task.id),
    ]
    failing_id = attachments[1].id
    _bind_session(monkeypatch)
    monkeypatch.setattr(rag_service, "indexing_enabled", lambda: True)
    recorded: list[int] = []

    def _enqueue(attachment: Attachment) -> bool:
        if attachment.id == failing_id:
            raise RuntimeError("broker caído")
        recorded.append(attachment.id)
        return True

    monkeypatch.setattr(rag_service, "enqueue_attachment_text_indexing", _enqueue)

    summary = rag_service.run_reindex([row.id for row in attachments])

    assert summary == {"queued": 2, "failed": 1, "disabled": 0}
    assert failing_id not in recorded
    assert len(recorded) == 2


def test_run_reindex_counts_missing_attachment_as_failed(
    db_session, test_project, monkeypatch
):
    attachment = _make_attachment(db_session, project_id=test_project.id)
    _bind_session(monkeypatch)
    monkeypatch.setattr(rag_service, "indexing_enabled", lambda: True)
    monkeypatch.setattr(
        rag_service, "enqueue_attachment_text_indexing", lambda _attachment: True
    )

    summary = rag_service.run_reindex([attachment.id, 999999])

    assert summary == {"queued": 1, "failed": 1, "disabled": 0}


def test_run_reindex_disabled_counts_everything_without_enqueue(
    db_session, test_project, test_phase, test_task, monkeypatch
):
    attachments = [
        _make_attachment(db_session, project_id=test_project.id),
        _make_attachment(db_session, phase_id=test_phase.id),
    ]
    monkeypatch.setattr(rag_service, "indexing_enabled", lambda: False)
    enqueue = MagicMock(return_value=True)
    monkeypatch.setattr(rag_service, "enqueue_attachment_text_indexing", enqueue)

    summary = rag_service.run_reindex([row.id for row in attachments])

    assert summary == {"queued": 0, "failed": 0, "disabled": 2}
    enqueue.assert_not_called()


def test_run_reindex_with_no_ids_returns_zeroes(monkeypatch):
    monkeypatch.setattr(rag_service, "indexing_enabled", lambda: True)

    assert rag_service.run_reindex([]) == {"queued": 0, "failed": 0, "disabled": 0}
