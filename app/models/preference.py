"""User personalization preferences model."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import JSON, Float, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.conversation import User


class UserPreference(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Transparent keyword weighting, mute filters, and per-category quotas."""

    __tablename__ = "user_preferences"
    __table_args__ = (UniqueConstraint("user_id", name="uq_user_preferences_user_id"),)

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    focus_keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    muted_keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    category_quotas: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    keyword_boost: Mapped[float] = mapped_column(Float, nullable=False, default=12.0, server_default="12")
    mute_penalty: Mapped[float] = mapped_column(Float, nullable=False, default=30.0, server_default="30")

    user: Mapped[User] = relationship()


__all__ = ["UserPreference"]
