"""Application-level dependency composition and lifecycle ownership."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from redis.asyncio import Redis, from_url
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import NewsAgent, SQLAlchemyConversationMemory, build_news_tool_registry
from app.channels import MessageChannel, WeChatAdapter, WeComGroupBotAdapter
from app.collectors.full_text import FullTextExtractor
from app.config import Settings
from app.db.session import get_session_factory
from app.llm import DeepSeekClient, EmbeddingClient, LLMClient, LLMError, OpenAIEmbeddingClient
from app.models import DailyDigest, User
from app.services import (
    DailyDigestService,
    DigestTrendAnalyzer,
    EventSynthesizer,
    NewsCollectionService,
    NewsEventRankingService,
    NewsRanker,
    NewsSummarizer,
    SQLAlchemyNewsToolService,
)

logger = logging.getLogger(__name__)
_DEFAULT_USER_NAME = "Personal News Agent"


class ApplicationContainer:
    """Own shared transports and construct request-scoped application services."""

    def __init__(
        self,
        settings: Settings,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        redis_client: Redis[Any] | None = None,
        llm_client: LLMClient | None = None,
        synthesis_llm_client: LLMClient | None = None,
        embedding_client: EmbeddingClient | None = None,
        wechat: MessageChannel | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory or get_session_factory()
        self.redis = redis_client or from_url(settings.redis_url, decode_responses=True)
        self.llm = llm_client
        self.synthesis_llm = synthesis_llm_client or llm_client
        self.embedding = embedding_client
        self.wechat = wechat or self._build_channel(settings)

    @staticmethod
    def _build_channel(settings: Settings) -> MessageChannel:
        if settings.message_channel == "wecom_group_bot":
            return WeComGroupBotAdapter(
                webhook=settings.wecom_group_bot_webhook.get_secret_value()
                if settings.wecom_group_bot_webhook
                else None,
                message_type=settings.wecom_message_type,
                timeout=settings.wecom_timeout,
                max_retries=settings.wecom_max_retries,
                backoff_factor=settings.wecom_backoff_factor,
                max_chars=settings.wecom_message_max_chars,
            )
        return WeChatAdapter(
            endpoint=settings.wechat_gateway_endpoint,
            token=settings.wechat_gateway_token.get_secret_value() if settings.wechat_gateway_token else None,
            timeout=settings.llm_timeout,
            max_retries=settings.llm_max_retries,
            backoff_factor=settings.llm_backoff_factor,
            max_chars=settings.wechat_message_max_chars,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> ApplicationContainer:
        llm: LLMClient | None = None
        synthesis_llm: LLMClient | None = None
        embedding: EmbeddingClient | None = None
        if settings.deepseek_api_key is not None and settings.deepseek_api_key.get_secret_value().strip():
            llm = DeepSeekClient(settings=settings)
        explicit_synth_key = (
            settings.deepseek_synthesis_api_key.get_secret_value().strip()
            if settings.deepseek_synthesis_api_key is not None
            else ""
        )
        fallback_main_key = (
            settings.deepseek_api_key.get_secret_value().strip()
            if settings.deepseek_api_key is not None
            else ""
        )
        synthesis_key = explicit_synth_key or fallback_main_key or None
        if synthesis_key and (
            settings.deepseek_synthesis_model
            or settings.deepseek_synthesis_base_url
            or bool(explicit_synth_key)
        ):
            synthesis_llm = DeepSeekClient(
                settings=settings,
                model=settings.deepseek_synthesis_model or settings.deepseek_model,
                base_url=settings.deepseek_synthesis_base_url or settings.deepseek_base_url,
                api_key=synthesis_key,
                timeout=settings.synthesis_llm_timeout,
            )
        if settings.embedding_api_key is not None and settings.embedding_api_key.get_secret_value().strip():
            embedding = OpenAIEmbeddingClient(settings=settings)
        return cls(settings, llm_client=llm, synthesis_llm_client=synthesis_llm, embedding_client=embedding)

    @property
    def agent_available(self) -> bool:
        return self.llm is not None

    @property
    def embedding_available(self) -> bool:
        return self.embedding is not None

    async def chat(self, message: str, *, session_key: str) -> Any:
        if self.llm is None:
            raise RuntimeError("DeepSeek is not configured")
        async with self.session_factory() as session:
            user = await self._default_user(session)
            summarizer = NewsSummarizer(self.llm)
            ranker = NewsRanker(self.llm)
            tool_service = SQLAlchemyNewsToolService(
                session,
                summarizer=summarizer,
                ranker=ranker,
                embedding_client=self.embedding,
            )
            agent = NewsAgent(
                self.llm,
                build_news_tool_registry(tool_service),
                SQLAlchemyConversationMemory(session, user.id, channel="api"),
            )
            return await agent.handle(message, session_key=session_key)

    async def list_conversations(self, *, limit: int = 30) -> list[dict[str, Any]]:
        async with self.session_factory() as session:
            user = await self._default_user(session)
            memory = SQLAlchemyConversationMemory(session, user.id, channel="api")
            return await memory.list_conversations(limit=limit)

    async def get_conversation(self, session_key: str) -> dict[str, Any] | None:
        async with self.session_factory() as session:
            user = await self._default_user(session)
            memory = SQLAlchemyConversationMemory(session, user.id, channel="api")
            return await memory.get_conversation_detail(session_key)

    async def delete_conversation(self, session_key: str) -> bool:
        async with self.session_factory() as session:
            user = await self._default_user(session)
            memory = SQLAlchemyConversationMemory(session, user.id, channel="api")
            return await memory.delete_conversation(session_key)

    async def generate_daily_digest(self, digest_date: date | None = None, *, force: bool = False) -> Any:
        async with self.session_factory() as session:
            user = await self._default_user(session)
            summary_step: Callable[[Any], Awaitable[dict[str, Any]]] | None = None
            rank_step: Callable[[Any], Awaitable[Any]] | None = None
            trend_step: Callable[[dict[str, list[dict[str, Any]]]], Awaitable[str]] | None = None
            full_text_step: Callable[[Any], Awaitable[int]] | None = None
            synthesize_step: Callable[[Any, Any], Awaitable[dict[str, Any]]] | None = None
            if self.settings.full_text_enabled:
                extractor = FullTextExtractor(
                    timeout=self.settings.full_text_timeout,
                    max_bytes=self.settings.full_text_max_bytes,
                )

                async def extract_full_text(candidate_items: Any) -> int:
                    return await extractor.extract_for_items(candidate_items)

                full_text_step = extract_full_text
            if self.llm is not None:
                summarizer = NewsSummarizer(self.llm)
                ranking_service = NewsEventRankingService(NewsRanker(self.llm))

                async def summarize(item: Any) -> dict[str, Any]:
                    summary = await summarizer.summarize(item)
                    return summary.model_dump(mode="json")

                summary_step = summarize

                async def rank(items: Any) -> Any:
                    return await ranking_service.rank_unscored_events(items)

                rank_step = rank
            if self.synthesis_llm is not None:
                trend_analyzer = DigestTrendAnalyzer(self.synthesis_llm)
                synthesizer = EventSynthesizer(self.synthesis_llm)
                query_service = SQLAlchemyNewsToolService(session, embedding_client=self.embedding)

                async def synthesize_event(event: Any, articles: Any) -> dict[str, Any]:
                    history_hits = await query_service.find_related_historical_events(event, lookback_days=30, limit=2)
                    historical_events = [hist for hist, _ in history_hits]
                    briefing = await synthesizer.synthesize(
                        event,
                        articles,
                        historical_events=historical_events,
                        max_sources=self.settings.full_text_max_sources_per_event,
                    )
                    return briefing.model_dump(mode="json")

                synthesize_step = synthesize_event

                async def analyze_trend(sections: dict[str, list[dict[str, Any]]]) -> str:
                    try:
                        return await trend_analyzer.analyze(sections)
                    except LLMError as exc:
                        logger.warning("AI trend analysis failed; falling back to default summary error=%s", exc)
                        return DailyDigestService._default_trend(sections)

                trend_step = analyze_trend
            service = DailyDigestService(
                session,
                redis=self.redis,
                user_id=user.id,
                timezone=self.settings.timezone,
                schedule_time=self.settings.digest_schedule_time,
                window_hours=self.settings.digest_window_hours,
                max_sources_per_event=self.settings.full_text_max_sources_per_event,
                rank=rank_step,
                extract_full_text=full_text_step,
                synthesize_event=synthesize_step,
                summarize=summary_step,
                trend=trend_step,
            )
            return await service.generate_daily_digest(digest_date, force=force)

    async def collect_news(self) -> dict[str, Any]:
        async with self.session_factory() as session:
            return await NewsCollectionService(
                session,
                embedding_client=self.embedding,
                llm_client=self.llm,
                max_concurrency=self.settings.news_collection_max_concurrency,
                clustering_batch_size=self.settings.news_clustering_batch_size,
            ).collect_enabled_sources()

    async def generate_and_send_daily_digest(self, digest_date: date | None = None) -> Any:
        digest = await self.generate_daily_digest(digest_date)
        await self.send_daily_digest(digest.digest_date)
        return digest

    @property
    def delivery_available(self) -> bool:
        return (
            self.settings.wecom_group_bot_webhook is not None
            if self.settings.message_channel == "wecom_group_bot"
            else self.settings.wechat_recipient is not None and self.settings.wechat_gateway_endpoint is not None
        )

    async def send_daily_digest(self, digest_date: date | None = None) -> bool:
        if not self.delivery_available:
            raise RuntimeError("digest delivery channel is not configured")
        target_date = digest_date or datetime.now(ZoneInfo(self.settings.timezone)).date()
        from app.channels.digest_delivery import DigestDeliveryService

        async with self.session_factory() as session:
            user = await self._default_user(session)
            digest = await session.scalar(
                select(DailyDigest).where(
                    DailyDigest.user_id == user.id,
                    DailyDigest.digest_date == target_date,
                )
            )
            if digest is None:
                return False
            return await DigestDeliveryService(session, self.wechat, redis=self.redis).send_daily_digest(
                digest,
                self.settings.wechat_recipient or "default",
            )

    async def _default_user(self, session: AsyncSession) -> User:
        user = await session.scalar(select(User).where(User.display_name == _DEFAULT_USER_NAME))
        if user is not None:
            if user.timezone != self.settings.timezone:
                user.timezone = self.settings.timezone
                await session.flush()
            return user
        user = User(display_name=_DEFAULT_USER_NAME, timezone=self.settings.timezone)
        session.add(user)
        await session.flush()
        return user

    async def aclose(self) -> None:
        if self.embedding is not None:
            await self.embedding.aclose()
        if self.synthesis_llm is not None and self.synthesis_llm is not self.llm:
            close_synth = getattr(self.synthesis_llm, "aclose", None)
            if close_synth is not None:
                await close_synth()
        close = getattr(self.llm, "aclose", None)
        if close is not None:
            await close()
        close = getattr(self.redis, "aclose", None) or getattr(self.redis, "close", None)
        if close is not None:
            result = close()
            if hasattr(result, "__await__"):
                await result
        logger.info("Application runtime dependencies closed")


__all__ = ["ApplicationContainer"]
