"""Personal preference management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.auth import require_admin_api_key, require_read_api_key
from app.schemas.preference import UserPreferenceResponse, UserPreferenceUpdate
from app.services.preference_service import PreferenceService

router = APIRouter(prefix="/api/preferences", tags=["preferences"])


@router.get("", response_model=UserPreferenceResponse)
async def get_preferences(
    request: Request,
    _: None = Depends(require_read_api_key),
) -> object:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Preference service is not configured")
    async with container.session_factory() as session:
        user = await container._default_user(session)
        return await PreferenceService(session).get_or_create(user.id)


@router.put("", response_model=UserPreferenceResponse)
async def update_preferences(
    payload: UserPreferenceUpdate,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> object:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Preference service is not configured")
    async with container.session_factory() as session:
        user = await container._default_user(session)
        return await PreferenceService(session).update(
            user.id,
            focus_keywords=payload.focus_keywords,
            muted_keywords=payload.muted_keywords,
            category_quotas=payload.category_quotas,
            keyword_boost=payload.keyword_boost,
            mute_penalty=payload.mute_penalty,
        )
