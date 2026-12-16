from __future__ import annotations

import time
from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.auth import require_admin_api_key, require_read_api_key
from app.collectors.rss import RSSCollector
from app.models.source import NewsSource
from app.schemas.source import NewsSourceCreate, NewsSourceResponse, NewsSourceUpdate
from app.utils.url_safety import UnsafeURLError, validate_public_url

router = APIRouter(prefix="/api/sources", tags=["sources"])


def _container(request: Request) -> Any:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Source service is not configured")
    return container


@router.get("", response_model=list[NewsSourceResponse])
async def list_sources(
    request: Request,
    enabled: bool | None = None,
    category: str | None = Query(default=None, min_length=1, max_length=64),
    _: None = Depends(require_read_api_key),
) -> list[NewsSource]:
    statement = select(NewsSource).order_by(NewsSource.priority.desc(), NewsSource.name.asc())
    if enabled is not None:
        statement = statement.where(NewsSource.enabled.is_(enabled))
    if category is not None:
        statement = statement.where(NewsSource.category == category)
    async with _container(request).session_factory() as session:
        return list((await session.scalars(statement)).all())


@router.post("", response_model=NewsSourceResponse, status_code=status.HTTP_201_CREATED)
async def create_source(
    payload: NewsSourceCreate,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> NewsSource:
    data = payload.model_dump()
    try:
        data["url"] = validate_public_url(str(data["url"]))
    except UnsafeURLError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    source = NewsSource(**data)
    async with _container(request).session_factory() as session:
        session.add(source)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail="News source URL already exists") from exc
        await session.refresh(source)
        return source


@router.put("/{source_id}", response_model=NewsSourceResponse)
async def update_source(
    source_id: UUID,
    payload: NewsSourceUpdate,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> NewsSource:
    updates = payload.model_dump(exclude_unset=True)
    if "url" in updates and updates["url"] is not None:
        try:
            updates["url"] = validate_public_url(str(updates["url"]))
        except UnsafeURLError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    async with _container(request).session_factory() as session:
        source = cast(NewsSource | None, await session.get(NewsSource, source_id))
        if source is None:
            raise HTTPException(status_code=404, detail="News source not found")
        for field, value in updates.items():
            setattr(source, field, value)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail="News source URL already exists") from exc
        await session.refresh(source)
        return source


@router.post("/{source_id}/test")
async def test_source(
    source_id: UUID,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> dict[str, object]:
    async with _container(request).session_factory() as session:
        source = cast(NewsSource | None, await session.get(NewsSource, source_id))
        if source is None:
            raise HTTPException(status_code=404, detail="News source not found")
    started = time.perf_counter()
    collector = RSSCollector(timeout=10.0, max_retries=1, backoff_factor=0.2)
    try:
        items = await collector.collect(source)
    except Exception as exc:
        return {
            "ok": False,
            "source_id": str(source_id),
            "items_count": 0,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "sample_titles": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "ok": True,
        "source_id": str(source_id),
        "items_count": len(items),
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "sample_titles": [item.title for item in items[:3]],
        "error": None,
    }


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: UUID,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> Response:
    async with _container(request).session_factory() as session:
        source = await session.get(NewsSource, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="News source not found")
        await session.delete(source)
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
