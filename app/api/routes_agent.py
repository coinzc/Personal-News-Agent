from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.api.auth import require_admin_api_key
from app.llm.client import LLMError, LLMRateLimitError, LLMTimeoutError
from app.schemas.agent import (
    AgentChatRequest,
    AgentChatResponse,
    AgentConversationDetail,
    AgentConversationSummary,
    AgentSourceRef,
)

router = APIRouter(prefix="/api/agent", tags=["agent"])


@router.post("/chat", response_model=AgentChatResponse)
async def chat(
    payload: AgentChatRequest,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> AgentChatResponse:
    container = getattr(request.app.state, "container", None)
    if container is None or not container.agent_available:
        raise HTTPException(status_code=503, detail="Agent service is not configured")
    try:
        result = await container.chat(payload.message, session_key=payload.session_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LLMTimeoutError as exc:
        raise HTTPException(status_code=504, detail="模型响应超时，请稍后重试") from exc
    except LLMRateLimitError as exc:
        raise HTTPException(status_code=429, detail="模型调用频率受限，请稍后重试") from exc
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"模型服务暂时不可用：{exc}") from exc

    raw_sources = getattr(result, "sources", None) or []
    sources = [AgentSourceRef.model_validate(item) for item in raw_sources if isinstance(item, dict)]
    return AgentChatResponse(
        content=result.content,
        conversation_id=str(result.conversation_id) if result.conversation_id else None,
        tool_calls=result.tool_calls,
        sources=sources,
    )


@router.get("/conversations", response_model=list[AgentConversationSummary])
async def list_conversations(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
    _: None = Depends(require_admin_api_key),
) -> list[AgentConversationSummary]:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Agent service is not configured")
    rows = await container.list_conversations(limit=limit)
    return [AgentConversationSummary.model_validate(row) for row in rows]


@router.get("/conversations/{session_key}", response_model=AgentConversationDetail)
async def get_conversation(
    session_key: str,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> AgentConversationDetail:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Agent service is not configured")
    detail = await container.get_conversation(session_key)
    if detail is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return AgentConversationDetail.model_validate(detail)


@router.delete("/conversations/{session_key}", status_code=204)
async def delete_conversation(
    session_key: str,
    request: Request,
    _: None = Depends(require_admin_api_key),
) -> Response:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Agent service is not configured")
    deleted = await container.delete_conversation(session_key)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return Response(status_code=204)
