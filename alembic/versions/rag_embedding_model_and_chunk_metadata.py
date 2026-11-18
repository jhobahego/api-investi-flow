"""add embedding model metadata and chunk offsets to document_chunks

Revision ID: b7e4c2a91f03
Revises: 7c1d9e4a2b6f
Create Date: 2026-11-17

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e4c2a91f03"
down_revision: Union[str, Sequence[str], None] = "7c1d9e4a2b6f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add embedding-model metadata, offsets and the model-filter index."""
    with op.batch_alter_table("document_chunks") as batch_op:
        batch_op.add_column(
            sa.Column(
                "embedding_model",
                sa.String(length=100),
                nullable=False,
                server_default="",
            )
        )
        batch_op.add_column(
            sa.Column(
                "embedding_dimension",
                sa.Integer(),
                nullable=False,
                server_default="768",
            )
        )
        batch_op.add_column(
            sa.Column("heading_path", sa.String(length=512), nullable=True)
        )
        batch_op.add_column(sa.Column("char_start", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("char_end", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("page_number", sa.Integer(), nullable=True))
        batch_op.create_index(
            "ix_document_chunks_project_model",
            ["project_id", "embedding_model"],
            unique=False,
        )

    # Historically every vector came from this model; make the space explicit
    # before retrieval starts filtering by it.
    op.execute(
        "UPDATE document_chunks SET embedding_model = 'gemini-embedding-001' "
        "WHERE embedding_model = ''"
    )


def downgrade() -> None:
    """Drop the model-filter index and the six added columns."""
    with op.batch_alter_table("document_chunks") as batch_op:
        batch_op.drop_index("ix_document_chunks_project_model")
        batch_op.drop_column("page_number")
        batch_op.drop_column("char_end")
        batch_op.drop_column("char_start")
        batch_op.drop_column("heading_path")
        batch_op.drop_column("embedding_dimension")
        batch_op.drop_column("embedding_model")
