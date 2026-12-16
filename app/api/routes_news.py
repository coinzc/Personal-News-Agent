from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.auth import require_read_api_key
from app.services.news_query_service import SQLAlchemyNewsToolService

router = APIRouter(prefix="/api/news", tags=["news"])


def _session_factory(request: Request) -> Any:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="News service is not configured")
    return container.session_factory


@router.get("")
async def list_news(
    request: Request,
    q: str | None = Query(default=None, min_length=1, max_length=200),
    category: str | None = Query(default=None, min_length=1, max_length=64),
    semantic: bool = Query(default=False),
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=20, ge=1, le=100),
    _: None = Depends(require_read_api_key),
) -> list[dict[str, object]]:
    container = getattr(request.app.state, "container", None)
    embedding_client = getattr(container, "embedding", None) if container is not None else None
    async with _session_factory(request)() as session:
        service = SQLAlchemyNewsToolService(session, embedding_client=embedding_client)
        if q and semantic:
            return await service.semantic_search_news(q, days=days, category=category, limit=limit)
        if q:
            return await service.search_news(q, category, limit)
        return await service.get_latest_news(category, limit)


@router.get("/{news_id}")
async def get_news(
    news_id: UUID,
    request: Request,
    _: None = Depends(require_read_api_key),
) -> dict[str, object]:
    async with _session_factory(request)() as session:
        result = await SQLAlchemyNewsToolService(session).get_news_detail(news_id, None)
    if result is None:
        raise HTTPException(status_code=404, detail="News article not found")
    return result
