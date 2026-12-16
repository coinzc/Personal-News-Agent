from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.auth import require_admin_api_key, require_read_api_key
from app.services.news_query_service import SQLAlchemyNewsToolService

router = APIRouter(prefix="/api/digest", tags=["digest"])


@router.get("/today")
async def get_today_digest(
    request: Request,
    _: None = Depends(require_read_api_key),
) -> dict[str, object]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Digest service is not configured")
    target_date = datetime.now(ZoneInfo(container.settings.timezone)).date()
    async with container.session_factory() as session:
        digest = await SQLAlchemyNewsToolService(session).get_daily_digest(target_date)
    if digest is None:
        raise HTTPException(status_code=404, detail="Today's digest not found")
    return digest


@router.get("/history")
async def list_digest_history(
    request: Request,
    limit: int = Query(default=14, ge=1, le=90),
    _: None = Depends(require_read_api_key),
) -> list[dict[str, object]]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Digest service is not configured")
    async with container.session_factory() as session:
        return await SQLAlchemyNewsToolService(session).list_daily_digests(limit=limit)


@router.get("/{digest_date}")
async def get_digest_by_date(
    digest_date: date,
    request: Request,
    _: None = Depends(require_read_api_key),
) -> dict[str, object]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Digest service is not configured")
    async with container.session_factory() as session:
        digest = await SQLAlchemyNewsToolService(session).get_daily_digest(digest_date)
    if digest is None:
        raise HTTPException(status_code=404, detail="Digest not found for the requested date")
    return digest


@router.post("/generate")
async def generate_digest(
    request: Request,
    digest_date: date | None = None,
    force: bool = False,
    _: None = Depends(require_admin_api_key),
) -> dict[str, object]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Digest service is not configured")
    digest = await container.generate_daily_digest(digest_date, force=force)
    return {"id": str(digest.id), "date": digest.digest_date.isoformat(), "status": digest.status}


@router.post("/send")
async def send_digest(
    request: Request,
    digest_date: date | None = None,
    _: None = Depends(require_admin_api_key),
) -> dict[str, object]:
    container = getattr(request.app.state, "container", None)
    if container is None or not container.delivery_available:
        raise HTTPException(status_code=503, detail="Digest delivery is not configured")
    sent = await container.send_daily_digest(digest_date)
    target_date = digest_date or datetime.now(ZoneInfo(container.settings.timezone)).date()
    return {"date": target_date.isoformat(), "sent": sent}
