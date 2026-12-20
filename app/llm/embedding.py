"""Provider-neutral and OpenAI-compatible async embedding clients."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)

from app.config import Settings, get_settings
from app.db.types import normalize_vector
from app.llm.client import (
    LLMConfigurationError,
    LLMRateLimitError,
    LLMServiceError,
    LLMTimeoutError,
)
from app.models.news import NewsItem

logger = logging.getLogger(__name__)
_MAX_EMBED_BODY_CHARS = 400


def build_article_embedding_text(item: NewsItem) -> str:
    """Build a concise multilingual text representation for embedding an article."""

    title = (item.title or "").strip()
    snippet = (item.summary or item.content or "").strip()[:_MAX_EMBED_BODY_CHARS]
    if title and snippet and snippet != title:
        return f"{title}\n{snippet}"
    return title or snippet


class EmbeddingClient(ABC):
    """Async interface for vector embedding providers."""

    @abstractmethod
    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a sequence of texts and return one L2-normalized vector per input."""

    async def embed_text(self, text: str) -> list[float]:
        """Embed one text string."""

        vectors = await self.embed_texts([text])
        if not vectors:
            raise LLMServiceError("Embedding provider returned no vector")
        return vectors[0]

    async def aclose(self) -> None:
        """Close underlying network resources when present."""

        return None


class OpenAIEmbeddingClient(EmbeddingClient):
    """Async OpenAI-compatible embeddings client with batching and backoff retries."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: AsyncOpenAI | Any | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        batch_size: int | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_factor: float | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if client is None:
            resolved_key = api_key or (
                self.settings.embedding_api_key.get_secret_value()
                if self.settings.embedding_api_key is not None
                else None
            )
            if not resolved_key:
                raise LLMConfigurationError("EMBEDDING_API_KEY is not configured")
            client = AsyncOpenAI(
                api_key=resolved_key,
                base_url=base_url or self.settings.embedding_base_url,
                timeout=timeout or self.settings.embedding_timeout,
                max_retries=0,
            )
        self.client = client
        self.model = model or self.settings.embedding_model
        self.dimensions = dimensions if dimensions is not None else self.settings.embedding_dim
        requested_batch_size = batch_size if batch_size is not None else self.settings.embedding_batch_size
        self.timeout = timeout or self.settings.embedding_timeout
        self.max_retries = max_retries if max_retries is not None else self.settings.llm_max_retries
        self.backoff_factor = backoff_factor if backoff_factor is not None else self.settings.llm_backoff_factor
        if requested_batch_size <= 0 or self.max_retries < 0 or self.backoff_factor < 0 or self.timeout <= 0:
            raise ValueError("invalid embedding client configuration")
        self.batch_size = min(requested_batch_size, self._provider_max_batch_size(self.model))

    @staticmethod
    def _normalized_model_name(model_name: str) -> str:
        return model_name.strip().rsplit("/", 1)[-1].lower()

    @classmethod
    def _supports_dimensions_param(cls, model_name: str) -> bool:
        normalized = cls._normalized_model_name(model_name)
        return normalized.startswith(("text-embedding-3", "text-embedding-v3", "text-embedding-v4")) or (
            "qwen" in normalized and "embedding" in normalized
        )

    @classmethod
    def _provider_max_batch_size(cls, model_name: str) -> int:
        normalized = cls._normalized_model_name(model_name)
        if normalized.startswith(("text-embedding-v3", "text-embedding-v4")):
            return 10
        return 512

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        cleaned = [text.strip() or " " for text in texts]
        if not cleaned:
            return []
        results: list[list[float]] = []
        for offset in range(0, len(cleaned), self.batch_size):
            chunk = cleaned[offset : offset + self.batch_size]
            results.extend(await self._embed_batch(chunk))
        return results

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        kwargs: dict[str, Any] = {"model": self.model, "input": batch}
        if self.dimensions and self._supports_dimensions_param(self.model):
            kwargs["dimensions"] = self.dimensions
        for attempt in range(self.max_retries + 1):
            try:
                response = await self.client.embeddings.create(**kwargs)
                data = sorted(getattr(response, "data", []) or [], key=lambda row: int(getattr(row, "index", 0)))
                if len(data) != len(batch):
                    raise LLMServiceError("Embedding provider returned mismatched vector count")
                return [normalize_vector(getattr(row, "embedding", [])) for row in data]
            except APITimeoutError as exc:
                if attempt >= self.max_retries:
                    raise LLMTimeoutError("Embedding request timed out") from exc
                await self._backoff(attempt)
            except RateLimitError as exc:
                if attempt >= self.max_retries:
                    raise LLMRateLimitError("Embedding rate limit exceeded") from exc
                await self._backoff(attempt)
            except (InternalServerError, APIConnectionError) as exc:
                if attempt >= self.max_retries:
                    raise LLMServiceError("Embedding upstream service unavailable") from exc
                await self._backoff(attempt)
            except APIStatusError as exc:
                status = getattr(exc, "status_code", None)
                if status == 429:
                    if attempt >= self.max_retries:
                        raise LLMRateLimitError("Embedding rate limit exceeded") from exc
                    await self._backoff(attempt)
                    continue
                if isinstance(status, int) and status >= 500 and attempt < self.max_retries:
                    await self._backoff(attempt)
                    continue
                raise LLMServiceError(f"Embedding API request failed with status {status}") from exc
            except LLMServiceError:
                raise
            except Exception as exc:
                logger.error("Unexpected embedding client failure type=%s", type(exc).__name__)
                raise LLMServiceError("Embedding request failed") from exc
        raise LLMServiceError("Embedding request failed after retries")

    async def _backoff(self, attempt: int) -> None:
        delay = self.backoff_factor * (2**attempt)
        if delay:
            await asyncio.sleep(delay)

    async def aclose(self) -> None:
        close = getattr(self.client, "close", None)
        if close is not None:
            result = close()
            if hasattr(result, "__await__"):
                await result


async def embed_missing_news_items(
    items: Sequence[NewsItem],
    embedding_client: EmbeddingClient | None,
) -> int:
    """Populate missing ``embedding`` fields on articles in place; tolerate provider errors."""

    if embedding_client is None:
        return 0
    missing = [item for item in items if not item.embedding]
    if not missing:
        return 0
    texts = [build_article_embedding_text(item) for item in missing]
    try:
        vectors = await embedding_client.embed_texts(texts)
    except Exception:
        logger.exception("Failed to compute embeddings for %d news items; falling back to lexical mode", len(missing))
        return 0
    for item, vector in zip(missing, vectors, strict=True):
        item.embedding = vector
    return len(missing)


__all__ = [
    "EmbeddingClient",
    "OpenAIEmbeddingClient",
    "build_article_embedding_text",
    "embed_missing_news_items",
]
