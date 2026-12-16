"""Schemas for user personalization preferences."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class UserPreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    focus_keywords: list[str]
    muted_keywords: list[str]
    category_quotas: dict[str, int]
    keyword_boost: float
    mute_penalty: float


class UserPreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    focus_keywords: list[str] | None = Field(default=None, max_length=100)
    muted_keywords: list[str] | None = Field(default=None, max_length=100)
    category_quotas: dict[str, int] | None = None
    keyword_boost: float | None = Field(default=None, ge=0.0, le=50.0)
    mute_penalty: float | None = Field(default=None, ge=0.0, le=100.0)
