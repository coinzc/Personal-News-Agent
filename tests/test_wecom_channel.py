from __future__ import annotations

import json

import httpx
import pytest
from app.channels.base import ChannelError
from app.channels.wecom import WeComGroupBotAdapter


@pytest.mark.asyncio
async def test_wecom_sends_markdown_and_chunks_utf8() -> None:
    requests: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"}, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = WeComGroupBotAdapter(
        webhook="https://qyapi.test/cgi-bin/webhook/send?key=secret", client=client, max_chars=20
    )
    result = await adapter.send_text("ignored", "标题\n这是较长的一段中文内容")
    await client.aclose()
    assert result.provider == "wecom_group_bot"
    assert all(item["msgtype"] == "markdown" for item in requests)
    assert len(requests) > 1
    assert all(len(item["markdown"]["content"].encode("utf-8")) <= 20 for item in requests)


@pytest.mark.asyncio
async def test_wecom_retries_http_429() -> None:
    attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, request=request)
        return httpx.Response(200, json={"errcode": 0}, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await WeComGroupBotAdapter(webhook="https://qyapi.test/send", client=client, backoff_factor=0).send_text(
        "x", "hello"
    )
    await client.aclose()
    assert attempts == 2


@pytest.mark.asyncio
async def test_wecom_rejects_api_error_without_leaking_webhook() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errcode": 40001, "errmsg": "bad"}, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(ChannelError, match="rejected"):
        await WeComGroupBotAdapter(webhook="https://qyapi.test/send?key=secret", client=client).send_text("x", "hello")
    await client.aclose()


@pytest.mark.asyncio
async def test_wecom_splits_on_paragraph_blocks_and_avoids_duplicate_digest_heading() -> None:
    sent_chunks: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        sent_chunks.append(payload["markdown"]["content"])
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"}, request=request)

    header = "## 📰 今日新闻早报 · 2026-12-15\n> 覆盖时段：12-14 08:00 至 12-15 08:00"
    item_1 = "**[1. 第一条重磅新闻](https://example.test/1)**\n第一条完整摘要不会与标题分离。"
    item_2 = "**[2. 第二条重磅新闻](https://example.test/2)**\n第二条完整摘要同样必须和标题保持在同一条消息里。"
    full_content = f"{header}\n\n{item_1}\n\n{item_2}"

    # Budget fits header + item_1, forcing item_2 as a whole block into chunk 2.
    budget = len(f"{header}（1/2）\n\n{item_1}".encode()) + 20
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = WeComGroupBotAdapter(
        webhook="https://qyapi.test/send?key=secret",
        client=client,
        max_chars=budget,
    )
    await adapter.send_text("ignored", full_content)
    await client.aclose()

    assert len(sent_chunks) == 2
    assert all(len(chunk.encode("utf-8")) <= budget for chunk in sent_chunks)
    # Chunk 1 merges (1/2) into the existing header line instead of repeating 今日新闻早报 twice.
    assert sent_chunks[0].startswith("## 📰 今日新闻早报 · 2026-12-15（1/2）\n")
    assert sent_chunks[0].count("今日新闻早报") == 1
    # Item 2's title and summary stay together in chunk 2 (never cut mid-item).
    assert "第二条重磅新闻" not in sent_chunks[0]
    assert "**[2. 第二条重磅新闻](https://example.test/2)**\n第二条完整摘要" in sent_chunks[1]

