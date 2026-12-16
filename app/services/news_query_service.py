"""Database-backed business operations exposed to Agent tools."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.types import cosine_similarity
from app.llm.embedding import EmbeddingClient
from app.models.digest import DailyDigest
from app.models.event import NewsEvent
from app.models.news import NewsItem


class SQLAlchemyNewsToolService:
    """Repository-style service; Agent tools depend on its protocol only."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        summarizer: Any = None,
        ranker: Any = None,
        embedding_client: EmbeddingClient | None = None,
    ) -> None:
        self.session = session
        self.summarizer = summarizer
        self.ranker = ranker
        self.embedding_client = embedding_client

    def _is_postgresql(self) -> bool:
        bind = self.session.get_bind()
        return bind is not None and bind.dialect.name == "postgresql"

    @staticmethod
    def _item_payload(item: NewsItem) -> dict[str, Any]:
        importance_score = max((event.importance_score or 0.0 for event in item.events), default=0.0)
        return {
            "id": str(item.id),
            "title": item.title,
            "url": item.url,
            "source_id": str(item.source_id),
            "source_name": item.source.name if item.source is not None else None,
            "author": item.author,
            "published_at": item.published_at.isoformat() if item.published_at else None,
            "summary": item.summary,
            "content": item.content,
            "language": item.language,
            "category": item.category,
            "tags": item.tags,
            "image_url": item.image_url,
            "importance_score": importance_score,
        }

    @staticmethod
    def _event_payload(event: NewsEvent) -> dict[str, Any]:
        return {
            "id": str(event.id),
            "canonical_title": event.canonical_title,
            "summary": event.summary,
            "briefing": event.briefing or {},
            "category": event.category,
            "importance_score": event.importance_score,
            "priority": event.priority,
            "first_seen_at": event.first_seen_at.isoformat() if event.first_seen_at else None,
            "last_seen_at": event.last_seen_at.isoformat() if event.last_seen_at else None,
            "news_items": [SQLAlchemyNewsToolService._item_payload(item) for item in event.news_items],
        }

    async def _items(self, statement: Any) -> list[dict[str, Any]]:
        statement = statement.options(selectinload(NewsItem.events), selectinload(NewsItem.source))
        items = list((await self.session.scalars(statement)).all())
        return [self._item_payload(item) for item in items]

    async def search_news(self, query: str, category: str | None, limit: int) -> list[dict[str, Any]]:
        pattern = f"%{query}%"
        statement = select(NewsItem).where(or_(NewsItem.title.ilike(pattern), NewsItem.content.ilike(pattern)))
        if category:
            statement = statement.where(NewsItem.category.ilike(category))
        statement = statement.order_by(NewsItem.published_at.desc(), NewsItem.created_at.desc()).limit(limit)
        return await self._items(statement)

    async def get_latest_news(self, category: str | None, limit: int) -> list[dict[str, Any]]:
        statement = select(NewsItem)
        if category:
            statement = statement.where(NewsItem.category.ilike(category))
        statement = statement.order_by(NewsItem.published_at.desc(), NewsItem.created_at.desc()).limit(limit)
        return await self._items(statement)

    async def get_news_by_category(self, category: str, limit: int) -> list[dict[str, Any]]:
        return await self.get_latest_news(category, limit)

    async def get_news_detail(self, news_id: UUID | None, url: str | None) -> dict[str, Any] | None:
        statement = select(NewsItem)
        if news_id is not None:
            statement = statement.where(NewsItem.id == news_id)
        elif url is not None:
            statement = statement.where(NewsItem.url == url)
        else:
            return None
        item = await self.session.scalar(
            statement.options(selectinload(NewsItem.events), selectinload(NewsItem.source))
        )
        return self._item_payload(item) if item is not None else None

    async def search_events(self, query: str, category: str | None, limit: int) -> list[dict[str, Any]]:
        pattern = f"%{query}%"
        statement = (
            select(NewsEvent)
            .options(
                selectinload(NewsEvent.news_items).selectinload(NewsItem.events),
                selectinload(NewsEvent.news_items).selectinload(NewsItem.source),
            )
            .where(or_(NewsEvent.canonical_title.ilike(pattern), NewsEvent.summary.ilike(pattern)))
        )
        if category:
            statement = statement.where(NewsEvent.category.ilike(category))
        statement = statement.order_by(NewsEvent.importance_score.desc(), NewsEvent.last_seen_at.desc()).limit(limit)
        events = list((await self.session.scalars(statement)).all())
        return [self._event_payload(event) for event in events]

    @staticmethod
    def _digest_payload(digest: DailyDigest) -> dict[str, Any]:
        return {
            "id": str(digest.id),
            "digest_date": digest.digest_date.isoformat(),
            "timezone": digest.timezone,
            "status": digest.status,
            "content": digest.content,
            "sections": digest.sections,
            "window_start": digest.window_start.isoformat() if digest.window_start else None,
            "window_end": digest.window_end.isoformat() if digest.window_end else None,
            "generated_at": digest.generated_at.isoformat() if digest.generated_at else None,
            "sent_at": digest.sent_at.isoformat() if digest.sent_at else None,
            "error_message": digest.error_message,
        }

    async def get_daily_digest(self, digest_date: date | None) -> dict[str, Any] | None:
        statement = select(DailyDigest).order_by(DailyDigest.digest_date.desc())
        if digest_date is not None:
            statement = statement.where(DailyDigest.digest_date == digest_date)
        digest = await self.session.scalar(statement)
        if digest is None:
            return None
        return self._digest_payload(digest)

    async def list_daily_digests(self, *, limit: int = 14) -> list[dict[str, Any]]:
        statement = select(DailyDigest).order_by(DailyDigest.digest_date.desc()).limit(limit)
        digests = list((await self.session.scalars(statement)).all())
        return [
            {
                "id": str(digest.id),
                "digest_date": digest.digest_date.isoformat(),
                "timezone": digest.timezone,
                "status": digest.status,
                "window_start": digest.window_start.isoformat() if digest.window_start else None,
                "window_end": digest.window_end.isoformat() if digest.window_end else None,
                "generated_at": digest.generated_at.isoformat() if digest.generated_at else None,
                "sent_at": digest.sent_at.isoformat() if digest.sent_at else None,
            }
            for digest in digests
        ]

    async def _get_item_model(self, news_id: UUID) -> NewsItem | None:
        return cast(NewsItem | None, await self.session.scalar(select(NewsItem).where(NewsItem.id == news_id)))

    async def analyze_news(self, news_id: UUID, question: str | None) -> dict[str, Any]:
        item = await self._get_item_model(news_id)
        if item is None:
            return {"error": "news article not found", "news_id": str(news_id)}
        result: dict[str, Any] = {"news_id": str(news_id), "question": question, "title": item.title}
        if self.ranker is not None:
            ranking = await self.ranker.rank(item)
            result["ranking"] = ranking.model_dump(mode="json")
        else:
            result["analysis"] = "No ranking provider is configured for this tool."
        return result

    async def summarize_news(self, news_id: UUID) -> dict[str, Any]:
        item = await self._get_item_model(news_id)
        if item is None:
            return {"error": "news article not found", "news_id": str(news_id)}
        if self.summarizer is None:
            return {"news_id": str(news_id), "summary": item.summary or item.title, "source_url": item.url}
        summary = await self.summarizer.summarize(item)
        return cast(dict[str, Any], summary.model_dump(mode="json"))

    async def semantic_search_news(
        self,
        query: str,
        *,
        days: int = 30,
        category: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Vector semantic search over recent articles, with lexical fallback."""

        if self.embedding_client is None:
            return await self.search_news(query, category, limit)
        try:
            query_vector = await self.embedding_client.embed_text(query)
        except Exception:
            return await self.search_news(query, category, limit)

        cutoff = datetime.now(UTC) - timedelta(days=days)
        effective_ts = func.coalesce(NewsItem.published_at, NewsItem.created_at)
        base_stmt = (
            select(NewsItem)
            .options(selectinload(NewsItem.events), selectinload(NewsItem.source))
            .where(NewsItem.embedding.is_not(None), effective_ts >= cutoff)
        )
        if category:
            base_stmt = base_stmt.where(NewsItem.category.ilike(category))

        scored_items: list[tuple[NewsItem, float]] = []
        if self._is_postgresql():
            distance_expr = cast(Any, NewsItem.embedding).cosine_distance(query_vector)
            rows = list((await self.session.scalars(base_stmt.order_by(distance_expr.asc()).limit(limit))).all())
            for item in rows:
                sim = cosine_similarity(query_vector, item.embedding)
                if sim is not None:
                    scored_items.append((item, sim))
        else:
            rows = list((await self.session.scalars(base_stmt)).all())
            for item in rows:
                sim = cosine_similarity(query_vector, item.embedding)
                if sim is not None:
                    scored_items.append((item, sim))
            scored_items.sort(key=lambda pair: pair[1], reverse=True)
            scored_items = scored_items[:limit]

        if not scored_items:
            return await self.search_news(query, category, limit)
        return [{**self._item_payload(item), "similarity": round(sim, 4)} for item, sim in scored_items]

    async def get_event_timeline(
        self,
        *,
        query: str | None = None,
        event_id: UUID | None = None,
        days: int = 30,
        limit: int = 8,
        min_similarity: float = 0.72,
    ) -> list[dict[str, Any]]:
        """Retrieve a chronological timeline of related historical events."""

        query_vector: list[float] | None = None
        fallback_query = (query or "").strip()
        anchor_event: NewsEvent | None = None
        if event_id is not None:
            anchor_event = cast(
                NewsEvent | None,
                await self.session.scalar(select(NewsEvent).where(NewsEvent.id == event_id)),
            )
            if anchor_event is None:
                return []
            if anchor_event.embedding:
                query_vector = list(anchor_event.embedding)
            fallback_query = fallback_query or anchor_event.canonical_title

        if query_vector is None and fallback_query and self.embedding_client is not None:
            try:
                query_vector = await self.embedding_client.embed_text(fallback_query)
            except Exception:
                query_vector = None

        cutoff = datetime.now(UTC) - timedelta(days=days)
        if query_vector is None:
            if not fallback_query:
                return []
            events = await self.search_events(fallback_query, None, limit)
            events.sort(key=lambda row: str(row.get("first_seen_at") or row.get("last_seen_at") or ""))
            return events

        base_stmt = (
            select(NewsEvent)
            .options(
                selectinload(NewsEvent.news_items).selectinload(NewsItem.events),
                selectinload(NewsEvent.news_items).selectinload(NewsItem.source),
            )
            .where(
                NewsEvent.embedding.is_not(None),
                or_(NewsEvent.last_seen_at.is_(None), NewsEvent.last_seen_at >= cutoff),
            )
        )
        scored_events: list[tuple[NewsEvent, float]] = []
        if self._is_postgresql():
            distance_expr = cast(Any, NewsEvent.embedding).cosine_distance(query_vector)
            candidates = list(
                (await self.session.scalars(base_stmt.order_by(distance_expr.asc()).limit(limit * 2))).all()
            )
        else:
            candidates = list((await self.session.scalars(base_stmt)).all())

        for event in candidates:
            sim = cosine_similarity(query_vector, event.embedding)
            if sim is not None and sim >= min_similarity:
                scored_events.append((event, sim))

        scored_events.sort(key=lambda pair: pair[1], reverse=True)
        selected = scored_events[:limit]
        selected.sort(
            key=lambda pair: pair[0].first_seen_at or pair[0].last_seen_at or datetime.min.replace(tzinfo=UTC)
        )
        return [{**self._event_payload(event), "similarity": round(sim, 4)} for event, sim in selected]

    async def find_related_historical_events(
        self,
        event: NewsEvent,
        *,
        lookback_days: int = 30,
        exclude_recent_hours: int = 24,
        limit: int = 2,
        min_similarity: float = 0.80,
    ) -> list[tuple[NewsEvent, float]]:
        """Find earlier historical events related to a current event for briefing context."""

        if not event.embedding:
            return []
        reference_ts = event.last_seen_at or event.first_seen_at or datetime.now(UTC)
        window_start = reference_ts - timedelta(days=lookback_days)
        window_end = reference_ts - timedelta(hours=exclude_recent_hours)

        base_stmt = select(NewsEvent).where(
            NewsEvent.id != event.id,
            NewsEvent.embedding.is_not(None),
            NewsEvent.last_seen_at.is_not(None),
            NewsEvent.last_seen_at >= window_start,
            NewsEvent.last_seen_at < window_end,
        )
        if self._is_postgresql():
            distance_expr = cast(Any, NewsEvent.embedding).cosine_distance(event.embedding)
            candidates = list(
                (await self.session.scalars(base_stmt.order_by(distance_expr.asc()).limit(limit * 3))).all()
            )
        else:
            candidates = list((await self.session.scalars(base_stmt)).all())

        matches: list[tuple[NewsEvent, float]] = []
        for candidate in candidates:
            sim = cosine_similarity(event.embedding, candidate.embedding)
            if sim is not None and sim >= min_similarity:
                matches.append((candidate, sim))
        matches.sort(key=lambda pair: pair[1], reverse=True)
        return matches[:limit]


__all__ = ["SQLAlchemyNewsToolService"]
