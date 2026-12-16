"""SSRF-safe on-demand full-text article extractor with trafilatura + BS4 fallback."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from app.models.news import NewsItem
from app.utils.url_safety import UnsafeURLError, validate_public_url_async

try:
    import trafilatura
except ImportError:  # pragma: no cover - optional fallback
    trafilatura = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_MAX_REDIRECTS = 5
_MIN_EXTRACTED_CHARS = 80
_MAX_STORED_CHARS = 20_000
_ALLOWED_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")


class FullTextExtractor:
    """Fetch and clean full article body text on demand for selected digest candidates."""

    _USER_AGENT = "PersonalNewsAgent/0.4 (+https://github.com/coinzc/Personal-News-Agent)"

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        max_bytes: int = 2_097_152,
        max_concurrency: int = 6,
        per_domain_concurrency: int = 2,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_concurrency = max_concurrency
        self.per_domain_concurrency = per_domain_concurrency
        self._client = client
        self._global_sem = asyncio.Semaphore(max_concurrency)
        self._domain_sems: dict[str, asyncio.Semaphore] = {}

    def _domain_semaphore(self, url: str) -> asyncio.Semaphore:
        host = (urlsplit(url).hostname or "unknown").lower()
        sem = self._domain_sems.get(host)
        if sem is None:
            sem = asyncio.Semaphore(self.per_domain_concurrency)
            self._domain_sems[host] = sem
        return sem

    async def extract_url(self, url: str) -> str | None:
        """Download one URL safely and return cleaned full text, or None on failure."""

        owns = self._client is None
        resolve_dns = owns
        try:
            await validate_public_url_async(url, resolve_dns=resolve_dns)
        except UnsafeURLError:
            logger.warning("Blocked unsafe full-text URL: %s", url)
            return None

        client = self._client or httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=False,
            headers={
                "User-Agent": self._USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5",
            },
        )
        try:
            async with self._global_sem, self._domain_semaphore(url):
                html_text = await self._fetch_html(client, url, resolve_dns=resolve_dns)
            if not html_text:
                return None
            extracted = await asyncio.to_thread(self._extract_text, html_text, url)
            if not extracted or len(extracted) < _MIN_EXTRACTED_CHARS:
                return None
            return extracted[:_MAX_STORED_CHARS]
        except Exception as exc:
            logger.warning("Full-text extraction failed url=%s error=%s", url, type(exc).__name__)
            return None
        finally:
            if owns:
                await client.aclose()

    async def _fetch_html(self, client: httpx.AsyncClient, url: str, *, resolve_dns: bool) -> str | None:
        current_url = url
        for _ in range(_MAX_REDIRECTS + 1):
            await validate_public_url_async(current_url, resolve_dns=resolve_dns)
            response = await client.get(current_url, timeout=self.timeout, follow_redirects=False)
            if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("location"):
                current_url = urljoin(current_url, response.headers["location"])
                continue
            if response.status_code >= 400:
                return None
            content_type = response.headers.get("content-type", "").lower()
            if content_type and not any(allowed in content_type for allowed in _ALLOWED_CONTENT_TYPES):
                return None
            raw = response.content[: self.max_bytes]
            encoding = response.encoding or "utf-8"
            return raw.decode(encoding, errors="replace")
        return None

    @staticmethod
    def _extract_text(html_text: str, url: str) -> str:
        if trafilatura is not None:
            try:
                text = trafilatura.extract(
                    html_text,
                    url=url,
                    include_comments=False,
                    include_tables=False,
                    favor_recall=True,
                )
                if text and len(text.strip()) >= _MIN_EXTRACTED_CHARS:
                    return re.sub(r"\n{3,}", "\n\n", text.strip())
            except Exception:
                logger.debug("trafilatura extraction raised an error; falling back to BeautifulSoup")

        soup = BeautifulSoup(html_text, "html.parser")
        for tag in soup(("script", "style", "noscript", "header", "footer", "nav", "aside")):
            tag.decompose()
        container = soup.find("article") or soup.find("main") or soup.body or soup
        paragraphs = [
            re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
            for p in container.find_all("p")
        ]
        joined = "\n\n".join(p for p in paragraphs if len(p) >= 25)
        if len(joined) >= _MIN_EXTRACTED_CHARS:
            return joined
        return re.sub(r"\s+", " ", container.get_text(" ", strip=True)).strip()

    async def extract_for_item(self, item: NewsItem, *, force: bool = False) -> bool:
        """Populate ``item.full_text`` and status metadata in place; return True if ok."""

        if not force and item.full_text_status == "ok" and item.full_text:
            return True
        if not force and item.full_text_status == "failed":
            return False
        text = await self.extract_url(item.url)
        item.full_text_fetched_at = datetime.now(UTC)
        if text:
            item.full_text = text
            item.full_text_status = "ok"
            return True
        item.full_text_status = "failed"
        return False

    async def extract_for_items(self, items: Sequence[NewsItem], *, force: bool = False) -> int:
        """Concurrently extract full text for a batch of candidate articles."""

        if not items:
            return 0
        results = await asyncio.gather(*(self.extract_for_item(item, force=force) for item in items))
        return sum(1 for ok in results if ok)


__all__ = ["FullTextExtractor"]
