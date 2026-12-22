"""Persisted DailyDigest delivery through an injected message channel."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.base import MessageChannel
from app.models.digest import DailyDigest

logger = logging.getLogger(__name__)
_DELIVERY_LOCK_TIMEOUT_SECONDS = 600
_DEFAULT_DEEP_READ_LIMIT = 3
_MAX_TREND_DISPLAY_CHARS = 220
_MAX_DEEP_SUMMARY_CHARS = 200
_MAX_DEEP_INSIGHT_CHARS = 90
_MAX_DEEP_SUBNOTE_CHARS = 80


class _DeliveryLock(Protocol):
    async def __aenter__(self) -> Any: ...

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...


_CATEGORY_ORDER = ("AI", "科技", "编程", "财经", "商业", "国际", "科学")
_CATEGORY_EMOJIS = {
    "AI": "🤖",
    "科技": "💻",
    "编程": "👨‍💻",
    "财经": "📈",
    "商业": "💼",
    "国际": "🌍",
    "科学": "🔬",
}

_TRUNCATED_CLAUSE_READ_MORE_RE = re.compile(
    r"([。！？!?])\s*[^。！？!?\n]{1,18}(?:[…⋯]+|\.{2,})\s*"
    r"(?:(?:请?在|前往|点击|访问|去)\s*[A-Za-z0-9\u4e00-\u9fff·._\- ]{1,35}?\s*)?"
    r"(?:阅读完整报道|阅读全文|查看完整报道|查看全文|阅读原文|继续阅读)[。！!.\s]*$",
    flags=re.IGNORECASE,
)
_READ_MORE_TAIL_RE = re.compile(
    r"(?:[…⋯]+|\.{2,}|[—–\-]|\s)*"
    r"(?:(?:请?在|前往|点击|访问|去)\s*[A-Za-z0-9\u4e00-\u9fff·._\- ]{1,35}?\s*"
    r"(?:阅读完整报道|阅读全文|查看完整报道|查看全文|阅读原文|继续阅读)"
    r"|(?:阅读完整报道|阅读全文|查看完整报道|阅读原文)"
    r"|(?:Read\s+more|Continue\s+reading|Read\s+the\s+full\s+(?:story|article|report))\b[^。！？\n]*)"
    r"[。！!.\s]*$",
    flags=re.IGNORECASE,
)
_BROKEN_URL_TAIL_RE = re.compile(
    r"(?:[，,；;。\s])*(?:来源网址|原文网址|原文链接|文章链接|来源链接|网址|链接)(?:为|是)?[：:\s]*$"
)
_META_SUMMARY_PREFIX_RE = re.compile(
    r"^(?:该?文章|这篇(?:文章|报道)|本文|此文|本篇报道)(?:的)?(?:标题(?:为|是|称)|主要介绍了|介绍了|探讨了|讲述了|报道称|称)[：:，,\s]*"
)
_COMPARE_STRIP_RE = re.compile(r"[\s\W_]+", flags=re.UNICODE)


def _clean_display_text(value: object, *, fallback: str) -> str:
    """Remove provider-added interaction metadata and RSS boilerplate tails."""

    raw = str(value or "").strip()
    if not raw:
        return fallback
    had_read_more_tail = bool(_READ_MORE_TAIL_RE.search(raw))
    text = _TRUNCATED_CLAUSE_READ_MORE_RE.sub(r"\1", raw)
    text = _READ_MORE_TAIL_RE.sub("", text)
    text = re.sub(r"https?://\S+", "", text, flags=re.IGNORECASE)
    text = _BROKEN_URL_TAIL_RE.sub("", text)
    text = re.sub(r"(?:点赞数|点赞|likes?)\s*[:：]?\s*\d+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:评论数|评论|comments?)\s*[:：]?\s*\d+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:点数|得分|获得|得到)\s*[:：]?\s*\d+\s*分?", "", text)
    text = re.sub(r"(?:共有|共)\s*\d+\s*条?评论", "", text)
    text = re.sub(r"评论链接?", "", text)
    text = re.sub(r"\s*[|｜]\s*", " ", text)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"^[\s|｜,，;；-]+|[\s|｜,，;；-]+$", "", text)
    if not text:
        return fallback
    if had_read_more_tail and re.search(r"[\u3400-\u9fff]$", text):
        text += "。"
    return text


def _clean_summary_text(value: object, *, title: str) -> str:
    """Clean a summary and return empty string when it merely parrots the headline."""

    cleaned = _clean_display_text(value, fallback="")
    if not cleaned:
        return ""
    stripped = _META_SUMMARY_PREFIX_RE.sub("", cleaned).strip(" \t\r\n“”\"'「」『』。")
    norm_summary = _COMPARE_STRIP_RE.sub("", stripped).casefold()
    norm_title = _COMPARE_STRIP_RE.sub("", title).casefold()
    if not norm_summary or norm_summary == norm_title:
        return ""
    if norm_title and norm_summary in norm_title:
        return ""
    return cleaned


def _trim_to_sentence_budget(text: str, *, max_chars: int) -> str:
    """Keep concise text intact; trim abnormally long blobs at a clean sentence boundary."""

    if not text or len(text) <= max_chars:
        return text
    window = text[:max_chars]
    min_cut = max_chars // 2
    best = -1
    for sep in ("。", "！", "？", "；", ". ", "! ", "? "):
        pos = window.rfind(sep)
        if pos >= min_cut:
            end = pos + len(sep.rstrip())
            if end > best:
                best = end
    if best > 0:
        return window[:best].rstrip()
    for sep in ("，", ",", "、"):
        pos = window.rfind(sep)
        if pos >= min_cut:
            return window[:pos].rstrip("，,、 ") + "…"
    return window[: max_chars - 1].rstrip() + "…"


def _escape_md_link_text(text: str) -> str:
    return text.replace("[", "【").replace("]", "】").replace("\n", " ").strip()


def _escape_md_url(url: str) -> str:
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _row_identity(row: dict[str, Any]) -> str:
    event_id = str(row.get("event_id") or "").strip()
    if event_id:
        return f"event:{event_id}"
    news_id = str(row.get("news_id") or "").strip()
    if news_id:
        return f"news:{news_id}"
    url = _primary_url(row)
    if url:
        return f"url:{url}"
    return f"title:{str(row.get('title') or '').strip().casefold()}"


def _extract_sources(row: dict[str, Any]) -> list[tuple[str, str]]:
    raw_sources = row.get("sources")
    extracted: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    if isinstance(raw_sources, list):
        for src in raw_sources:
            if not isinstance(src, dict):
                continue
            name = str(src.get("name") or "").strip()
            url = str(src.get("url") or "").strip()
            key = url or f"name:{name}"
            if key in seen_urls:
                continue
            seen_urls.add(key)
            if name or url:
                extracted.append((name or "原文", url))
    if not extracted:
        fallback_name = str(row.get("source_name") or "未知来源").strip()
        fallback_url = str(row.get("url") or "").strip()
        if fallback_name or fallback_url:
            extracted.append((fallback_name or "未知来源", fallback_url))
    return extracted


def _primary_url(row: dict[str, Any]) -> str:
    direct = str(row.get("url") or "").strip()
    if direct:
        return direct
    for _, url in _extract_sources(row):
        if url:
            return url
    return ""


class DigestDeliveryService:
    def __init__(self, session: AsyncSession, channel: MessageChannel, *, redis: Any | None = None) -> None:
        self.session = session
        self.channel = channel
        self.redis = redis

    def _supports_markdown(self) -> bool:
        msg_type = getattr(self.channel, "message_type", None)
        if isinstance(msg_type, str):
            return msg_type == "markdown"
        return type(self.channel).__name__ != "WeChatAdapter"

    @staticmethod
    def compact_content(
        digest: DailyDigest,
        *,
        markdown: bool = True,
        deep_read_limit: int = _DEFAULT_DEEP_READ_LIMIT,
    ) -> str:
        """Build a tiered (Deep Reads + Quick Flashes) phone-friendly delivery view."""

        payload = digest.sections or {}
        categories = payload.get("categories", {})
        if not isinstance(categories, dict):
            categories = {}

        active_categories: list[str] = []
        deduped_entries: list[tuple[str, dict[str, Any]]] = []
        seen_identities: set[str] = set()
        seen_urls: set[str] = set()

        for category in _CATEGORY_ORDER:
            raw_rows = categories.get(category)
            if not isinstance(raw_rows, list) or not raw_rows:
                continue
            kept_for_category = 0
            for row in raw_rows:
                if not isinstance(row, dict):
                    continue
                ident = _row_identity(row)
                primary_url = _primary_url(row)
                if ident in seen_identities or (primary_url and primary_url in seen_urls):
                    continue
                seen_identities.add(ident)
                if primary_url:
                    seen_urls.add(primary_url)
                deduped_entries.append((category, row))
                kept_for_category += 1
            if kept_for_category > 0:
                active_categories.append(category)

        window_info = payload.get("window")
        window_label = (
            str(window_info.get("label")).strip()
            if isinstance(window_info, dict) and window_info.get("label")
            else ""
        )
        date_str = digest.digest_date.isoformat()

        blocks: list[str] = []
        if markdown:
            subtitle = (
                f"> 覆盖时段：{window_label}（北京时间）｜精选 {len(deduped_entries)} 条"
                if window_label and deduped_entries
                else (
                    f"> {date_str} 08:00（北京时间）｜精选 {len(deduped_entries)} 条"
                    if deduped_entries
                    else f"> {date_str} 08:00（北京时间）"
                )
            )
            blocks.append(f"## 📰 今日新闻早报 · {date_str}\n{subtitle}")
        else:
            subtitle = (
                f"覆盖时段：{window_label}（北京时间）｜精选 {len(deduped_entries)} 条"
                if window_label and deduped_entries
                else f"{date_str} 08:00（北京时间）"
            )
            blocks.append(f"今日新闻早报 · {date_str}\n{subtitle}")

        if not deduped_entries:
            blocks.append("暂无可用新闻")
            return "\n\n".join(blocks)

        raw_trend = str(payload.get("trend_analysis") or "")
        if raw_trend.startswith("今日覆盖领域："):
            trend = "今日覆盖领域：" + ("、".join(active_categories) or "暂无新闻数据") + "。"
        else:
            trend = _trim_to_sentence_budget(
                _clean_display_text(raw_trend, fallback="暂无趋势分析"),
                max_chars=_MAX_TREND_DISPLAY_CHARS,
            )
        blocks.append(f"**📌 今日脉络**\n{trend}" if markdown else f"📌 今日脉络\n{trend}")

        deep_entries, flash_entries = DigestDeliveryService._partition_entries(
            deduped_entries,
            raw_highlights=payload.get("top_highlights"),
            deep_read_limit=max(1, deep_read_limit),
        )

        blocks.append("**🔥 重磅深读**" if markdown else "🔥 重磅深读")
        for index, (category, row) in enumerate(deep_entries, 1):
            blocks.append(
                DigestDeliveryService._format_deep_read_block(index, category, row, markdown=markdown)
            )

        if flash_entries:
            flash_lines = ["**⚡ 各领域快讯**" if markdown else "⚡ 各领域快讯"]
            for category, row in flash_entries:
                flash_lines.append(
                    DigestDeliveryService._format_quick_flash_line(category, row, markdown=markdown)
                )
            blocks.append("\n".join(flash_lines))

        return "\n\n".join(blocks)

    @staticmethod
    def _partition_entries(
        deduped_entries: list[tuple[str, dict[str, Any]]],
        *,
        raw_highlights: object,
        deep_read_limit: int,
    ) -> tuple[list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]]]:
        by_identity = {_row_identity(row): (cat, row) for cat, row in deduped_entries}
        by_url = {_primary_url(row): (cat, row) for cat, row in deduped_entries if _primary_url(row)}
        by_title = {
            str(row.get("title") or "").strip().casefold(): (cat, row)
            for cat, row in deduped_entries
            if str(row.get("title") or "").strip()
        }

        deep_entries: list[tuple[str, dict[str, Any]]] = []
        chosen_ids: set[str] = set()

        if isinstance(raw_highlights, list):
            for candidate in raw_highlights:
                if not isinstance(candidate, dict) or len(deep_entries) >= deep_read_limit:
                    continue
                matched = (
                    by_identity.get(_row_identity(candidate))
                    or by_url.get(_primary_url(candidate))
                    or by_title.get(str(candidate.get("title") or "").strip().casefold())
                )
                if matched is None:
                    continue
                ident = _row_identity(matched[1])
                if ident in chosen_ids:
                    continue
                chosen_ids.add(ident)
                deep_entries.append(matched)

        if len(deep_entries) < min(deep_read_limit, len(deduped_entries)):
            ranked = sorted(
                enumerate(deduped_entries),
                key=lambda item: (-float(item[1][1].get("importance_score") or 0.0), item[0]),
            )
            for _, entry in ranked:
                if len(deep_entries) >= deep_read_limit:
                    break
                ident = _row_identity(entry[1])
                if ident in chosen_ids:
                    continue
                chosen_ids.add(ident)
                deep_entries.append(entry)

        flash_entries = [entry for entry in deduped_entries if _row_identity(entry[1]) not in chosen_ids]
        return deep_entries, flash_entries

    @staticmethod
    def _format_deep_read_block(
        index: int,
        category: str,
        row: dict[str, Any],
        *,
        markdown: bool,
    ) -> str:
        clean_title = _clean_display_text(row.get("title"), fallback="未命名新闻")
        clean_summary = _trim_to_sentence_budget(
            _clean_summary_text(row.get("summary"), title=clean_title),
            max_chars=_MAX_DEEP_SUMMARY_CHARS,
        )
        primary_url = _primary_url(row)
        sources = _extract_sources(row)
        source_label = " / ".join(name for name, _ in sources if name) or str(row.get("source_name") or "未知来源")
        cat_tag = f"{_CATEGORY_EMOJIS[category]} {category}"
        published_at = str(row.get("published_at") or "").strip()
        meta_parts = [cat_tag]
        if published_at:
            meta_parts.append(published_at)
        meta_parts.append(source_label)
        meta_text = " · ".join(meta_parts)

        lines: list[str] = []
        if markdown:
            if primary_url:
                lines.append(f"**[{index}. {_escape_md_link_text(clean_title)}]({_escape_md_url(primary_url)})**")
            else:
                lines.append(f"**{index}. {clean_title}**")
        else:
            lines.append(f"{index}. {clean_title}")

        if clean_summary:
            lines.append(clean_summary)

        quote_prefix = "> " if markdown else ""
        if row.get("why_it_matters"):
            why_text = _trim_to_sentence_budget(
                _clean_display_text(row.get("why_it_matters"), fallback=""),
                max_chars=_MAX_DEEP_INSIGHT_CHARS,
            )
            lines.append(f"{quote_prefix}💡 影响研判：{why_text}")
        if row.get("source_perspectives"):
            persp_text = _trim_to_sentence_budget(
                _clean_display_text(row.get("source_perspectives"), fallback=""),
                max_chars=_MAX_DEEP_SUBNOTE_CHARS,
            )
            lines.append(f"{quote_prefix}🔍 多源视角：{persp_text}")
        if row.get("historical_context"):
            hist_text = _trim_to_sentence_budget(
                _clean_display_text(row.get("historical_context"), fallback=""),
                max_chars=_MAX_DEEP_SUBNOTE_CHARS,
            )
            lines.append(f"{quote_prefix}🕰️ 脉络延续：{hist_text}")

        if markdown:
            linked_sources = [(name, url) for name, url in sources if url]
            if len(linked_sources) >= 2:
                links_md = " | ".join(
                    f"[{_escape_md_link_text(name or f'源{idx}')}]({_escape_md_url(url)})"
                    for idx, (name, url) in enumerate(linked_sources, 1)
                )
                lines.append(f'<font color="comment">{meta_text}</font> · {links_md}')
            elif primary_url:
                lines.append(f'<font color="comment">{meta_text}</font> · [原文链接]({_escape_md_url(primary_url)})')
            else:
                lines.append(f'<font color="comment">{meta_text}</font>')
        else:
            lines.append(meta_text)
            if primary_url:
                lines.append(f"原文链接：{primary_url}")

        return "\n".join(lines)

    @staticmethod
    def _format_quick_flash_line(category: str, row: dict[str, Any], *, markdown: bool) -> str:
        clean_title = _clean_display_text(row.get("title"), fallback="未命名新闻")
        primary_url = _primary_url(row)
        sources = _extract_sources(row)
        source_label = " / ".join(name for name, _ in sources if name) or str(row.get("source_name") or "未知来源")
        cat_tag = f"{_CATEGORY_EMOJIS[category]} {category}"

        if markdown:
            title_md = (
                f"[{_escape_md_link_text(clean_title)}]({_escape_md_url(primary_url)})"
                if primary_url
                else clean_title
            )
            linked_sources = [(name, url) for name, url in sources if url]
            extra_links = ""
            if len(linked_sources) >= 2:
                extra_links = "".join(
                    f" · [{_escape_md_link_text(name or f'源{idx}')}]({_escape_md_url(url)})"
                    for idx, (name, url) in enumerate(linked_sources[1:], 2)
                )
            return (
                f'• <font color="comment">{cat_tag}｜</font>{title_md} '
                f'<font color="comment">· {source_label}</font>{extra_links}'
            )
        url_suffix = f" {primary_url}" if primary_url else ""
        return f"• [{cat_tag}] {clean_title}（{source_label}）{url_suffix}"

    async def send_daily_digest(self, digest: DailyDigest, recipient: str) -> bool:
        if not digest.content:
            return False
        lock: _DeliveryLock
        if self.redis is not None:
            lock = _DigestDeliveryLock(self.redis, str(digest.id))
        else:
            lock = _NoopDeliveryLock()
        try:
            async with lock:
                await self.session.refresh(digest)
                if digest.status != "completed" and digest.status != "send_failed":
                    return False
                rendered = self.compact_content(digest, markdown=self._supports_markdown())
                await self.channel.send_text(recipient, rendered)
                digest.status = "sent"
                digest.sent_at = datetime.now(UTC)
                digest.error_message = None
                await self.session.commit()
                logger.info("Daily digest sent digest_id=%s", digest.id)
                return True
        except DigestDeliveryInProgress:
            logger.info("Daily digest delivery already in progress digest_id=%s", digest.id)
            return False
        except Exception as exc:
            digest.status = "send_failed"
            digest.error_message = self._safe_error(exc)
            await self.session.commit()
            logger.exception("Daily digest delivery failed digest_id=%s", digest.id)
            return False

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        return f"{type(exc).__name__}: {str(exc)}"[:2_000]


class _DigestDeliveryLock:
    def __init__(self, redis: Any, digest_id: str) -> None:
        self._lock = redis.lock(
            f"news-agent:digest-delivery:{digest_id}",
            timeout=_DELIVERY_LOCK_TIMEOUT_SECONDS,
            blocking=False,
        )

    async def __aenter__(self) -> _DigestDeliveryLock:
        acquired = await self._lock.acquire(blocking=False)
        if not acquired:
            raise DigestDeliveryInProgress
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        try:
            await self._lock.release()
        except Exception:
            logger.exception("Failed to release daily digest delivery lock")


class _NoopDeliveryLock:
    async def __aenter__(self) -> _NoopDeliveryLock:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None


class DigestDeliveryInProgress(RuntimeError):
    """Another process currently owns the delivery lock for this digest."""


__all__ = ["DigestDeliveryService"]
