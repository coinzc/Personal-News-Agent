"""Tests for Phase 3 (v0.4): full-text extraction, event synthesis, preferences, and WeCom briefing."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from app.channels.digest_delivery import DigestDeliveryService
from app.collectors.full_text import FullTextExtractor
from app.config import Settings
from app.db.base import Base
from app.llm.client import LLMClient
from app.llm.schemas import LLMResponse
from app.main import create_app
from app.models import EventNews, NewsEvent, NewsItem, NewsSource, User
from app.services.digest_service import DailyDigestService
from app.services.news_llm_service import EventSynthesizer
from app.services.preference_service import PreferenceProfile, PreferenceService
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class StubSynthesisLLM(LLMClient):
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload
        self.messages: list[list[dict[str, object]]] = []

    async def complete(self, messages, *, json_mode=False, tools=None) -> LLMResponse:
        self.messages.append(messages)
        return LLMResponse(
            content=json.dumps(self.payload, ensure_ascii=False),
            model="deepseek-reasoner",
            latency_ms=2,
        )


@pytest.mark.asyncio
async def test_full_text_extractor_extracts_caches_and_blocks_ssrf() -> None:
    calls: list[str] = []
    article_html = """
    <html><body><nav>Menu</nav><article>
    <h1>Deep AI Architecture Breakthrough</h1>
    <p>Researchers published a comprehensive evaluation demonstrating a three-fold efficiency improvement across
    long-context reasoning benchmarks while cutting memory bandwidth requirements significantly.</p>
    <p>The engineering team confirmed open-source weights and reproducible training scripts will ship next week.</p>
    </article></body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/redirect-internal":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})
        if request.url.path == "/pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.7")
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=article_html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        extractor = FullTextExtractor(client=mock_client, timeout=5.0)

        good_item = NewsItem(title="Good", url="https://example.test/good", category="AI", language="en")
        ok = await extractor.extract_for_item(good_item)
        assert ok is True
        assert good_item.full_text_status == "ok"
        assert good_item.full_text is not None
        assert "three-fold efficiency improvement" in good_item.full_text
        assert len(calls) == 1

        # Second call hits cached ok status without refetching.
        assert await extractor.extract_for_item(good_item) is True
        assert len(calls) == 1

        # Redirect to internal IP and non-HTML content fail gracefully.
        bad_redirect = NewsItem(title="SSRF", url="https://example.test/redirect-internal", category="AI")
        assert await extractor.extract_for_item(bad_redirect) is False
        assert bad_redirect.full_text_status == "failed"

        pdf_item = NewsItem(title="PDF", url="https://example.test/pdf", category="AI")
        assert await extractor.extract_for_item(pdf_item) is False
        assert pdf_item.full_text_status == "failed"

        direct_internal = NewsItem(title="Local", url="http://169.254.169.254/latest", category="AI")
        assert await extractor.extract_for_item(direct_internal) is False
        assert direct_internal.full_text_status == "failed"


@pytest.mark.asyncio
async def test_event_synthesizer_multi_source_and_single_source_hallucination_guard() -> None:
    src_a = NewsSource(name="TechCrunch", url="https://tc.example/rss", source_type="rss", category="AI", priority=90)
    src_b = NewsSource(name="CNBC", url="https://cnbc.example/rss", source_type="rss", category="财经", priority=80)
    event = NewsEvent(canonical_title="AI chip partnership", category="AI", importance_score=92.0)

    art_a = NewsItem(
        source=src_a,
        source_id=src_a.id,
        title="Startup signs massive GPU deal",
        url="https://tc.example/1",
        category="AI",
        full_text="Detailed technical rollout text from TechCrunch explaining cluster architecture.",
        full_text_status="ok",
    )
    art_b = NewsItem(
        source=src_b,
        source_id=src_b.id,
        title="Wall Street reacts to $10B AI compute deal",
        url="https://cnbc.example/1",
        category="财经",
        full_text="Financial analysts estimate margin expansion over the next four quarters.",
        full_text_status="ok",
    )
    hist_event = NewsEvent(
        canonical_title="Earlier compute shortage warning",
        summary="Last month suppliers warned of tight HBM inventory.",
        category="AI",
        last_seen_at=datetime.now(UTC) - timedelta(days=10),
    )

    llm = StubSynthesisLLM(
        {
            "title_zh": "AI 独角兽签下百亿美元算力大单",
            "core_facts": "双方达成百亿美元算力集群采购协议，预计分四个季度交付。",
            "why_it_matters": "头部模型竞争进一步向重资产算力基础设施集中。",
            "source_perspectives": "TechCrunch 聚焦集群架构细节，CNBC 侧重对毛利率与资本开支的影响。",
            "historical_context": "该协议延续了上月供应链预警 HBM 紧缺后的提前锁单潮。",
            "tags": ["AI", "算力", "芯片"],
        }
    )
    synthesizer = EventSynthesizer(llm)

    # Multi-source + historical event retains perspectives and historical context.
    briefing = await synthesizer.synthesize(event, [art_a, art_b], historical_events=[hist_event])
    assert briefing.title_zh == "AI 独角兽签下百亿美元算力大单"
    assert briefing.source_perspectives is not None
    assert briefing.historical_context is not None
    assert "TechCrunch" in str(llm.messages[0][1]["content"])
    assert "CNBC" in str(llm.messages[0][1]["content"])
    assert "Earlier compute shortage warning" in str(llm.messages[0][1]["content"])

    # Single source without historical events must clear both optional fields.
    single_briefing = await synthesizer.synthesize(event, [art_a], historical_events=[])
    assert single_briefing.source_perspectives is None
    assert single_briefing.historical_context is None


