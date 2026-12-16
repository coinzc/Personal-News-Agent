from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.auth import require_read_api_key
from app.services.news_query_service import SQLAlchemyNewsToolService

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("")
async def list_events(
    request: Request,
    q: str = Query(default="", max_length=200),
    category: str | None = Query(default=None, min_length=1, max_length=64),
    limit: int = Query(default=20, ge=1, le=100),
    _: None = Depends(require_read_api_key),
) -> list[dict[str, object]]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Event service is not configured")
    async with container.session_factory() as session:
        return await SQLAlchemyNewsToolService(session).search_events(q, category, limit)


@router.get("/{event_id}/timeline")
async def get_event_timeline(
    event_id: UUID,
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=8, ge=1, le=30),
    _: None = Depends(require_read_api_key),
) -> list[dict[str, object]]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Event service is not configured")
    embedding_client = getattr(container, "embedding", None)
    async with container.session_factory() as session:
        service = SQLAlchemyNewsToolService(session, embedding_client=embedding_client)
        return await service.get_event_timeline(event_id=event_id, days=days, limit=limit)
