"""Operational status and manual collection trigger routes."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select

from app.api.auth import require_admin_api_key, require_read_api_key
from app.api.routes_health import _check_database, _check_redis
from app.models.task import Task

logger = logging.getLogger(__name__)

router = APIRouter(tags=["system"])


@router.get("/api/system/status")
async def get_system_status(
    request: Request,
    _: None = Depends(require_read_api_key),
) -> dict[str, object]:
    settings = request.app.state.settings
    container = getattr(request.app.state, "container", None)
    scheduler = getattr(request.app.state, "scheduler", None)

    checks = {"database": "failed", "redis": "failed"}
    recent_tasks: list[dict[str, object]] = []
    if container is not None:
        db_status, redis_status = await asyncio.gather(
            _check_database(container),
            _check_redis(container),
        )
        checks = {"database": db_status, "redis": redis_status}
        if db_status == "ok":
            async with container.session_factory() as session:
                rows = list(
                    (
                        await session.scalars(
                            select(Task).order_by(Task.created_at.desc()).limit(10)
                        )
                    ).all()
                )
                recent_tasks = [
                    {
                        "id": str(row.id),
                        "task_type": row.task_type,
                        "status": row.status,
                        "started_at": row.started_at.isoformat() if row.started_at else None,
                        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                        "result": row.result,
                        "error_message": row.error_message,
                    }
                    for row in rows
                ]

    next_runs: dict[str, str | None] = {}
    if scheduler is not None:
        for job in scheduler.get_jobs():
            next_runs[str(job.id)] = job.next_run_time.isoformat() if job.next_run_time else None

    synthesis_model = settings.deepseek_synthesis_model or settings.deepseek_model
    return {
        "checks": checks,
        "timezone": settings.timezone,
        "scheduler": {
            "enabled": bool(settings.enable_scheduler),
            "running": scheduler is not None,
            "collection_interval_minutes": settings.news_collection_interval_minutes,
            "digest_schedule_time": settings.digest_schedule_time,
            "digest_window_hours": settings.digest_window_hours,
            "next_runs": next_runs,
        },
        "llm": {
            "configured": bool(container is not None and getattr(container, "agent_available", False)),
            "model": settings.deepseek_model,
            "synthesis_model": synthesis_model,
            "dual_model": synthesis_model != settings.deepseek_model,
        },
        "embedding": {
            "configured": bool(container is not None and getattr(container, "embedding_available", False)),
            "model": settings.embedding_model,
            "dim": settings.embedding_dim,
        },
        "delivery": {
            "channel": settings.message_channel,
            "configured": bool(container is not None and getattr(container, "delivery_available", False)),
        },
        "recent_tasks": recent_tasks,
    }


@router.post("/api/collect/run")
async def trigger_news_collection(
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> dict[str, Any]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Collection service is not configured")

    redis = getattr(container, "redis", None)
    lock: Any = None
    acquired = False
    if redis is not None and hasattr(redis, "lock"):
        try:
            lock = redis.lock("news-agent:collect:run", timeout=600, blocking=False)
            acquired = bool(await lock.acquire(blocking=False))
        except Exception:
            logger.debug("Redis unavailable for manual collection lock; continuing without lock")
            lock = None
        else:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="News collection is already running",
                )
    try:
        result: dict[str, Any] = await container.collect_news()
        return result
    finally:
        if lock is not None and acquired:
            try:
                await lock.release()
            except Exception:
                logger.exception("Failed to release manual collection Redis lock")
