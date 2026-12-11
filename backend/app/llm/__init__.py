"""LLM provider factory."""

from app.config import Settings, get_settings
from app.llm.base import LLMClient
from app.llm.gemini import GeminiLLMClient
from app.llm.mock import MockLLMClient


def get_llm_client(settings: Settings | None = None) -> LLMClient:
    """Return the configured LLM client (Gemini or deterministic Mock)."""
    cfg = settings or get_settings()
    if cfg.llm_provider == "gemini":
        return GeminiLLMClient(api_key=cfg.gemini_api_key or "", model_name=cfg.gemini_model)
    return MockLLMClient()
