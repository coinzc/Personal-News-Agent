"""Conversation memory adapters for the Agent."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.conversation import AgentConversation, AgentMessage

DEFAULT_MAX_HISTORY_MESSAGES = 24


def _derive_conversation_title(user_message: str, *, max_chars: int = 42) -> str:
    compact = " ".join(user_message.split()).strip()
    if len(compact) <= max_chars:
        return compact or "新对话"
    return compact[: max_chars - 1].rstrip() + "…"


def _normalize_wire_tool_calls(raw_calls: Any) -> list[dict[str, Any]]:
    """Ensure tool_calls strictly match the OpenAI Chat Completions wire schema."""

    if not isinstance(raw_calls, list):
        return []
    normalized: list[dict[str, Any]] = []
    for call in raw_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        if not isinstance(function, dict):
            continue
        arguments = function.get("arguments", "{}")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, ensure_ascii=False, default=str)
        normalized.append(
            {
                "id": str(call.get("id", "")),
                "type": str(call.get("type", "function")),
                "function": {
                    "name": str(function.get("name", "")),
                    "arguments": arguments,
                },
            }
        )
    return normalized


def _sanitize_and_trim_history(
    messages: list[dict[str, Any]],
    *,
    max_messages: int = DEFAULT_MAX_HISTORY_MESSAGES,
) -> list[dict[str, Any]]:
    """Strip orphaned tool messages/calls and trim history cleanly on user boundaries."""

    cleaned: list[dict[str, Any]] = []
    index = 0
    total = len(messages)
    while index < total:
        msg = dict(messages[index])
        role = msg.get("role")
        if role == "assistant" and msg.get("tool_calls"):
            calls = _normalize_wire_tool_calls(msg["tool_calls"])
            expected_ids = {call["id"] for call in calls if call.get("id")}
            tool_group: list[dict[str, Any]] = []
            lookahead = index + 1
            while lookahead < total and messages[lookahead].get("role") == "tool":
                tool_group.append(dict(messages[lookahead]))
                lookahead += 1
            found_ids = {str(item.get("tool_call_id", "")) for item in tool_group}
            if calls and expected_ids and expected_ids.issubset(found_ids):
                msg["tool_calls"] = calls
                cleaned.append(msg)
                cleaned.extend(tool_group)
            else:
                # Legacy or incomplete turn without matching tool responses: drop
                # orphaned tool_calls so providers do not reject the next request.
                msg.pop("tool_calls", None)
                if msg.get("content"):
                    cleaned.append(msg)
            index = lookahead
            continue
        if role == "tool":
            # Orphaned tool message without a preceding assistant tool_calls message.
            index += 1
            continue
        cleaned.append(msg)
        index += 1

    if max_messages > 0 and len(cleaned) > max_messages:
        start = len(cleaned) - max_messages
        while start < len(cleaned) and cleaned[start].get("role") != "user":
            start += 1
        cleaned = cleaned[start:]
    return cleaned


@dataclass(slots=True)
class ConversationTurn:
    """Persistable summary of one user/assistant interaction."""

    conversation_id: UUID
    user_message: str
    assistant_message: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class AgentMemory(ABC):
    """Storage boundary used by Agent orchestration."""

    @abstractmethod
    async def load_messages(self, session_key: str) -> list[dict[str, Any]]:
        """Load prior OpenAI-compatible messages for one session."""

    @abstractmethod
    async def save_turn(
        self,
        session_key: str,
        user_message: str,
        assistant_message: str,
        tool_calls: list[dict[str, Any]],
        *,
        turn_messages: list[dict[str, Any]] | None = None,
    ) -> ConversationTurn:
        """Persist one completed interaction."""


class InMemoryConversationMemory(AgentMemory):
    """Deterministic memory adapter for unit tests and local development."""

    def __init__(self, *, max_history_messages: int = DEFAULT_MAX_HISTORY_MESSAGES) -> None:
        self._messages: dict[str, list[dict[str, Any]]] = {}
        self.turns: list[ConversationTurn] = []
        self._ids: dict[str, UUID] = {}
        self.max_history_messages = max_history_messages

    async def load_messages(self, session_key: str) -> list[dict[str, Any]]:
        raw = [dict(message) for message in self._messages.get(session_key, [])]
        return _sanitize_and_trim_history(raw, max_messages=self.max_history_messages)

    async def save_turn(
        self,
        session_key: str,
        user_message: str,
        assistant_message: str,
        tool_calls: list[dict[str, Any]],
        *,
        turn_messages: list[dict[str, Any]] | None = None,
    ) -> ConversationTurn:
        conversation_id = self._ids.setdefault(session_key, uuid4())
        messages = self._messages.setdefault(session_key, [])
        if turn_messages:
            for item in turn_messages:
                messages.append(dict(item))
        else:
            messages.append({"role": "user", "content": user_message})
            messages.append({"role": "assistant", "content": assistant_message})
        turn = ConversationTurn(
            conversation_id=conversation_id,
            user_message=user_message,
            assistant_message=assistant_message,
            tool_calls=[dict(call) for call in tool_calls],
        )
        self.turns.append(turn)
        return turn


class SQLAlchemyConversationMemory(AgentMemory):
    """PostgreSQL/SQLite persistence adapter for Agent conversations."""

    def __init__(
        self,
        session: AsyncSession,
        user_id: UUID,
        *,
        channel: str = "wechat",
        max_history_messages: int = DEFAULT_MAX_HISTORY_MESSAGES,
    ) -> None:
        self.session = session
        self.user_id = user_id
        self.channel = channel
        self.max_history_messages = max_history_messages

    async def _conversation(self, session_key: str) -> AgentConversation | None:
        statement = (
            select(AgentConversation)
            .options(selectinload(AgentConversation.messages))
            .where(AgentConversation.session_key == session_key)
        )
        return cast(AgentConversation | None, await self.session.scalar(statement))

    @staticmethod
    def _wire_message(message: AgentMessage) -> dict[str, Any]:
        wire: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.role == "tool" and message.tool_call_id:
            wire["tool_call_id"] = message.tool_call_id
        if message.role == "assistant":
            calls = message.message_metadata.get("tool_calls")
            if calls:
                wire["tool_calls"] = _normalize_wire_tool_calls(calls)
                if not wire["content"]:
                    wire["content"] = None
        return wire

    async def load_messages(self, session_key: str) -> list[dict[str, Any]]:
        conversation = await self._conversation(session_key)
        if conversation is None:
            return []
        wired = [self._wire_message(message) for message in conversation.messages]
        return _sanitize_and_trim_history(wired, max_messages=self.max_history_messages)

    async def save_turn(
        self,
        session_key: str,
        user_message: str,
        assistant_message: str,
        tool_calls: list[dict[str, Any]],
        *,
        turn_messages: list[dict[str, Any]] | None = None,
    ) -> ConversationTurn:
        conversation = await self._conversation(session_key)
        if conversation is None:
            conversation = AgentConversation(
                user_id=self.user_id,
                session_key=session_key,
                channel=self.channel,
                title=_derive_conversation_title(user_message),
                messages=[],
            )
            self.session.add(conversation)
            await self.session.flush()
        elif not conversation.title:
            conversation.title = _derive_conversation_title(user_message)
        conversation.updated_at = datetime.now(UTC)

        if turn_messages:
            for item in turn_messages:
                role = str(item.get("role", "assistant"))
                content = str(item.get("content") or "")
                metadata: dict[str, object] = {}
                if role == "assistant" and item.get("tool_calls"):
                    metadata["tool_calls"] = _normalize_wire_tool_calls(item["tool_calls"])
                if role == "assistant" and item.get("used_tools"):
                    metadata["used_tools"] = list(item["used_tools"])
                if role == "assistant" and item.get("sources"):
                    metadata["sources"] = list(item["sources"])
                conversation.messages.append(
                    AgentMessage(
                        role=role,
                        content=content,
                        tool_name=str(item["name"]) if item.get("name") else None,
                        tool_call_id=str(item["tool_call_id"]) if item.get("tool_call_id") else None,
                        message_metadata=metadata,
                    )
                )
        else:
            conversation.messages.append(AgentMessage(role="user", content=user_message))
            conversation.messages.append(
                AgentMessage(
                    role="assistant",
                    content=assistant_message,
                    message_metadata={"tool_calls": tool_calls} if tool_calls else {},
                )
            )
        await self.session.commit()
        return ConversationTurn(
            conversation_id=conversation.id,
            user_message=user_message,
            assistant_message=assistant_message,
            tool_calls=tool_calls,
        )

    @staticmethod
    def _visible_messages(messages: list[AgentMessage]) -> list[dict[str, Any]]:
        visible: list[dict[str, Any]] = []
        total = len(messages)
        for idx, msg in enumerate(messages):
            if msg.role == "user":
                visible.append(
                    {
                        "id": str(msg.id),
                        "role": "user",
                        "content": msg.content,
                        "tool_calls": [],
                        "sources": [],
                        "created_at": msg.created_at.isoformat() if msg.created_at else None,
                    }
                )
            elif msg.role == "assistant":
                # Skip intermediate assistant turns that requested tool calls.
                has_tool_calls = bool(msg.message_metadata.get("tool_calls"))
                followed_by_tool = idx + 1 < total and messages[idx + 1].role == "tool"
                if has_tool_calls and (not msg.content.strip() or followed_by_tool):
                    continue
                if not msg.content.strip():
                    continue
                used_tools = msg.message_metadata.get("used_tools")
                raw_sources = msg.message_metadata.get("sources")
                visible.append(
                    {
                        "id": str(msg.id),
                        "role": "assistant",
                        "content": msg.content,
                        "tool_calls": list(used_tools) if isinstance(used_tools, list) else [],
                        "sources": list(raw_sources) if isinstance(raw_sources, list) else [],
                        "created_at": msg.created_at.isoformat() if msg.created_at else None,
                    }
                )
        return visible

    async def list_conversations(self, *, limit: int = 30) -> list[dict[str, Any]]:
        statement = (
            select(AgentConversation)
            .options(selectinload(AgentConversation.messages))
            .where(AgentConversation.user_id == self.user_id)
            .order_by(desc(AgentConversation.updated_at), desc(AgentConversation.created_at))
            .limit(max(1, min(limit, 100)))
        )
        rows = list((await self.session.scalars(statement)).all())
        summaries: list[dict[str, Any]] = []
        for conv in rows:
            visible = self._visible_messages(list(conv.messages))
            first_user = next((m["content"] for m in visible if m["role"] == "user"), "")
            title = conv.title or _derive_conversation_title(first_user)
            summaries.append(
                {
                    "id": str(conv.id),
                    "session_key": conv.session_key,
                    "title": title,
                    "message_count": len(visible),
                    "created_at": conv.created_at.isoformat() if conv.created_at else None,
                    "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
                }
            )
        return summaries

    async def get_conversation_detail(self, session_key: str) -> dict[str, Any] | None:
        statement = (
            select(AgentConversation)
            .options(selectinload(AgentConversation.messages))
            .where(
                AgentConversation.user_id == self.user_id,
                AgentConversation.session_key == session_key,
            )
        )
        conv = cast(AgentConversation | None, await self.session.scalar(statement))
        if conv is None:
            return None
        visible = self._visible_messages(list(conv.messages))
        first_user = next((m["content"] for m in visible if m["role"] == "user"), "")
        return {
            "id": str(conv.id),
            "session_key": conv.session_key,
            "title": conv.title or _derive_conversation_title(first_user),
            "messages": visible,
            "created_at": conv.created_at.isoformat() if conv.created_at else None,
            "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
        }

    async def delete_conversation(self, session_key: str) -> bool:
        statement = select(AgentConversation).where(
            AgentConversation.user_id == self.user_id,
            AgentConversation.session_key == session_key,
        )
        conv = cast(AgentConversation | None, await self.session.scalar(statement))
        if conv is None:
            return False
        await self.session.delete(conv)
        await self.session.commit()
        return True


__all__ = [
    "AgentMemory",
    "ConversationTurn",
    "DEFAULT_MAX_HISTORY_MESSAGES",
    "InMemoryConversationMemory",
    "SQLAlchemyConversationMemory",
]
