"""Validated contracts shared by LLM providers and news LLM services."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


def _join_text_items(items: list[str]) -> str:
    merged: list[str] = []
    for part in items:
        if not merged:
            merged.append(part)
            continue
        prev = merged[-1]
        if prev[-1].isascii() and part[0].isascii() and prev[-1] not in " \n":
            merged.append(" " + part)
        else:
            merged.append(part)
    return "".join(merged)


def _coerce_text(value: Any, *, allow_none: bool = False) -> Any:
    if value is None:
        return None if allow_none else value
    if isinstance(value, list):
        parts = [str(item).strip() for item in value if item is not None and str(item).strip()]
        if not parts:
            return None if allow_none else ""
        value = _join_text_items(parts)
    if isinstance(value, str):
        cleaned = value.strip()
        if allow_none and (not cleaned or cleaned.lower() in {"null", "none", "n/a", "无"}):
            return None
        return cleaned
    return value


def _coerce_str_list(value: Any, *, max_items: int) -> Any:
    if value is None:
        return []
    if isinstance(value, str):
        import re

        parts = [part.strip() for part in re.split(r"[、,，;；\n]+", value) if part.strip()]
        return parts[:max_items]
    if isinstance(value, list):
        parts = [str(item).strip() for item in value if item is not None and str(item).strip()]
        return parts[:max_items]
    return value


class StrictLLMSchema(BaseModel):
    """Reject unexpected model fields instead of silently accepting them."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TokenUsage(StrictLLMSchema):
    """Token accounting reported by a model provider."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class LLMResponse(StrictLLMSchema):
    """Provider-neutral text response plus operational metadata."""

    content: str
    model: str
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float = Field(ge=0.0)
    finish_reason: str | None = None
    tool_calls: list[LLMToolCall] = Field(default_factory=list)


class LLMToolCall(StrictLLMSchema):
    """Provider-neutral function tool call requested by the model."""

    id: str
    name: str
    arguments: dict[str, object] = Field(default_factory=dict)


class NewsClassification(StrictLLMSchema):
    """Validated classification emitted by the model."""

    category: str = Field(min_length=1, max_length=64)
    subcategory: str | None = Field(default=None, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    tags: list[str] = Field(default_factory=list, max_length=10)


class NewsSummary(StrictLLMSchema):
    """Grounded summary output for an article."""

    # Providers occasionally add harmless metadata or omit provenance while
    # translating long articles; the service restores the trusted source URL.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    summary: str | None = Field(default=None, max_length=2_000)
    key_points: list[str] = Field(default_factory=list, max_length=8)
    source_url: HttpUrl | None = None
    title_zh: str | None = Field(default=None, max_length=500)
    summary_zh: str | None = Field(default=None, max_length=2_000)

    @field_validator("summary", "title_zh", "summary_zh", mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: Any) -> Any:
        return _coerce_text(value, allow_none=True)

    @field_validator("key_points", mode="before")
    @classmethod
    def _normalize_key_points(cls, value: Any) -> Any:
        return _coerce_str_list(value, max_items=8)


class NewsTranslation(StrictLLMSchema):
    """Dedicated Simplified Chinese translation for delivery text."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    title_zh: str = Field(min_length=1, max_length=500)
    summary_zh: str = Field(min_length=1, max_length=2_000)

    @field_validator("title_zh", "summary_zh", mode="before")
    @classmethod
    def _normalize_required_text(cls, value: Any) -> Any:
        return _coerce_text(value, allow_none=False)


class NewsRanking(StrictLLMSchema):
    """LLM-assisted ranking factors; final score remains deterministic."""

    importance: float = Field(ge=0.0, le=100.0)
    impact: float = Field(ge=0.0, le=100.0)
    novelty: float = Field(ge=0.0, le=100.0)
    credibility: float = Field(ge=0.0, le=100.0)
    relevance: float = Field(ge=0.0, le=100.0)
    importance_score: float = Field(default=0.0, ge=0.0, le=100.0)


class NewsRankingFactors(StrictLLMSchema):
    """Model-only factors used to derive a deterministic final score."""

    importance: float = Field(ge=0.0, le=100.0)
    impact: float = Field(ge=0.0, le=100.0)
    novelty: float = Field(ge=0.0, le=100.0)
    credibility: float = Field(ge=0.0, le=100.0)
    relevance: float = Field(ge=0.0, le=100.0)


class DigestTrendSummary(StrictLLMSchema):
    """Cross-category macro trend synthesis for the daily briefing."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    trend_summary: str = Field(min_length=1, max_length=1_500)
    key_themes: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("trend_summary", mode="before")
    @classmethod
    def _normalize_trend_summary(cls, value: Any) -> Any:
        return _coerce_text(value, allow_none=False)

    @field_validator("key_themes", mode="before")
    @classmethod
    def _normalize_key_themes(cls, value: Any) -> Any:
        return _coerce_str_list(value, max_items=6)


class EventMergeDecision(StrictLLMSchema):
    """Binary LLM verification for gray-zone event clustering candidates."""

    model_config = ConfigDict(extra="ignore")
    same_event: bool


class EventBriefing(StrictLLMSchema):
    """Structured event-level deep briefing combining multiple sources and history."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    title_zh: str = Field(min_length=1, max_length=500)
    core_facts: str = Field(min_length=1, max_length=2_000)
    why_it_matters: str = Field(min_length=1, max_length=1_000)
    source_perspectives: str | None = Field(default=None, max_length=1_000)
    historical_context: str | None = Field(default=None, max_length=800)
    corrected_category: str | None = Field(default=None, max_length=64)
    tags: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("title_zh", "core_facts", "why_it_matters", mode="before")
    @classmethod
    def _normalize_required_text(cls, value: Any) -> Any:
        return _coerce_text(value, allow_none=False)

    @field_validator("source_perspectives", "historical_context", "corrected_category", mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: Any) -> Any:
        return _coerce_text(value, allow_none=True)

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, value: Any) -> Any:
        return _coerce_str_list(value, max_items=8)
