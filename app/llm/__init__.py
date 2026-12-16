"""Provider-neutral LLM clients and validated news output schemas."""

from app.llm.client import (
    LLMClient,
    LLMConfigurationError,
    LLMError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMServiceError,
    LLMTimeoutError,
)
from app.llm.deepseek import DeepSeekClient
from app.llm.embedding import (
    EmbeddingClient,
    OpenAIEmbeddingClient,
    build_article_embedding_text,
    embed_missing_news_items,
)
from app.llm.schemas import (
    DigestTrendSummary,
    EventBriefing,
    LLMResponse,
    LLMToolCall,
    NewsClassification,
    NewsRanking,
    NewsRankingFactors,
    NewsSummary,
    NewsTranslation,
    TokenUsage,
)

__all__ = [
    "DeepSeekClient",
    "DigestTrendSummary",
    "EmbeddingClient",
    "EventBriefing",
    "LLMClient",
    "LLMConfigurationError",
    "LLMError",
    "LLMInvalidResponseError",
    "LLMRateLimitError",
    "LLMRefusalError",
    "LLMResponse",
    "LLMServiceError",
    "LLMTimeoutError",
    "LLMToolCall",
    "NewsClassification",
    "NewsRanking",
    "NewsRankingFactors",
    "NewsSummary",
    "NewsTranslation",
    "OpenAIEmbeddingClient",
    "TokenUsage",
    "build_article_embedding_text",
    "embed_missing_news_items",
]
