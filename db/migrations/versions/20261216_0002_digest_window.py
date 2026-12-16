"""Add rolling window bounds to daily_digests.

Revision ID: 20261216_0002
Revises: 20260909_0001
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261216_0002"
down_revision: str | None = "20260909_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("daily_digests", sa.Column("window_start", sa.DateTime(timezone=True), nullable=True))
    op.add_column("daily_digests", sa.Column("window_end", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("daily_digests", "window_end")
    op.drop_column("daily_digests", "window_start")
