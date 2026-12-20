"""Enterprise WeChat group bot outbound message adapter."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.channels.base import ChannelError, MessageChannel, MessageResult


class WeComGroupBotAdapter(MessageChannel):
    """Deliver text or Markdown through an Enterprise WeChat group bot."""

    def __init__(
        self,
        *,
        webhook: str | None = None,
        message_type: str = "markdown",
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        max_chars: int = 3_800,
        client: httpx.AsyncClient | None = None,
        sender: Callable[[str, str, str], Awaitable[MessageResult]] | None = None,
    ) -> None:
        if message_type not in {"text", "markdown"}:
            raise ValueError("message_type must be text or markdown")
        if max_chars <= 0:
            raise ValueError("max_chars must be positive")
        self.webhook = webhook
        self.message_type = message_type
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.max_chars = max_chars
        self._client = client
        self._sender = sender

    def split_message(
        self,
        content: str,
        *,
        max_bytes: int | None = None,
        first_max_bytes: int | None = None,
    ) -> list[str]:
        """Split preferentially on paragraph blocks (``\\n\\n``), falling back to lines and UTF-8 cuts."""

        if not content:
            raise ValueError("content must not be empty")
        limit = self.max_chars if max_bytes is None else max_bytes
        first_limit = limit if first_max_bytes is None else first_max_bytes
        if limit <= 0 or first_limit <= 0:
            raise ValueError("max_bytes must be positive")
        stripped = content.strip("\r\n")
        if not stripped:
            return [content[: self._safe_cut(content, first_limit)]]
        if len(stripped.encode("utf-8")) <= limit and first_max_bytes is None:
            return [stripped]

        chunks: list[str] = []
        current = ""
        for raw_block in stripped.split("\n\n"):
            block = raw_block.strip("\r\n")
            if not block:
                continue
            active_limit = first_limit if not chunks else limit
            candidate = f"{current}\n\n{block}" if current else block
            if len(candidate.encode("utf-8")) <= active_limit:
                current = candidate
                continue
            if current:
                chunks.append(current.rstrip())
                current = ""
            active_limit = first_limit if not chunks else limit
            if len(block.encode("utf-8")) <= active_limit:
                current = block
                continue
            sub_chunks = self._split_oversized_block(block, active_limit, next_limit=limit)
            chunks.extend(sub_chunks[:-1])
            current = sub_chunks[-1]
        if current:
            chunks.append(current.rstrip())
        return chunks or [content[: self._safe_cut(content, first_limit)]]

    def _split_oversized_block(self, block: str, limit: int, *, next_limit: int | None = None) -> list[str]:
        subsequent_limit = limit if next_limit is None else next_limit
        chunks: list[str] = []
        current = ""
        for line in block.splitlines(keepends=True):
            active_limit = limit if not chunks else subsequent_limit
            if len((current + line).encode("utf-8")) <= active_limit:
                current += line
                continue
            if current:
                chunks.append(current.rstrip())
                current = ""
            active_limit = limit if not chunks else subsequent_limit
            while len(line.encode("utf-8")) > active_limit:
                cut = self._safe_cut(line, active_limit)
                chunks.append(line[:cut])
                line = line[cut:]
                active_limit = subsequent_limit
            current = line
        if current:
            chunks.append(current.rstrip())
        return chunks or [block[: self._safe_cut(block, limit)]]

    @staticmethod
    def _safe_cut(value: str, max_bytes: int) -> int:
        size = 0
        for index, character in enumerate(value):
            next_size = len(character.encode("utf-8"))
            if size + next_size > max_bytes:
                return max(index, 1)
            size += next_size
        return len(value)

    async def send_text(self, recipient: str, content: str) -> MessageResult:
        del recipient  # Group bots address the configured group, not a user ID.
        chunks = self.split_message(content)
        if len(chunks) > 1:
            # Reserve bytes for the per-chunk heading so the final payload also
            # stays within the Enterprise WeChat limit.
            first_line = content.strip("\r\n").partition("\n")[0]
            has_inline_title = "今日新闻早报" in first_line
            for _ in range(3):
                heading_bytes = max(
                    len(self._chunk_heading(i, len(chunks)).encode("utf-8"))
                    for i in range(1, len(chunks) + 1)
                )
                inline_bytes = len(f"（1/{len(chunks)}）".encode())
                rest_budget = self.max_chars - heading_bytes if heading_bytes < self.max_chars else self.max_chars
                first_budget = (
                    self.max_chars - inline_bytes
                    if has_inline_title and inline_bytes < self.max_chars
                    else rest_budget
                )
                limited = self.split_message(
                    content,
                    max_bytes=rest_budget,
                    first_max_bytes=first_budget,
                )
                if len(limited) == len(chunks):
                    chunks = limited
                    break
                chunks = limited
        last: MessageResult | None = None
        for index, chunk in enumerate(chunks, start=1):
            body = chunk if len(chunks) == 1 else self._decorate_chunk(chunk, index, len(chunks))
            last = await self._send_chunk(body)
        return last or MessageResult(provider="wecom_group_bot")

    def _decorate_chunk(self, chunk: str, index: int, total: int) -> str:
        first_line, sep, rest = chunk.partition("\n")
        if index == 1 and "今日新闻早报" in first_line:
            inline = f"{first_line}（1/{total}）{sep}{rest}"
            if len(inline.encode("utf-8")) <= self.max_chars:
                return inline
        return f"{self._chunk_heading(index, total)}{chunk}"

    def _chunk_heading(self, index: int, total: int) -> str:
        if self.message_type == "markdown":
            md_full = f"**📰 今日新闻早报（{index}/{total}）**\n\n"
            if len(md_full.encode("utf-8")) < self.max_chars:
                return md_full
        full = f"今日新闻早报（{index}/{total}）\n\n"
        if len(full.encode("utf-8")) < self.max_chars:
            return full
        short = f"{index}/{total}\n"
        if len(short.encode("utf-8")) < self.max_chars:
            return short
        return ""

    async def _send_chunk(self, content: str) -> MessageResult:
        for attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            try:
                if self._sender is not None:
                    return await self._sender(self.message_type, content, self.webhook or "")
                if not self.webhook:
                    raise ChannelError("Enterprise WeChat webhook is not configured")
                payload: dict[str, Any]
                if self.message_type == "markdown":
                    payload = {"msgtype": "markdown", "markdown": {"content": content}}
                else:
                    payload = {"msgtype": "text", "text": {"content": content}}
                context: Any = (
                    httpx.AsyncClient(timeout=self.timeout) if self._client is None else _ClientContext(self._client)
                )
                async with context as client:
                    response = await client.post(self.webhook, json=payload)
                    if response.status_code == 429 or response.status_code >= 500:
                        raise httpx.HTTPStatusError(
                            "retryable Enterprise WeChat response",
                            request=response.request,
                            response=response,
                        )
                    response.raise_for_status()
                    result = response.json() if response.content else {}
                    if result.get("errcode", 0) != 0:
                        raise ChannelError("Enterprise WeChat rejected the message")
                    return MessageResult(provider="wecom_group_bot")
            except ChannelError:
                raise
            except (httpx.TimeoutException, httpx.RequestError, httpx.HTTPStatusError) as exc:
                if attempt >= self.max_retries:
                    raise ChannelError("Enterprise WeChat delivery failed after retries") from exc
                await asyncio.sleep(self.backoff_factor * 2**attempt)
            finally:
                elapsed = time.perf_counter() - started
                _ = elapsed  # Keep timing available for tracing without logging secrets.
        raise ChannelError("Enterprise WeChat delivery failed")


class _ClientContext:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self.client

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None


__all__ = ["WeComGroupBotAdapter"]
