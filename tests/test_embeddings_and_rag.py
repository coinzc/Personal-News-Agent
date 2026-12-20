"""Tests for Phase 2 (v0.3): OpenAI embeddings, 72h hybrid clustering, and RAG tools."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from app.agent.tools import ToolExecutionError, build_news_tool_registry
from app.config import Settings
from app.db.base import Base
from app.db.types import cosine_similarity, normalize_vector
from app.llm.client import LLMClient, LLMConfigurationError
from app.llm.embedding import EmbeddingClient, OpenAIEmbeddingClient
from app.llm.schemas import LLMResponse
from app.models import EventNews, NewsEvent, NewsItem, NewsSource
from app.runtime import ApplicationContainer
from app.services.news_clustering_service import NewsClusteringService
from app.services.news_query_service import SQLAlchemyNewsToolService
from openai import RateLimitError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


class MappingEmbeddingClient(EmbeddingClient):
    """Deterministic embedding stub keyed by substring match."""

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors
        self.calls: list[list[str]] = []

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        result: list[list[float]] = []
        for text in texts:
            matched = next((vec for key, vec in self.vectors.items() if key in text), [0.0, 0.0, 1.0])
            result.append(normalize_vector(matched))
        return result


class BinaryMergeLLM(LLMClient):
    def __init__(self, same_event: bool) -> None:
        self.same_event = same_event
        self.calls = 0

    async def complete(self, messages, *, json_mode=False, tools=None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(content=json.dumps({"same_event": self.same_event}), model="mock", latency_ms=1.0)


@pytest.mark.asyncio
async def test_openai_embedding_client_batches_normalizes_and_retries() -> None:
    request = httpx.Request("POST", "https://api.openai.example/v1/embeddings")
    rate_error = RateLimitError("rate limited", response=httpx.Response(429, request=request), body={})
    calls: list[dict[str, object]] = []
    outcomes: list[object] = [
        rate_error,
        SimpleNamespace(
            data=[
                SimpleNamespace(index=1, embedding=[0.0, 4.0, 0.0]),
                SimpleNamespace(index=0, embedding=[3.0, 4.0, 0.0]),
            ]
        ),
        SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.0, 0.0, 5.0])]),
    ]

    class FakeEmbeddingsAPI:
        async def create(self, **kwargs: object) -> object:
            calls.append(kwargs)
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

    fake_sdk = SimpleNamespace(embeddings=FakeEmbeddingsAPI())
    client = OpenAIEmbeddingClient(
        settings=Settings(app_env="testing", llm_backoff_factor=0.0, llm_max_retries=2),
        client=fake_sdk,
        model="text-embedding-3-small",
        dimensions=3,
        batch_size=2,
    )
    vectors = await client.embed_texts(["first", "second", "third"])

    assert len(vectors) == 3
    assert len(calls) == 3  # 1 retry + 2 batches
    assert calls[1]["dimensions"] == 3
    assert math.isclose(vectors[0][0], 0.6, rel_tol=1e-6)
    assert math.isclose(vectors[0][1], 0.8, rel_tol=1e-6)
    assert math.isclose(vectors[1][1], 1.0, rel_tol=1e-6)
    assert math.isclose(vectors[2][2], 1.0, rel_tol=1e-6)


def test_openai_embedding_client_requires_api_key_and_container_wires_it() -> None:
    with pytest.raises(LLMConfigurationError):
        OpenAIEmbeddingClient(settings=Settings(app_env="testing", embedding_api_key=None))

    container = ApplicationContainer.from_settings(
        Settings(app_env="testing", embedding_api_key="sk-embed-test", embedding_model="text-embedding-3-small")
    )
    assert container.embedding_available is True
    assert isinstance(container.embedding, OpenAIEmbeddingClient)

    # Blank .env strings (e.g. EMBEDDING_API_KEY=) must degrade cleanly instead of crashing startup.
    blank_settings = Settings(
        app_env="testing",
        embedding_api_key="",
        deepseek_api_key="sk-main",
        deepseek_synthesis_api_key="",
        deepseek_synthesis_model="deepseek-reasoner",
    )
    assert blank_settings.embedding_api_key is None
    assert blank_settings.deepseek_synthesis_api_key is None
    blank_container = ApplicationContainer.from_settings(blank_settings)
    assert blank_container.embedding_available is False
    assert blank_container.synthesis_llm is not None

    # EmbeddingVector exposes pgvector cosine_distance comparator (<=>) on PostgreSQL dialect.
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql

    stmt = select(NewsEvent.id).order_by(NewsEvent.embedding.cosine_distance([1.0] * 1536))
    compiled_sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "<=>" in compiled_sql


@pytest.mark.asyncio
async def test_dashscope_text_embedding_v4_passes_dimensions_and_caps_batch_size() -> None:
    calls: list[dict[str, object]] = []

    class FakeEmbeddingsAPI:
        async def create(self, **kwargs: object) -> object:
            calls.append(kwargs)
            batch = kwargs["input"]
            assert isinstance(batch, list)
            return SimpleNamespace(
                data=[SimpleNamespace(index=idx, embedding=[1.0, 0.0, 0.0]) for idx in range(len(batch))]
            )

    client = OpenAIEmbeddingClient(
        settings=Settings(app_env="testing", embedding_batch_size=64, embedding_dim=1536),
        client=SimpleNamespace(embeddings=FakeEmbeddingsAPI()),
        model="text-embedding-v4",
    )
    assert client.batch_size == 10

    vectors = await client.embed_texts([f"news {i}" for i in range(12)])
    assert len(vectors) == 12
    assert len(calls) == 2
    assert len(calls[0]["input"]) == 10  # type: ignore[arg-type]
    assert len(calls[1]["input"]) == 2  # type: ignore[arg-type]
    assert calls[0]["dimensions"] == 1536
    assert calls[0]["model"] == "text-embedding-v4"


@pytest.mark.asyncio
async def test_hybrid_clustering_merges_cross_lingual_cross_category_and_respects_72h_window(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'hybrid-cluster.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    now = datetime(2026, 12, 16, 8, 0, tzinfo=UTC)
    embedder = MappingEmbeddingClient(
        {
            "NVIDIA": [0.98, 0.19, 0.0],
            "英伟达": [0.99, 0.14, 0.0],
            "历史旧闻": [0.98, 0.19, 0.0],
        }
    )

    async with AsyncSession(engine, expire_on_commit=False) as session:
        ai_src = NewsSource(name="AI Feed", url="https://example.test/ai", source_type="rss", category="AI")
        fin_src = NewsSource(name="Fin Feed", url="https://example.test/fin", source_type="rss", category="财经")
        session.add_all([ai_src, fin_src])
        await session.flush()

        # Old event 10 days ago with identical vector: must be pruned by 72h window.
        old_item = NewsItem(
            source_id=ai_src.id,
            title="历史旧闻芯片财报",
            url="https://example.test/old",
            category="AI",
            language="zh",
            published_at=now - timedelta(days=10),
            embedding=normalize_vector([0.98, 0.19, 0.0]),
        )
        old_event = NewsEvent(
            canonical_title=old_item.title,
            category="AI",
            first_seen_at=now - timedelta(days=10),
            last_seen_at=now - timedelta(days=10),
            embedding=normalize_vector([0.98, 0.19, 0.0]),
            event_news=[EventNews(news_item=old_item, is_primary=True)],
        )
        en_item = NewsItem(
            source_id=ai_src.id,
            title="NVIDIA unveils next-gen Blackwell Ultra chips",
            url="https://example.test/nv-en",
            category="AI",
            language="en",
            published_at=now - timedelta(hours=3),
        )
        zh_fin_item = NewsItem(
            source_id=fin_src.id,
            title="英伟达发布新一代算力芯片带动美股走强",
            url="https://example.test/nv-zh",
            category="财经",
            language="zh",
            published_at=now - timedelta(hours=1),
        )
        session.add_all([old_item, old_event, en_item, zh_fin_item])
        await session.commit()

        service = NewsClusteringService(
            session,
            embedding_client=embedder,
            window_hours=72,
            vector_threshold=0.84,
        )
        touched = await service.cluster_pending()

        # En + Zh across AI & 财经 merged into 1 fresh event; old event untouched.
        assert len(touched) == 1
        assert await session.scalar(select(func.count()).select_from(NewsEvent)) == 2
        assert len(touched[0].event_news) == 2
        assert touched[0].embedding is not None
        assert cosine_similarity(touched[0].embedding, en_item.embedding) is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_hybrid_clustering_uses_llm_for_gray_zone_candidates(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'gray-zone.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    now = datetime(2026, 12, 16, 8, 0, tzinfo=UTC)
    # Cosine similarity between [1, 0, 0] and [0.8, 0.6, 0] is exactly 0.80 (in [0.76, 0.84)).
    vec_a = normalize_vector([1.0, 0.0, 0.0])
    vec_b = normalize_vector([0.8, 0.6, 0.0])

    async with AsyncSession(engine, expire_on_commit=False) as session:
        src = NewsSource(name="Tech", url="https://example.test/tech", source_type="rss", category="科技")
        session.add(src)
        await session.flush()

        first = NewsItem(
            source_id=src.id,
            title="Apple launches redesigned MacBook Air",
            url="https://example.test/apple-1",
            category="科技",
            language="en",
            published_at=now - timedelta(hours=2),
            embedding=vec_a,
        )
        second = NewsItem(
            source_id=src.id,
            title="苹果全新轻薄本今日正式发布",
            url="https://example.test/apple-2",
            category="科技",
            language="zh",
            published_at=now - timedelta(hours=1),
            embedding=vec_b,
        )
        session.add_all([first, second])
        await session.commit()

        llm = BinaryMergeLLM(same_event=True)
        touched = await NewsClusteringService(
            session,
            llm_client=llm,
            vector_threshold=0.84,
            gray_zone_low=0.76,
        ).cluster_pending()

        assert llm.calls == 1
        assert len(touched) == 1
        assert len(touched[0].event_news) == 2
    await engine.dispose()


@pytest.mark.asyncio
async def test_semantic_search_timeline_and_agent_rag_tools(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'rag.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    now = datetime.now(UTC)
    embedder = MappingEmbeddingClient(
        {
            "芯片出口": [0.99, 0.10, 0.0],
            "Semiconductor": [0.98, 0.14, 0.0],
            "coffee": [0.0, 0.0, 1.0],
        }
    )

    async with AsyncSession(engine, expire_on_commit=False) as session:
        src = NewsSource(name="Global", url="https://example.test/global", source_type="rss", category="国际")
        session.add(src)
        await session.flush()

        item_old = NewsItem(
            source_id=src.id,
            title="Semiconductor export rules tightened in first round",
            url="https://example.test/semi-1",
            category="国际",
            language="en",
            published_at=now - timedelta(days=12),
            embedding=normalize_vector([0.97, 0.20, 0.0]),
        )
        item_new = NewsItem(
            source_id=src.id,
            title="Semiconductor export curbs expanded to new accelerators",
            url="https://example.test/semi-2",
            category="国际",
            language="en",
            published_at=now - timedelta(hours=4),
            embedding=normalize_vector([0.99, 0.12, 0.0]),
        )
        item_other = NewsItem(
            source_id=src.id,
            title="Global coffee bean harvest hits record",
            url="https://example.test/coffee",
            category="商业",
            language="en",
            published_at=now - timedelta(hours=2),
            embedding=normalize_vector([0.0, 0.0, 1.0]),
        )
        ev_old = NewsEvent(
            canonical_title=item_old.title,
            category="国际",
            first_seen_at=now - timedelta(days=12),
            last_seen_at=now - timedelta(days=12),
            embedding=item_old.embedding,
            event_news=[EventNews(news_item=item_old, is_primary=True)],
        )
        ev_new = NewsEvent(
            canonical_title=item_new.title,
            category="国际",
            first_seen_at=now - timedelta(hours=4),
            last_seen_at=now - timedelta(hours=4),
            embedding=item_new.embedding,
            event_news=[EventNews(news_item=item_new, is_primary=True)],
        )
        ev_other = NewsEvent(
            canonical_title=item_other.title,
            category="商业",
            first_seen_at=now - timedelta(hours=2),
            last_seen_at=now - timedelta(hours=2),
            embedding=item_other.embedding,
            event_news=[EventNews(news_item=item_other, is_primary=True)],
        )
        session.add_all([item_old, item_new, item_other, ev_old, ev_new, ev_other])
        await session.commit()

        query_service = SQLAlchemyNewsToolService(session, embedding_client=embedder)

        # Cross-lingual semantic search ranks semiconductor articles above coffee.
        results = await query_service.semantic_search_news("芯片出口限制", days=30, limit=2)
        assert len(results) == 2
        assert results[0]["url"] == "https://example.test/semi-2"
        assert results[0]["similarity"] > 0.95

        # Event timeline returns chronological order (12 days ago -> 4 hours ago), excluding coffee.
        timeline = await query_service.get_event_timeline(query="芯片出口", days=30, limit=5)
        assert [row["canonical_title"] for row in timeline] == [item_old.title, item_new.title]

        # Historical context lookup for ev_new excludes recent 24h and finds ev_old.
        history_hits = await query_service.find_related_historical_events(ev_new, lookback_days=30, limit=2)
        assert len(history_hits) == 1
        assert history_hits[0][0].id == ev_old.id

        # Agent tool registry exposes both RAG tools and validates args.
        registry = build_news_tool_registry(query_service)
        assert "semantic_search_news" in registry
        assert "get_event_timeline" in registry
        tool_out = await registry.execute("semantic_search_news", {"query": "芯片出口", "limit": 1})
        assert tool_out[0]["url"] == "https://example.test/semi-2"
        with pytest.raises(ToolExecutionError, match="query or event_id"):
            await registry.execute("get_event_timeline", {})

    await engine.dispose()
