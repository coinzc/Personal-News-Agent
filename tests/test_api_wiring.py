from types import SimpleNamespace

import pytest
from app import main
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient


def test_agent_route_returns_503_when_not_configured() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db"))
    with TestClient(app) as client:
        response = client.post("/api/agent/chat", json={"message": "今天有什么新闻？"})
    assert response.status_code == 503


def test_management_routes_require_api_key_when_configured() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db", admin_api_key="admin-secret"))
    with TestClient(app) as client:
        missing = client.post("/api/digest/generate")
        invalid = client.post("/api/digest/generate", headers={"X-API-Key": "wrong"})
    assert missing.status_code == 401
    assert invalid.status_code == 401


def test_management_route_accepts_api_key() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db", admin_api_key="admin-secret"))
    with TestClient(app) as client:
        del app.state.container
        response = client.post("/api/digest/generate", headers={"X-API-Key": "admin-secret"})
    assert response.status_code == 503


def test_digest_send_route_retries_saved_digest() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db", admin_api_key="admin-secret"))

    class FakeContainer:
        delivery_available = True
        settings = SimpleNamespace(timezone="Asia/Shanghai")

        async def send_daily_digest(self, digest_date):
            assert digest_date is None
            return True

    with TestClient(app) as client:
        app.state.container = FakeContainer()
        response = client.post("/api/digest/send", headers={"X-API-Key": "admin-secret"})
    assert response.status_code == 200
    assert response.json()["sent"] is True


def test_digest_route_returns_503_when_container_is_missing() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db"))
    with TestClient(app) as client:
        del app.state.container
        response = client.post("/api/digest/generate")
    assert response.status_code == 503


def test_wechat_webhook_routes_message_to_agent() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db", wechat_webhook_token="hook-secret"))

    class FakeContainer:
        agent_available = True

        async def chat(self, message: str, *, session_key: str):
            assert message == "今天有什么新闻？"
            assert session_key == "wechat:wx-1"
            return SimpleNamespace(content="今日新闻", conversation_id=None)

    with TestClient(app) as client:
        app.state.container = FakeContainer()
        response = client.post(
            "/api/wechat/webhook",
            headers={"X-WeChat-Webhook-Token": "hook-secret"},
            json={"sender_id": "wx-1", "content": "今天有什么新闻？"},
        )
    assert response.status_code == 200
    assert response.json()["content"] == "今日新闻"


def test_wechat_webhook_is_closed_without_token_configuration() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db"))
    with TestClient(app) as client:
        response = client.post(
            "/api/wechat/webhook",
            json={"sender_id": "wx-1", "content": "今天有什么新闻？"},
        )
    assert response.status_code == 503


def test_wechat_webhook_rejects_incorrect_token() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db", wechat_webhook_token="hook-secret"))
    with TestClient(app) as client:
        response = client.post(
            "/api/wechat/webhook",
            headers={"X-WeChat-Webhook-Token": "wrong"},
            json={"sender_id": "wx-1", "content": "今天有什么新闻？"},
        )
    assert response.status_code == 401


def test_production_requires_management_api_key() -> None:
    try:
        create_app(Settings(app_env="production", database_url="sqlite+aiosqlite:///./test.db"))
    except ValueError as exc:
        assert "ADMIN_API_KEY" in str(exc)
    else:
        raise AssertionError("production app without ADMIN_API_KEY must fail")


def test_app_lifespan_disposes_database_engine_after_container_close(monkeypatch) -> None:
    calls: list[str] = []

    class FakeContainer:
        async def aclose(self) -> None:
            calls.append("container")

    async def dispose() -> None:
        calls.append("database")

    monkeypatch.setattr(main.ApplicationContainer, "from_settings", lambda settings: FakeContainer())
    monkeypatch.setattr(main, "dispose_engine", dispose)
    with TestClient(create_app(Settings(app_env="testing"))):
        pass

    assert calls == ["container", "database"]


def test_app_lifespan_disposes_database_engine_if_container_close_fails(monkeypatch) -> None:
    calls: list[str] = []

    class FakeContainer:
        async def aclose(self) -> None:
            calls.append("container")
            raise RuntimeError("container close failed")

    async def dispose() -> None:
        calls.append("database")

    monkeypatch.setattr(main.ApplicationContainer, "from_settings", lambda settings: FakeContainer())
    monkeypatch.setattr(main, "dispose_engine", dispose)
    with pytest.raises(RuntimeError, match="container close failed"):
        with TestClient(create_app(Settings(app_env="testing"))):
            pass

    assert calls == ["container", "database"]


def test_agent_conversations_and_chat_error_mapping() -> None:
    from app.llm.client import LLMRateLimitError, LLMTimeoutError

    app = create_app(Settings(database_url="sqlite+aiosqlite:///./test.db", admin_api_key="admin-secret"))
    headers = {"X-API-Key": "admin-secret"}

    class FakeContainer:
        agent_available = True

        async def chat(self, message: str, *, session_key: str):
            if message == "timeout":
                raise LLMTimeoutError("timed out")
            if message == "ratelimit":
                raise LLMRateLimitError("rate limited")
            return SimpleNamespace(
                content="已检索到相关新闻。",
                conversation_id="conv-1",
                tool_calls=[{"id": "c1", "function": {"name": "semantic_search_news", "arguments": {"query": "AI"}}}],
                sources=[{"title": "AI Headline", "url": "https://example.test/ai", "source_name": "OpenAI Blog"}],
            )

        async def list_conversations(self, *, limit: int = 30):
            return [
                {
                    "id": "conv-1",
                    "session_key": "web-1",
                    "title": "AI 最新进展",
                    "message_count": 2,
                    "created_at": "2026-12-22T08:00:00+00:00",
                    "updated_at": "2026-12-22T08:01:00+00:00",
                }
            ]

        async def get_conversation(self, session_key: str):
            if session_key != "web-1":
                return None
            return {
                "id": "conv-1",
                "session_key": "web-1",
                "title": "AI 最新进展",
                "messages": [
                    {"id": "m1", "role": "user", "content": "AI 最新进展", "tool_calls": [], "sources": []},
                    {
                        "id": "m2",
                        "role": "assistant",
                        "content": "已检索到相关新闻。",
                        "tool_calls": [],
                        "sources": [{"title": "AI Headline", "url": "https://example.test/ai"}],
                    },
                ],
            }

        async def delete_conversation(self, session_key: str) -> bool:
            return session_key == "web-1"

    with TestClient(app) as client:
        app.state.container = FakeContainer()
        assert client.get("/api/agent/conversations").status_code == 401

        chat_ok = client.post("/api/agent/chat", headers=headers, json={"message": "AI 动态", "session_key": "web-1"})
        assert chat_ok.status_code == 200
        assert chat_ok.json()["sources"][0]["url"] == "https://example.test/ai"

        assert client.post("/api/agent/chat", headers=headers, json={"message": "timeout"}).status_code == 504
        assert client.post("/api/agent/chat", headers=headers, json={"message": "ratelimit"}).status_code == 429

        listed = client.get("/api/agent/conversations", headers=headers)
        assert listed.status_code == 200
        assert listed.json()[0]["session_key"] == "web-1"

        detail = client.get("/api/agent/conversations/web-1", headers=headers)
        assert detail.status_code == 200
        assert len(detail.json()["messages"]) == 2
        assert client.get("/api/agent/conversations/missing", headers=headers).status_code == 404

        assert client.delete("/api/agent/conversations/web-1", headers=headers).status_code == 204
        assert client.delete("/api/agent/conversations/missing", headers=headers).status_code == 404

