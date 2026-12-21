"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated runtime settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Personal News Agent"
    app_env: Literal["development", "testing", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    timezone: str = "Asia/Shanghai"
    api_prefix: str = "/api"
    database_url: str = "postgresql+asyncpg://news_agent:change-me@localhost:5432/news_agent"
    redis_url: str = "redis://localhost:6379/0"
    dedup_similarity_threshold: float = Field(default=0.78, ge=0.0, le=1.0)
    dedup_embedding_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    embedding_api_key: SecretStr | None = None
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = Field(default=1536, ge=64, le=4_096)
    embedding_timeout: float = Field(default=30.0, gt=0.0)
    embedding_batch_size: int = Field(default=64, ge=1, le=512)
    clustering_window_hours: int = Field(default=72, ge=1, le=720)
    clustering_vector_threshold: float = Field(default=0.84, ge=0.0, le=1.0)
    clustering_gray_zone_low: float = Field(default=0.76, ge=0.0, le=1.0)
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    deepseek_synthesis_model: str | None = None
    deepseek_synthesis_base_url: str | None = None
    deepseek_synthesis_api_key: SecretStr | None = None
    llm_timeout: float = Field(default=45.0, gt=0.0)
    synthesis_llm_timeout: float = Field(default=120.0, gt=0.0)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    llm_backoff_factor: float = Field(default=0.5, ge=0.0)
    enable_scheduler: bool = False
    digest_schedule_time: str = Field(default="08:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    digest_window_hours: int = Field(default=24, ge=1, le=168)
    news_collection_interval_minutes: int = Field(default=30, ge=5, le=1_440)
    news_collection_max_concurrency: int = Field(default=5, ge=1, le=100)
    news_clustering_batch_size: int = Field(default=500, ge=1, le=10_000)
    full_text_enabled: bool = True
    full_text_timeout: float = Field(default=10.0, gt=0.0)
    full_text_max_bytes: int = Field(default=2_097_152, ge=16_384, le=10_485_760)
    full_text_max_sources_per_event: int = Field(default=4, ge=1, le=10)
    message_channel: Literal["wechat", "wecom_group_bot"] = "wechat"
    wechat_gateway_endpoint: str | None = None
    wechat_gateway_token: SecretStr | None = None
    wechat_recipient: str | None = None
    wechat_webhook_token: SecretStr | None = None
    wechat_message_max_chars: int = Field(default=3500, ge=100, le=20_000)
    wechat_app_id: str | None = None
    wechat_app_secret: SecretStr | None = None
    wecom_group_bot_webhook: SecretStr | None = None
    wecom_message_type: Literal["text", "markdown"] = "markdown"
    wecom_message_max_chars: int = Field(default=3800, ge=100, le=20_000)
    wecom_timeout: float = Field(default=15.0, gt=0.0)
    wecom_max_retries: int = Field(default=3, ge=0, le=10)
    wecom_backoff_factor: float = Field(default=0.5, ge=0.0)
    admin_api_key: SecretStr | None = None
    require_auth_for_read: bool = True

    @field_validator(
        "embedding_api_key",
        "deepseek_api_key",
        "deepseek_synthesis_model",
        "deepseek_synthesis_base_url",
        "deepseek_synthesis_api_key",
        "wechat_gateway_endpoint",
        "wechat_gateway_token",
        "wechat_recipient",
        "wechat_webhook_token",
        "wechat_app_id",
        "wechat_app_secret",
        "wecom_group_bot_webhook",
        "admin_api_key",
        mode="before",
    )
    @classmethod
    def _empty_string_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, SecretStr) and not value.get_secret_value().strip():
            return None
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one cached, validated settings instance per process."""

    return Settings()
