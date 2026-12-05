"""Schemas for RAG reindexing responses."""

from pydantic import BaseModel, Field


class ReindexUploadResponse(BaseModel):
    """Response returned after restoring a file and queueing RAG reindex."""

    attachment_id: int = Field(..., description="Identifier of the restored attachment")
    status: str = Field(..., description="Reindex scheduling status")
