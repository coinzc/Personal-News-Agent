"""Add full-text article fields, event briefing JSON, and user preferences table.

Revision ID: 20261216_0004
Revises: 20261216_0003
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261216_0004"
down_revision: str | None = "20261216_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("news_items", sa.Column("full_text", sa.Text(), nullable=True))
    op.add_column(
        "news_items",
        sa.Column("full_text_status", sa.String(16), nullable=False, server_default="pending"),
    )
    op.add_column("news_items", sa.Column("full_text_fetched_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "news_events",
        sa.Column("briefing", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )

    uuid = sa.Uuid(as_uuid=True)
    op.create_table(
        "user_preferences",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("focus_keywords", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("muted_keywords", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("category_quotas", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("keyword_boost", sa.Float(), nullable=False, server_default="12"),
        sa.Column("mute_penalty", sa.Float(), nullable=False, server_default="30"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", name="uq_user_preferences_user_id"),
    )


def downgrade() -> None:
    op.drop_table("user_preferences")
    op.drop_column("news_events", "briefing")
    op.drop_column("news_items", "full_text_fetched_at")
    op.drop_column("news_items", "full_text_status")
    op.drop_column("news_items", "full_text")
