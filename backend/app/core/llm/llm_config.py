"""LLM configuration management for shared LLM provider."""

import os
from dataclasses import dataclass
from typing import Literal


LLMProviderType = Literal["mock", "openai", "anthropic", "gemini", "generic_http"]


@dataclass(frozen=True)
class LLMConfig:
    """Configurable LLM provider settings loaded strictly from environment variables."""

    enabled: bool = False
    provider: LLMProviderType = "mock"
    model: str = "mock-preidr-v1"
    api_key: str | None = None
    base_url: str | None = None
    timeout_seconds: float = 10.0
    max_retries: int = 2
    temperature: float = 0.0

    def __repr__(self) -> str:
        masked_key = "***" if self.api_key else None
        return (
            f"LLMConfig(enabled={self.enabled}, provider='{self.provider}', "
            f"model='{self.model}', api_key={masked_key}, "
            f"base_url='{self.base_url}', timeout_seconds={self.timeout_seconds}, "
            f"max_retries={self.max_retries}, temperature={self.temperature})"
        )


def get_llm_config() -> LLMConfig:
    """Read LLM configuration from environment variables only."""
    enabled_val = os.getenv("LLM_ENABLED", "false").strip().lower()
    enabled = enabled_val in ("1", "true", "yes", "on")

    provider_raw = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    valid_providers = {"mock", "openai", "anthropic", "gemini", "generic_http"}
    provider: LLMProviderType = provider_raw if provider_raw in valid_providers else "mock"

    model = os.getenv("LLM_MODEL", "mock-preidr-v1").strip() or "mock-preidr-v1"
    api_key = os.getenv("LLM_API_KEY", "").strip() or None
    base_url = os.getenv("LLM_BASE_URL", "").strip() or None

    try:
        timeout_seconds = max(1.0, min(60.0, float(os.getenv("LLM_TIMEOUT_SECONDS", "10.0"))))
    except (ValueError, TypeError):
        timeout_seconds = 10.0

    try:
        max_retries = max(0, min(5, int(os.getenv("LLM_MAX_RETRIES", "2"))))
    except (ValueError, TypeError):
        max_retries = 2

    try:
        temperature = max(0.0, min(1.0, float(os.getenv("LLM_TEMPERATURE", "0.0"))))
    except (ValueError, TypeError):
        temperature = 0.0

    return LLMConfig(
        enabled=enabled,
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        temperature=temperature,
    )
