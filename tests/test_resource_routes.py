from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest
from app.collectors.base import CollectorHTTPError
from app.collectors.rss import RSSCollector
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models import DailyDigest, EventNews, NewsEvent, NewsItem, NewsSource, Task, User
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_news_event_digest_and_source_routes(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'resources.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    app_settings = Settings(app_env="testing", admin_api_key="admin-secret")
    app = create_app(app_settings)
    app.state.settings = app_settings

    class StubRedis:
        async def ping(self) -> bool:
            return True

    async def fake_collect() -> dict[str, object]:
        return {"sources": 1, "failed_sources": 0, "successful_sources": 1, "inserted": 2, "skipped": 0}

    app.state.container = SimpleNamespace(
        session_factory=factory,
        settings=app_settings,
        redis=StubRedis(),
        agent_available=False,
        delivery_available=False,
        collect_news=fake_collect,
    )
    auth_headers = {"X-API-Key": "admin-secret"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Read endpoints require API key when REQUIRE_AUTH_FOR_READ=True and ADMIN_API_KEY is set.
        assert (await client.get("/api/sources")).status_code == 401
        assert (await client.get("/api/news")).status_code == 401
        assert (await client.get("/api/events")).status_code == 401
        assert (await client.get("/api/digest/today")).status_code == 401
        assert (await client.get("/api/system/status")).status_code == 401

        source_payload = {
            "name": "Test RSS",
            "url": "https://example.test/rss",
            "source_type": "rss",
            "category": "AI",
            "config": {"api_token": "must-not-be-returned"},
        }
        created = await client.post("/api/sources", headers=auth_headers, json=source_payload)
        assert created.status_code == 201
        source_id = created.json()["id"]
        assert "config" not in created.json()

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        async with factory() as session:
            source = await session.get(NewsSource, UUID(source_id))
            assert source is not None
            user = User(display_name="API user")
            item = NewsItem(
                source_id=source.id,
                title="OpenAI releases a new model",
                url="https://example.test/article",
                category="AI",
                language="en",
                published_at=datetime.now(UTC),
            )
            event = NewsEvent(canonical_title="OpenAI releases a new model", category="AI", importance_score=88)
            session.add_all([user, item, event])
            await session.flush()
            session.add(EventNews(event=event, news_item=item, is_primary=True))
            session.add(
                DailyDigest(
                    user_id=user.id,
                    digest_date=today,
                    timezone="Asia/Shanghai",
                    status="completed",
                    content="Today's digest",
                    sections={"categories": {}, "trend_analysis": ""},
                )
            )
            session.add(Task(task_type="collect_news", status="completed", payload={}, result={"inserted": 1}))
            await session.commit()

        duplicate = await client.post("/api/sources", headers=auth_headers, json=source_payload)
        assert duplicate.status_code == 409

        listed = await client.get("/api/sources", headers=auth_headers)
        assert listed.status_code == 200
        assert listed.json()[0]["name"] == "Test RSS"
        assert "config" not in listed.json()[0]

        updated = await client.put(
            f"/api/sources/{source_id}",
            headers=auth_headers,
            json={"enabled": False, "priority": 10},
        )
        assert updated.status_code == 200
        assert updated.json()["enabled"] is False
        assert updated.json()["priority"] == 10

        news_response = await client.get("/api/news", headers=auth_headers, params={"q": "OpenAI"})
        assert news_response.status_code == 200
        assert news_response.json()[0]["title"] == "OpenAI releases a new model"
        assert news_response.json()[0]["source_name"] == "Test RSS"
        assert news_response.json()[0]["importance_score"] == 88
        events_response = await client.get("/api/events", headers=auth_headers, params={"q": "OpenAI"})
        assert events_response.status_code == 200
        assert events_response.json()[0]["importance_score"] == 88
        digest_response = await client.get("/api/digest/today", headers=auth_headers)
        assert digest_response.status_code == 200
        assert digest_response.json()["content"] == "Today's digest"

        history_response = await client.get("/api/digest/history", headers=auth_headers)
        assert history_response.status_code == 200
        assert history_response.json()[0]["digest_date"] == today.isoformat()

        by_date = await client.get(f"/api/digest/{today.isoformat()}", headers=auth_headers)
        assert by_date.status_code == 200
        assert by_date.json()["content"] == "Today's digest"

        status_response = await client.get("/api/system/status", headers=auth_headers)
        assert status_response.status_code == 200
        status_body = status_response.json()
        assert status_body["checks"] == {"database": "ok", "redis": "ok"}
        assert status_body["recent_tasks"][0]["task_type"] == "collect_news"

        collect_response = await client.post("/api/collect/run", headers=auth_headers)
        assert collect_response.status_code == 200
        assert collect_response.json()["inserted"] == 2

        unauthorized = await client.delete(f"/api/sources/{source_id}")
        assert unauthorized.status_code == 401
        deleted = await client.delete(f"/api/sources/{source_id}", headers=auth_headers)
        assert deleted.status_code == 204

    await engine.dispose()


@pytest.mark.asyncio
async def test_source_mutations_require_management_key() -> None:
    app = create_app(Settings(app_env="testing", admin_api_key="admin-secret"))
    app.state.settings = Settings(app_env="testing", admin_api_key="admin-secret")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/sources",
            json={"name": "Test", "url": "https://example.test/rss", "category": "AI"},
        )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_ssrf_protection_blocks_internal_source_urls_and_redirects() -> None:
    app = create_app(Settings(app_env="testing", admin_api_key="admin-secret"))
    app.state.settings = Settings(app_env="testing", admin_api_key="admin-secret")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for bad_url in (
            "http://127.0.0.1:8000/rss",
            "http://169.254.169.254/latest/meta-data/",
            "http://localhost/feed",
            "file:///etc/passwd",
        ):
            res = await client.post(
                "/api/sources",
                headers={"X-API-Key": "admin-secret"},
                json={"name": "Bad", "url": bad_url, "category": "AI"},
            )
            assert res.status_code == 400

    # Collector must also reject redirects to internal addresses.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        collector = RSSCollector(client=mock_client, max_retries=0)
        source = SimpleNamespace(url="https://example.test/redirect", enabled=True, category="AI", language="en")
        with pytest.raises(CollectorHTTPError):
            await collector.collect(source)
