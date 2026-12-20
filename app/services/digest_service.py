"""Daily news digest orchestration and persistence.

The service coordinates the daily pipeline without coupling it to a concrete
collector, LLM provider, or delivery channel.  All external steps are
injectable, which keeps the unit tests deterministic and lets the scheduler
reuse the same application service in production.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.llm.client import LLMInvalidResponseError
from app.models.digest import DailyDigest
from app.models.event import NewsEvent
from app.models.news import NewsItem
from app.models.task import Task
from app.services.news_llm_service import EventSynthesizer
from app.services.preference_service import PreferenceProfile, PreferenceService

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES: tuple[str, ...] = ("AI", "科技", "编程", "财经", "商业", "国际", "科学")


def parse_schedule_time(value: str) -> tuple[int, int]:
    """Parse an HH:MM string into validated (hour, minute)."""

    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"invalid schedule time: {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"invalid schedule time: {value!r}")
    return hour, minute


class DigestLock(Protocol):
    async def __aenter__(self) -> DigestLock: ...

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...


class RedisDigestLock:
    """Non-blocking Redis lock; a second worker simply skips the run."""

    def __init__(self, redis: Any, key: str, *, timeout: int = 1_800) -> None:
        self._lock = redis.lock(key, timeout=timeout, blocking=False)

    async def __aenter__(self) -> RedisDigestLock:
        acquired = await self._lock.acquire(blocking=False)
        if not acquired:
            raise DigestAlreadyRunning("daily digest is already running")
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        try:
            await self._lock.release()
        except Exception:  # pragma: no cover - defensive cleanup
            logger.exception("Failed to release daily digest Redis lock")


class DigestAlreadyRunning(RuntimeError):
    """Another worker currently owns the digest lock."""


class DigestGenerationError(RuntimeError):
    """The digest pipeline failed and was recorded as a failed task."""


NewsStep = Callable[[Sequence[NewsItem]], Awaitable[Sequence[NewsItem]]]
SummaryStep = Callable[[NewsItem], Awaitable[dict[str, Any]]]
TrendStep = Callable[[dict[str, list[dict[str, Any]]]], Awaitable[str]]
FullTextStep = Callable[[Sequence[NewsItem]], Awaitable[int]]
EventSynthesisStep = Callable[[NewsEvent, Sequence[NewsItem]], Awaitable[dict[str, Any]]]


class DailyDigestService:
    """Generate one idempotent, source-grounded digest per local calendar day."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        redis: Any | None = None,
        user_id: UUID | None = None,
        timezone: str | None = None,
        schedule_time: str | None = None,
        window_hours: int | None = None,
        summary_concurrency: int = 5,
        max_sources_per_event: int | None = None,
        categories: Sequence[str] = DEFAULT_CATEGORIES,
        preferences: PreferenceProfile | None = None,
        deduplicate: NewsStep | None = None,
        cluster: NewsStep | None = None,
        rank: NewsStep | None = None,
        extract_full_text: FullTextStep | None = None,
        synthesize_event: EventSynthesisStep | None = None,
        summarize: SummaryStep | None = None,
        trend: TrendStep | None = None,
        lock_factory: Callable[[str], DigestLock] | None = None,
        max_chars: int = 16_000,
    ) -> None:
        settings = get_settings()
        self.session = session
        self.redis = redis
        self.user_id = user_id
        self.timezone = timezone or settings.timezone
        self.schedule_time = schedule_time or settings.digest_schedule_time
        self.window_hours = window_hours if window_hours is not None else settings.digest_window_hours
        if self.window_hours <= 0:
            raise ValueError("window_hours must be greater than zero")
        if summary_concurrency <= 0:
            raise ValueError("summary_concurrency must be greater than zero")
        parse_schedule_time(self.schedule_time)
        self.summary_concurrency = summary_concurrency
        self.max_sources_per_event = (
            max_sources_per_event if max_sources_per_event is not None else settings.full_text_max_sources_per_event
        )
        self.categories = tuple(categories)
        self.preferences = preferences
        self.deduplicate = deduplicate
        self.cluster = cluster
        self.rank = rank
        self.extract_full_text = extract_full_text
        self.synthesize_event = synthesize_event
        self.summarize = summarize
        self.trend = trend
        self.lock_factory = lock_factory
        self.max_chars = max_chars

    def _lock(self, digest_date: date) -> DigestLock:
        key = f"news-agent:digest:{self.user_id or 'global'}:{digest_date.isoformat()}"
        if self.lock_factory is not None:
            return self.lock_factory(key)
        if self.redis is not None:
            return RedisDigestLock(self.redis, key)
        return _NoopDigestLock()

    def local_today(self) -> date:
        return datetime.now(ZoneInfo(self.timezone)).date()

    def _digest_window(self, target_date: date, *, window_end: datetime | None = None) -> tuple[datetime, datetime]:
        tz = ZoneInfo(self.timezone)
        if window_end is not None:
            end_local = window_end.astimezone(tz) if window_end.tzinfo is not None else window_end.replace(tzinfo=tz)
        else:
            hour, minute = parse_schedule_time(self.schedule_time)
            end_local = datetime.combine(target_date, time(hour=hour, minute=minute), tzinfo=tz)
        start_local = end_local - timedelta(hours=self.window_hours)
        return start_local.astimezone(UTC), end_local.astimezone(UTC)

    async def generate_daily_digest(
        self,
        digest_date: date | None = None,
        *,
        force: bool = False,
        window_end: datetime | None = None,
    ) -> DailyDigest:
        """Run Collect -> Deduplicate -> Cluster -> Rank -> Summarize -> Compose.

        A unique database constraint is the final idempotency guard in addition
        to the Redis lock.  Existing completed or sent digests are returned
        unchanged unless ``force=True``.
        """

        target_date = digest_date or self.local_today()
        window_start_utc, window_end_utc = self._digest_window(target_date, window_end=window_end)
        async with self._lock(target_date):
            existing = await self._existing_digest(target_date)
            if not force and existing is not None and existing.status in {"completed", "sent"}:
                return existing
            task = Task(
                task_type="generate_daily_digest",
                status="running",
                attempts=1,
                scheduled_for=window_end_utc,
                started_at=datetime.now(UTC),
                payload={
                    "digest_date": target_date.isoformat(),
                    "timezone": self.timezone,
                    "force": force,
                    "window_start": window_start_utc.isoformat(),
                    "window_end": window_end_utc.isoformat(),
                },
            )
            self.session.add(task)
            digest = existing or DailyDigest(
                user_id=self.user_id or UUID(int=0),
                digest_date=target_date,
                timezone=self.timezone,
                status="running",
                sections={},
                window_start=window_start_utc,
                window_end=window_end_utc,
            )
            if existing is None:
                self.session.add(digest)
            else:
                digest.status = "running"
                digest.error_message = None
                digest.sent_at = None
                digest.timezone = self.timezone
                digest.window_start = window_start_utc
                digest.window_end = window_end_utc
            await self.session.flush()
            try:
                prefs = await self._load_preferences()
                items = await self._load_items(window_start_utc, window_end_utc)
                sections = await self._build_sections(items, prefs=prefs, force=force)
                top_highlights = self._select_top_highlights(sections)
                trend = await self.trend(sections) if self.trend is not None else self._default_trend(sections)
                content = self._compose(
                    target_date,
                    sections,
                    top_highlights,
                    trend,
                    window_start=window_start_utc,
                    window_end=window_end_utc,
                )
                digest.sections = {
                    "categories": sections,
                    "top_highlights": top_highlights,
                    "trend_analysis": trend,
                    "window": {
                        "start": window_start_utc.isoformat(),
                        "end": window_end_utc.isoformat(),
                        "label": self._format_window_label(window_start_utc, window_end_utc),
                    },
                }
                digest.content = content[: self.max_chars]
                digest.status = "completed"
                digest.generated_at = datetime.now(UTC)
                task.status = "completed"
                task.finished_at = datetime.now(UTC)
                task.result = {
                    "digest_id": str(digest.id),
                    "categories": len(sections),
                    "items_considered": len(items),
                    "top_highlights": len(top_highlights),
                }
                await self.session.commit()
                logger.info("Daily digest generated date=%s categories=%d", target_date, len(sections))
                return digest
            except Exception as exc:
                digest.status = "failed"
                digest.error_message = str(exc)[:2_000]
                task.status = "failed"
                task.finished_at = datetime.now(UTC)
                task.error_message = str(exc)[:2_000]
                await self.session.commit()
                logger.exception("Daily digest generation failed date=%s", target_date)
                raise DigestGenerationError(f"daily digest generation failed for {target_date}") from exc

    async def _existing_digest(self, target_date: date) -> DailyDigest | None:
        stmt = select(DailyDigest).where(DailyDigest.digest_date == target_date)
        if self.user_id is not None:
            stmt = stmt.where(DailyDigest.user_id == self.user_id)
        return cast(DailyDigest | None, await self.session.scalar(stmt))

    async def _load_preferences(self) -> PreferenceProfile:
        if self.preferences is not None:
            return self.preferences
        if self.user_id is None:
            return PreferenceProfile()
        model = await PreferenceService(self.session).get(self.user_id)
        return PreferenceProfile.from_model(model)

    async def _load_items(self, window_start_utc: datetime, window_end_utc: datetime) -> list[NewsItem]:
        effective_ts = func.coalesce(NewsItem.published_at, NewsItem.created_at)
        stmt = (
            select(NewsItem)
            .options(
                selectinload(NewsItem.events)
                .selectinload(NewsEvent.news_items)
                .selectinload(NewsItem.source),
                selectinload(NewsItem.source),
            )
            .where(effective_ts >= window_start_utc, effective_ts < window_end_utc)
        )
        return list((await self.session.scalars(stmt.order_by(effective_ts.desc()))).all())

    async def _build_sections(
        self,
        items: Sequence[NewsItem],
        *,
        prefs: PreferenceProfile | None = None,
        force: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
        active_prefs = prefs if prefs is not None else (self.preferences or PreferenceProfile())
        current: Sequence[NewsItem] = items
        for step in (self.deduplicate, self.cluster, self.rank):
            if step is not None:
                current = await step(current)

        def effective_score(item: NewsItem) -> float:
            base = self._event_importance_score(item)
            event = self._primary_event(item)
            return active_prefs.adjust_score(
                base,
                item.title,
                item.summary,
                event.canonical_title if event is not None else None,
            )

        def is_item_muted(item: NewsItem) -> bool:
            event = self._primary_event(item)
            return active_prefs.is_muted(
                item.title,
                item.summary,
                event.canonical_title if event is not None else None,
            )

        selected_by_category: dict[str, list[tuple[NewsItem, NewsEvent | None, list[NewsItem], float]]] = {}
        articles_to_fetch: dict[UUID, NewsItem] = {}
        global_seen_events: set[UUID] = set()

        for category in self.categories:
            quota = active_prefs.quota_for(category, default=3)
            if quota <= 0:
                selected_by_category[category] = []
                continue
            candidates = [
                item
                for item in current
                if item.category.casefold() == category.casefold() and not is_item_muted(item)
            ]
            candidates.sort(key=effective_score, reverse=True)
            chosen: list[tuple[NewsItem, NewsEvent | None, list[NewsItem], float]] = []
            for item in candidates:
                event = self._primary_event(item)
                event_id = event.id if event is not None else None
                if event_id is not None and event_id in global_seen_events:
                    continue
                if event_id is not None:
                    global_seen_events.add(event_id)
                related = list(event.news_items) if event is not None and event.news_items else [item]
                if item not in related:
                    related.append(item)
                diverse = EventSynthesizer.select_diverse_articles(related, max_sources=self.max_sources_per_event)
                for art in diverse:
                    articles_to_fetch[art.id] = art
                chosen.append((item, event, diverse, effective_score(item)))
                if len(chosen) == quota:
                    break
            selected_by_category[category] = chosen

        # Two-stage on-demand full-text extraction only for selected digest candidates.
        if self.extract_full_text is not None and articles_to_fetch:
            await self.extract_full_text(list(articles_to_fetch.values()))

        semaphore = asyncio.Semaphore(self.summary_concurrency)

        async def build_row(
            category: str,
            item: NewsItem,
            event: NewsEvent | None,
            related_articles: list[NewsItem],
            score: float,
        ) -> dict[str, Any]:
            summary = (item.summary or item.title).strip()
            title = item.title
            why_it_matters: str | None = None
            source_perspectives: str | None = None
            historical_context: str | None = None
            used_event_synthesis = False

            if self.synthesize_event is not None and event is not None:
                cached = event.briefing if (not force and isinstance(event.briefing, dict) and event.briefing) else None
                briefing_data: dict[str, Any] | None = None
                if cached is not None and cached.get("title_zh") and cached.get("core_facts"):
                    briefing_data = dict(cached)
                else:
                    try:
                        async with semaphore:
                            briefing_data = await self.synthesize_event(event, related_articles)
                    except LLMInvalidResponseError as exc:
                        logger.warning(
                            "Event synthesis schema validation failed; falling back event_id=%s error=%s",
                            event.id,
                            exc,
                        )
                if briefing_data is not None:
                    title = str(briefing_data.get("title_zh") or title)
                    summary = str(briefing_data.get("core_facts") or summary)
                    why_val = briefing_data.get("why_it_matters")
                    why_it_matters = str(why_val).strip() if why_val else None
                    persp_val = briefing_data.get("source_perspectives")
                    source_perspectives = str(persp_val).strip() if persp_val else None
                    hist_val = briefing_data.get("historical_context")
                    historical_context = str(hist_val).strip() if hist_val else None
                    event.briefing = dict(briefing_data)
                    event.summary = summary
                    item.summary = summary
                    if isinstance(briefing_data.get("tags"), list) and briefing_data["tags"]:
                        item.tags = [str(tag) for tag in briefing_data["tags"][:8]]
                    used_event_synthesis = True

            if not used_event_synthesis and self.summarize is not None:
                try:
                    async with semaphore:
                        result = await self.summarize(item)
                    summary = str(result.get("summary_zh") or result.get("summary") or summary)
                    title = str(result.get("title_zh") or item.title)
                    item.summary = summary
                    for linked_event in getattr(item, "events", []):
                        if linked_event is not None and not linked_event.summary:
                            linked_event.summary = summary
                except LLMInvalidResponseError as exc:
                    title = item.title
                    logger.warning(
                        "News summary schema validation failed; using source summary news_id=%s error=%s",
                        item.id,
                        exc,
                    )

            sources_list: list[dict[str, str]] = []
            seen_source_urls: set[str] = set()
            for art in related_articles:
                if art.url in seen_source_urls:
                    continue
                seen_source_urls.add(art.url)
                sources_list.append(
                    {
                        "name": art.source.name if art.source is not None else "未知来源",
                        "url": art.url,
                    }
                )

            return {
                "news_id": str(item.id),
                "event_id": str(event.id) if event is not None else None,
                "category": category,
                "title": title,
                "summary": summary,
                "why_it_matters": why_it_matters,
                "source_perspectives": source_perspectives,
                "historical_context": historical_context,
                "sources": sources_list,
                "source_count": len(sources_list),
                "url": item.url,
                "importance_score": score,
                "published_at": self._format_published_at(item.published_at or item.created_at),
                "source_id": str(item.source_id),
                "source_name": item.source.name if item.source is not None else "未知来源",
            }

        sections: dict[str, list[dict[str, Any]]] = {}
        for category in self.categories:
            chosen = selected_by_category[category]
            if not chosen:
                sections[category] = []
                continue
            sections[category] = list(
                await asyncio.gather(
                    *(build_row(category, item, event, related, score) for item, event, related, score in chosen)
                )
            )
        return sections

    @staticmethod
    def _primary_event(item: NewsItem) -> NewsEvent | None:
        events: list[NewsEvent] = [event for event in getattr(item, "events", []) if isinstance(event, NewsEvent)]
        if not events:
            return None
        return max(events, key=lambda event: event.importance_score or 0.0)

    @staticmethod
    def _select_top_highlights(sections: dict[str, list[dict[str, Any]]], *, limit: int = 3) -> list[dict[str, Any]]:
        ranked: list[tuple[float, int, dict[str, Any]]] = []
        seen_urls: set[str] = set()
        order = 0
        for rows in sections.values():
            for row in rows:
                url = str(row.get("url") or "")
                if url and url in seen_urls:
                    continue
                if url:
                    seen_urls.add(url)
                score = float(row.get("importance_score") or 0.0)
                ranked.append((score, order, row))
                order += 1
        ranked.sort(key=lambda entry: (-entry[0], entry[1]))
        return [entry[2] for entry in ranked[:limit]]

    @staticmethod
    def _event_importance_score(item: NewsItem) -> float:
        return max((event.importance_score or 0.0 for event in item.events), default=0.0)

    def _format_published_at(self, value: datetime | None) -> str:
        if value is None:
            return "时间未知"
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(ZoneInfo(self.timezone)).strftime("%Y-%m-%d %H:%M")

    def _format_window_label(self, start_utc: datetime, end_utc: datetime) -> str:
        tz = ZoneInfo(self.timezone)
        start_local = start_utc.astimezone(tz).strftime("%m-%d %H:%M")
        end_local = end_utc.astimezone(tz).strftime("%m-%d %H:%M")
        return f"{start_local} 至 {end_local}"

    @staticmethod
    def _default_trend(sections: dict[str, list[dict[str, Any]]]) -> str:
        active = [category for category, rows in sections.items() if rows]
        return "今日覆盖领域：" + ("、".join(active) if active else "暂无新闻数据") + "。"

    @staticmethod
    def _format_row(row: dict[str, Any]) -> str:
        lines = [
            f"### {row['title']}",
            f"摘要：{row['summary']}",
        ]
        if row.get("why_it_matters"):
            lines.append(f"影响研判：{row['why_it_matters']}")
        if row.get("source_perspectives"):
            lines.append(f"多源视角：{row['source_perspectives']}")
        if row.get("historical_context"):
            lines.append(f"脉络延续：{row['historical_context']}")
        lines.append(f"时间：{row['published_at']}")
        lines.append(f"来源：{row['url']}")
        return "\n".join(lines)

    def _compose(
        self,
        target_date: date,
        sections: dict[str, list[dict[str, Any]]],
        top_highlights: list[dict[str, Any]],
        trend: str,
        *,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> str:
        lines = ["# 今日新闻早报", f"日期：{target_date.isoformat()}"]
        if window_start is not None and window_end is not None:
            lines.append(f"覆盖时段：{self._format_window_label(window_start, window_end)}（{self.timezone}）")
        lines.append("")
        lines.extend(
            [
                "## 今日头条",
                *[self._format_row(row) for row in top_highlights],
                "",
            ]
        )
        for category in self.categories:
            lines.append(f"## {category}")
            rows = sections.get(category, [])
            lines.extend([self._format_row(row) for row in rows] or ["- 今日暂无可用新闻。"])
            lines.append("")
        lines.extend(["## 今日趋势", trend, "", "## 今日最值得关注的 3 件事"])
        lines.extend([f"{index}. {row['title']}" for index, row in enumerate(top_highlights, 1)] or ["暂无新闻。"])
        return "\n".join(lines)


class _NoopDigestLock:
    async def __aenter__(self) -> _NoopDigestLock:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None


__all__ = [
    "DEFAULT_CATEGORIES",
    "DailyDigestService",
    "DigestAlreadyRunning",
    "DigestGenerationError",
    "RedisDigestLock",
]
