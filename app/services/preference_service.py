"""Transparent personal preference scoring, mute filtering, and category quotas."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.preference import UserPreference


def _clean_keywords(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        item = raw.strip()
        if not item:
            continue
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


@dataclass(slots=True)
class PreferenceProfile:
    """In-memory snapshot of a user's personalization settings."""

    focus_keywords: list[str] = field(default_factory=list)
    muted_keywords: list[str] = field(default_factory=list)
    category_quotas: dict[str, int] = field(default_factory=dict)
    keyword_boost: float = 12.0
    mute_penalty: float = 30.0

    @classmethod
    def from_model(cls, model: UserPreference | None) -> PreferenceProfile:
        if model is None:
            return cls()
        return cls(
            focus_keywords=_clean_keywords(model.focus_keywords or []),
            muted_keywords=_clean_keywords(model.muted_keywords or []),
            category_quotas={str(k): int(v) for k, v in (model.category_quotas or {}).items()},
            keyword_boost=float(model.keyword_boost),
            mute_penalty=float(model.mute_penalty),
        )

    def is_muted(self, *texts: str | None) -> bool:
        if not self.muted_keywords:
            return False
        haystack = " ".join((t or "") for t in texts).casefold()
        return any(kw.casefold() in haystack for kw in self.muted_keywords)

    def matched_focus_keywords(self, *texts: str | None) -> list[str]:
        if not self.focus_keywords:
            return []
        haystack = " ".join((t or "") for t in texts).casefold()
        return [kw for kw in self.focus_keywords if kw.casefold() in haystack]

    def adjust_score(self, base_score: float, *texts: str | None) -> float:
        """Apply transparent focus keyword boost (capped at 100) and mute penalty."""

        score = float(base_score)
        hits = self.matched_focus_keywords(*texts)
        if hits:
            bonus = min(self.keyword_boost * len(hits), self.keyword_boost * 2.0)
            score += bonus
        if self.is_muted(*texts):
            score -= self.mute_penalty
        return round(max(0.0, min(100.0, score)), 2)

    def quota_for(self, category: str, *, default: int = 3) -> int:
        if category in self.category_quotas:
            return max(0, min(10, int(self.category_quotas[category])))
        return default


class PreferenceService:
    """Persist and load per-user personalization preferences."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: UUID) -> UserPreference | None:
        return cast(
            UserPreference | None,
            await self.session.scalar(select(UserPreference).where(UserPreference.user_id == user_id)),
        )

    async def get_or_create(self, user_id: UUID) -> UserPreference:
        existing = await self.get(user_id)
        if existing is not None:
            return existing
        pref = UserPreference(
            user_id=user_id,
            focus_keywords=[],
            muted_keywords=[],
            category_quotas={},
            keyword_boost=12.0,
            mute_penalty=30.0,
        )
        self.session.add(pref)
        await self.session.commit()
        await self.session.refresh(pref)
        return pref

    async def update(
        self,
        user_id: UUID,
        *,
        focus_keywords: list[str] | None = None,
        muted_keywords: list[str] | None = None,
        category_quotas: dict[str, int] | None = None,
        keyword_boost: float | None = None,
        mute_penalty: float | None = None,
    ) -> UserPreference:
        pref = await self.get_or_create(user_id)
        if focus_keywords is not None:
            pref.focus_keywords = _clean_keywords(focus_keywords)
        if muted_keywords is not None:
            pref.muted_keywords = _clean_keywords(muted_keywords)
        if category_quotas is not None:
            pref.category_quotas = {
                str(category).strip(): max(0, min(10, int(quota)))
                for category, quota in category_quotas.items()
                if str(category).strip()
            }
        if keyword_boost is not None:
            pref.keyword_boost = float(keyword_boost)
        if mute_penalty is not None:
            pref.mute_penalty = float(mute_penalty)
        await self.session.commit()
        await self.session.refresh(pref)
        return pref


__all__ = ["PreferenceProfile", "PreferenceService"]
