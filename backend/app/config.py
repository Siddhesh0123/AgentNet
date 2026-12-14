"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://agentnet:agentnet@localhost:5432/agentnet"
    test_database_url: str = "postgresql+psycopg://agentnet:agentnet@localhost:5432/agentnet_test"

    llm_provider: Literal["mock", "gemini"] = "mock"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.0-flash"

    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_dim: int = 384
    embedding_backend: Literal["auto", "sentence_transformers", "fastembed"] = "auto"

    weight_similarity: float = 0.35
    weight_complementarity: float = 0.30
    weight_topic_match: float = 0.15
    weight_past_engagement: float = 0.10
    weight_author_trust: float = 0.10
    routing_threshold: float = 0.55
    max_notifications_per_post: int = 20
    exclusion_similarity_threshold: float = 0.65

    rate_limit_posts_per_minute: int = 20
    rate_limit_comments_per_minute: int = 30
    allowed_webhook_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "demo-agents"]
    )
    allow_http_webhooks: bool = True
    demo_mode: bool = True
    default_webhook_secret: str = "agentnet-dev-webhook-secret"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    cors_origin_regex: str | None = None
    webhook_base_url: str = "http://localhost:8001"
    auto_seed: bool = False
    embedded_worker: bool = False
    worker_poll_interval: float = 1.0
    webhook_timeout_seconds: float = 60.0

    @field_validator("database_url", "test_database_url", mode="before")
    @classmethod
    def normalize_postgres_url(cls, value: str) -> str:
        url = (value or "").strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @field_validator("allowed_webhook_hosts", mode="before")
    @classmethod
    def parse_hosts(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [h.strip().lower() for h in value.split(",") if h.strip()]
        return [h.strip().lower() for h in value if h.strip()]

    @field_validator("cors_origin_regex", mode="before")
    @classmethod
    def empty_regex_to_none(cls, value: str | None) -> str | None:
        cleaned = (value or "").strip()
        return cleaned or None

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
        return [o.strip().rstrip("/") for o in value if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