@pytest.mark.asyncio
async def test_digest_pipeline_applies_preferences_on_demand_fulltext_synthesis_and_wecom_format(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'phase3-digest.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSession(engine, expire_on_commit=False) as session:
        user = User(display_name="Personal User")
        src_1 = NewsSource(
            name="OpenAI Blog", url="https://oai.test/rss", source_type="rss", category="AI", priority=90
        )
        src_2 = NewsSource(
            name="The Verge", url="https://verge.test/rss", source_type="rss", category="AI", priority=80
        )
        session.add_all([user, src_1, src_2])
        await session.flush()

        # Persist user preferences: boost "DeepSeek", mute "Gossip", quota AI=1.
        await PreferenceService(session).update(
            user.id,
            focus_keywords=["DeepSeek"],
            muted_keywords=["Gossip"],
            category_quotas={"AI": 1},
            keyword_boost=25.0,
        )

        ts = datetime(2026, 12, 15, 23, 0, tzinfo=UTC)  # 07:00 CST inside 24h window
        muted_item = NewsItem(
            source_id=src_1.id,
            title="Celebrity Gossip at tech gala",
            url="https://oai.test/gossip",
            category="AI",
            language="en",
            published_at=ts,
        )
        muted_ev = NewsEvent(canonical_title=muted_item.title, category="AI", importance_score=99.0)

        normal_item = NewsItem(
            source_id=src_1.id,
            title="Generic cloud update",
            url="https://oai.test/cloud",
            category="AI",
            language="en",
            published_at=ts,
        )
        normal_ev = NewsEvent(canonical_title=normal_item.title, category="AI", importance_score=75.0)

        focus_item_1 = NewsItem(
            source_id=src_1.id,
            title="DeepSeek releases open reasoning benchmark",
            url="https://oai.test/ds-1",
            category="AI",
            language="en",
            published_at=ts,
        )
        focus_item_2 = NewsItem(
            source_id=src_2.id,
            title="DeepSeek reasoning update shakes developer tooling",
            url="https://verge.test/ds-2",
            category="AI",
            language="en",
            published_at=ts,
        )
        # Base score 65 + 25 focus boost = 90 > 75 normal_ev!
        focus_ev = NewsEvent(canonical_title=focus_item_1.title, category="AI", importance_score=65.0)

        session.add_all([muted_item, muted_ev, normal_item, normal_ev, focus_item_1, focus_item_2, focus_ev])
        await session.flush()
        session.add_all(
            [
                EventNews(event=muted_ev, news_item=muted_item, is_primary=True),
                EventNews(event=normal_ev, news_item=normal_item, is_primary=True),
                EventNews(event=focus_ev, news_item=focus_item_1, is_primary=True),
                EventNews(event=focus_ev, news_item=focus_item_2, is_primary=False),
            ]
        )
        await session.commit()

        fetched_urls: list[str] = []

        async def fake_full_text(candidates):
            for art in candidates:
                fetched_urls.append(art.url)
                art.full_text = f"Full text for {art.title}"
                art.full_text_status = "ok"
            return len(candidates)

        async def fake_synthesize(ev, arts):
            assert len(arts) == 2
            return {
                "title_zh": "DeepSeek 发布开源推理基准",
                "core_facts": "新基准覆盖代码与数学推理，并在多语言场景开源评测集。",
                "why_it_matters": "降低开源团队复现推理模型的评测门槛。",
                "source_perspectives": "OpenAI Blog 聚焦评测方法论，The Verge 侧重开发者生态反馈。",
                "historical_context": "延续上月多款开源推理模型发布后的标准化趋势。",
                "tags": ["DeepSeek", "开源"],
            }

        service = DailyDigestService(
            session,
            user_id=user.id,
            timezone="Asia/Shanghai",
            extract_full_text=fake_full_text,
            synthesize_event=fake_synthesize,
        )
        digest = await service.generate_daily_digest(date(2026, 12, 16))

        # Only the selected AI event's 2 articles were fetched (muted & unselected skipped!).
        assert set(fetched_urls) == {"https://oai.test/ds-1", "https://verge.test/ds-2"}
        ai_rows = digest.sections["categories"]["AI"]
        assert len(ai_rows) == 1
        assert ai_rows[0]["title"] == "DeepSeek 发布开源推理基准"
        assert ai_rows[0]["importance_score"] == 90.0
        assert ai_rows[0]["source_count"] == 2

        # Event briefing persisted back to DB.
        refreshed_ev = await session.get(NewsEvent, focus_ev.id)
        assert refreshed_ev is not None
        assert refreshed_ev.briefing["title_zh"] == "DeepSeek 发布开源推理基准"
        assert refreshed_ev.summary == "新基准覆盖代码与数学推理，并在多语言场景开源评测集。"

        # WeCom compact delivery includes deep briefing sections and multi-source links.
        compact = DigestDeliveryService.compact_content(digest)
        assert "💡 影响研判：" in compact
        assert "🔍 多源视角：" in compact
        assert "🕰️ 脉络延续：" in compact
        assert "OpenAI Blog / The Verge" in compact
        assert "https://oai.test/ds-1" in compact
        assert "https://verge.test/ds-2" in compact
    await engine.dispose()


@pytest.mark.asyncio
async def test_preferences_api_routes(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'pref-api.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app_settings = Settings(app_env="testing", admin_api_key="secret")
    app = create_app(app_settings)
    app.state.settings = app_settings

    async def default_user(session: AsyncSession) -> User:
        user = User(display_name="Pref API User")
        from sqlalchemy import select

        existing = await session.scalar(select(User).where(User.display_name == "Pref API User"))
        if existing is not None:
            return existing
        session.add(user)
        await session.flush()
        return user

    app.state.container = SimpleNamespace(
        session_factory=factory,
        settings=app_settings,
        _default_user=default_user,
    )
    headers = {"X-API-Key": "secret"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/preferences")).status_code == 401
        initial = await client.get("/api/preferences", headers=headers)
        assert initial.status_code == 200
        assert initial.json()["focus_keywords"] == []

        updated = await client.put(
            "/api/preferences",
            headers=headers,
            json={
                "focus_keywords": ["Agent", "Rust", "agent"],
                "muted_keywords": ["广告"],
                "category_quotas": {"AI": 5, "科学": 0},
                "keyword_boost": 15.0,
            },
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["focus_keywords"] == ["Agent", "Rust"]
        assert body["muted_keywords"] == ["广告"]
        assert body["category_quotas"] == {"AI": 5, "科学": 0}
        assert body["keyword_boost"] == 15.0

    # Verify PreferenceProfile pure scoring math as well.
    profile = PreferenceProfile(focus_keywords=["AI", "Rust"], muted_keywords=["spam"], keyword_boost=10.0)
    assert profile.adjust_score(70.0, "AI written in Rust") == 90.0
    assert profile.is_muted("Daily SPAM digest") is True
    await engine.dispose()


def test_llm_briefing_schemas_coerce_sentence_lists_and_overlong_tags() -> None:
    from app.llm.schemas import DigestTrendSummary, EventBriefing, NewsSummary

    briefing = EventBriefing.model_validate(
        {
            "title_zh": "OpenAI 发布 GPT-6.2 Cyber",
            "core_facts": [
                "OpenAI 推出面向漏洞发现与修补的 GPT-6.2 Cyber。",
                "该模型面向 Daybreak Red 客户开放，并支持固件漏洞修补。",
            ],
            "why_it_matters": ["前沿模型正加速切入专业网络安全攻防场景。"],
            "source_perspectives": "null",
            "historical_context": [],
            "corrected_category": "None",
            "tags": [f"tag{i}" for i in range(12)],
        }
    )
    assert briefing.core_facts == (
        "OpenAI 推出面向漏洞发现与修补的 GPT-6.2 Cyber。"
        "该模型面向 Daybreak Red 客户开放，并支持固件漏洞修补。"
    )
    assert briefing.why_it_matters == "前沿模型正加速切入专业网络安全攻防场景。"
    assert briefing.source_perspectives is None
    assert briefing.historical_context is None
    assert briefing.corrected_category is None
    assert len(briefing.tags) == 8

    trend = DigestTrendSummary.model_validate(
        {
            "trend_summary": ["AI 安全与监管同步升温。", "芯片出口管制继续收紧。"],
            "key_themes": "AI安全、芯片出口、大模型、版权、并购、消费、多余主题",
        }
    )
    assert trend.trend_summary == "AI 安全与监管同步升温。芯片出口管制继续收紧。"
    assert len(trend.key_themes) == 6

    summary = NewsSummary.model_validate(
        {
            "title_zh": "测试标题",
            "summary_zh": ["第一句事实。", "第二句事实。"],
        }
    )
    assert summary.summary_zh == "第一句事实。第二句事实。"

