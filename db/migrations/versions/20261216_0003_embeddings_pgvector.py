"""Add embedding columns and PostgreSQL pgvector HNSW indexes.

Revision ID: 20261216_0003
Revises: 20261216_0002
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.types import DEFAULT_EMBEDDING_DIM, EmbeddingVector

revision: str = "20261216_0003"
down_revision: str | None = "20261216_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    column_type = EmbeddingVector(DEFAULT_EMBEDDING_DIM)
    op.add_column("news_items", sa.Column("embedding", column_type, nullable=True))
    op.add_column("news_events", sa.Column("embedding", column_type, nullable=True))

    if is_pg:
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_news_items_embedding_hnsw "
            "ON news_items USING hnsw (embedding vector_cosine_ops)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_news_events_embedding_hnsw "
            "ON news_events USING hnsw (embedding vector_cosine_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_news_events_embedding_hnsw")
        op.execute("DROP INDEX IF EXISTS ix_news_items_embedding_hnsw")
    op.drop_column("news_events", "embedding")
    op.drop_column("news_items", "embedding")
