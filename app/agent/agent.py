"""Tool-calling News Agent orchestration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.agent.memory import AgentMemory
from app.agent.planner import AgentPlanner
from app.agent.tools import ToolExecutionError, ToolRegistry
from app.llm.client import LLMClient
from app.llm.schemas import TokenUsage

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AgentResult:
    content: str
    conversation_id: UUID | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)


def _extract_sources_from_tool_result(
    result: Any,
    seen_urls: set[str],
    sources: list[dict[str, Any]],
    *,
    max_sources: int = 8,
) -> None:
    """Collect deduplicated citation metadata from tool outputs for UI evidence chips."""

    if len(sources) >= max_sources:
        return

    def add_source(
        *,
        title: object,
        url: object,
        source_name: object = None,
        published_at: object = None,
        category: object = None,
    ) -> None:
        if len(sources) >= max_sources:
            return
        url_str = str(url or "").strip()
        if not url_str.startswith(("http://", "https://")) or url_str in seen_urls:
            return
        title_str = str(title or "").strip()
        if not title_str:
            return
        seen_urls.add(url_str)
        sources.append(
            {
                "title": title_str[:180],
                "url": url_str,
                "source_name": str(source_name or "").strip() or None,
                "published_at": str(published_at or "").strip() or None,
                "category": str(category or "").strip() or None,
            }
        )

    def inspect_entry(entry: Any) -> None:
        if len(sources) >= max_sources or not isinstance(entry, dict):
            return
        category = entry.get("category")
        if entry.get("url"):
            add_source(
                title=entry.get("title") or entry.get("canonical_title"),
                url=entry.get("url"),
                source_name=entry.get("source_name"),
                published_at=entry.get("published_at") or entry.get("last_seen_at"),
                category=category,
            )
        articles = entry.get("articles")
        if isinstance(articles, list):
            for art in articles:
                if isinstance(art, dict):
                    add_source(
                        title=art.get("title") or entry.get("canonical_title"),
                        url=art.get("url"),
                        source_name=art.get("source_name"),
                        published_at=art.get("published_at"),
                        category=art.get("category") or category,
                    )
        nested_sources = entry.get("sources")
        if isinstance(nested_sources, list):
            for src in nested_sources:
                if isinstance(src, dict):
                    add_source(
                        title=entry.get("title") or src.get("name"),
                        url=src.get("url"),
                        source_name=src.get("name") or entry.get("source_name"),
                        published_at=entry.get("published_at"),
                        category=category,
                    )
        sections = entry.get("sections")
        if isinstance(sections, dict):
            categories = sections.get("categories")
            if isinstance(categories, dict):
                for cat_name, rows in categories.items():
                    if isinstance(rows, list):
                        for row in rows:
                            if isinstance(row, dict):
                                inspect_entry({**row, "category": row.get("category") or cat_name})

    if isinstance(result, list):
        for item in result:
            inspect_entry(item)
    elif isinstance(result, dict):
        inspect_entry(result)


class NewsAgent:
    """Understand requests, select tools, aggregate results, and answer."""

    def __init__(
        self,
        llm_client: LLMClient,
        tool_registry: ToolRegistry,
        memory: AgentMemory,
        *,
        planner: AgentPlanner | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.tool_registry = tool_registry
        self.memory = memory
        self.planner = planner or AgentPlanner()

    async def handle(self, user_message: str, *, session_key: str = "default") -> AgentResult:
        normalized = user_message.strip()
        if not normalized:
            raise ValueError("user_message must not be empty")
        if len(normalized) > 4_000:
            raise ValueError("user_message is too long")
        messages = self.planner.initial_messages(await self.memory.load_messages(session_key), normalized)
        turn_messages: list[dict[str, Any]] = [{"role": "user", "content": normalized}]
        recorded: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        total = TokenUsage()
        final = ""
        for _ in range(self.planner.max_tool_rounds):
            response = await self.llm_client.complete(messages, tools=self.tool_registry.definitions())
            total = TokenUsage(
                prompt_tokens=total.prompt_tokens + response.usage.prompt_tokens,
                completion_tokens=total.completion_tokens + response.usage.completion_tokens,
                total_tokens=total.total_tokens + response.usage.total_tokens,
            )
            if not response.tool_calls:
                final = response.content.strip()
                break
            assistant_msg = self.planner.assistant_tool_message(response.content, response.tool_calls)
            messages.append(assistant_msg)
            turn_messages.append(assistant_msg)
            for call in response.tool_calls:
                recorded.append(
                    {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}
                )
                try:
                    result = await self.tool_registry.execute(call.name, call.arguments)
                except ToolExecutionError as exc:
                    result = {"error": str(exc)}
                else:
                    _extract_sources_from_tool_result(result, seen_urls, sources)
                tool_msg = self.planner.tool_result_message(call, result)
                messages.append(tool_msg)
                turn_messages.append({**tool_msg, "name": call.name})
        else:
            final = "I could not complete the requested news lookup within the tool-call limit."
        final = final or "I could not produce a response from the available news data."
        final_msg: dict[str, Any] = {"role": "assistant", "content": final}
        if recorded:
            final_msg["used_tools"] = [dict(call) for call in recorded]
        if sources:
            final_msg["sources"] = [dict(src) for src in sources]
        turn_messages.append(final_msg)
        turn = await self.memory.save_turn(session_key, normalized, final, recorded, turn_messages=turn_messages)
        logger.info("Agent turn completed conversation_id=%s tool_calls=%d", turn.conversation_id, len(recorded))
        return AgentResult(
            content=final,
            conversation_id=turn.conversation_id,
            tool_calls=recorded,
            sources=sources,
            usage=total,
        )

    async def chat(self, user_message: str, *, session_key: str = "default") -> AgentResult:
        return await self.handle(user_message, session_key=session_key)


__all__ = ["AgentResult", "NewsAgent"]
