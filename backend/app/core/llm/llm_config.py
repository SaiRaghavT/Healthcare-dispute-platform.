"""LLM configuration management and fail-closed validation for shared LLM provider.

Security & Compliance Notes:
- LLM_API_KEY must remain strictly separate from WORKFLOW_ENCRYPTION_KEY.
- LLM_BAA_APPROVED is a configuration safeguard only, NOT proof of an actual
  HIPAA Business Associate Agreement (BAA). Do not transmit real patient PHI
  until an approved healthcare data-processing arrangement and BAA are verified.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Literal
from urllib.parse import urlparse


LLMProviderType = Literal["mock", "openai", "anthropic", "gemini", "generic_http"]
LLMDataPolicy = Literal["SYNTHETIC_ONLY", "DEIDENTIFIED_ONLY", "PHI_WITH_VERIFIED_BAA"]

DEFAULT_OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"
_VALID_PROVIDERS = frozenset({"mock", "openai", "anthropic", "gemini", "generic_http"})
_IMPLEMENTED_PROVIDERS = frozenset({"mock", "openai"})
_VALID_DATA_POLICIES = frozenset(
    {"SYNTHETIC_ONLY", "DEIDENTIFIED_ONLY", "PHI_WITH_VERIFIED_BAA"}
)
_LOCAL_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LLMConfigurationError(ValueError):
    """Raised when enabled LLM configuration is invalid, incomplete, or unsafe."""


def _sanitize_base_url_for_repr(base_url: str | None) -> str | None:
    """Mask any embedded credentials, query strings, or fragments in a URL for safe repr."""
    if base_url is None:
        return None
    cleaned = base_url.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return "***"
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port is not None else ""
    auth_prefix = "***@" if (parsed.username is not None or parsed.password is not None) else ""
    query_suffix = "?***" if parsed.query else ""
    fragment_suffix = "#***" if parsed.fragment else ""
    return f"{parsed.scheme}://{auth_prefix}{host}{port}{parsed.path}{query_suffix}{fragment_suffix}"


@dataclass(frozen=True)
class LLMConfig:
    """Configurable LLM provider settings loaded strictly from environment variables."""

    enabled: bool = False
    provider: LLMProviderType = "mock"
    model: str = "mock-preidr-v1"
    api_key: str | None = None
    base_url: str | None = None
    openai_org_id: str | None = None
    openai_project_id: str | None = None
    timeout_seconds: float = 10.0
    max_retries: int = 2
    temperature: float = 0.0
    max_tokens: int = 1000
    data_policy: LLMDataPolicy = "SYNTHETIC_ONLY"
    # Configuration safeguard only; NOT proof of a verified legal BAA.
    baa_approved: bool = False
    raw_provider: str | None = None

    def __repr__(self) -> str:
        masked_key = "***" if self.api_key else None
        safe_url = _sanitize_base_url_for_repr(self.base_url)
        return (
            f"LLMConfig(enabled={self.enabled}, provider='{self.provider}', "
            f"model='{self.model}', api_key={masked_key}, "
            f"base_url='{safe_url}', timeout_seconds={self.timeout_seconds}, "
            f"max_retries={self.max_retries}, temperature={self.temperature}, "
            f"max_tokens={self.max_tokens}, data_policy='{self.data_policy}', "
            f"baa_approved={self.baa_approved})"
        )


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def resolve_openai_endpoint(base_url: str | None) -> str:
    """Resolve and normalize the OpenAI chat completions endpoint URL."""
    if not base_url or not base_url.strip():
        return DEFAULT_OPENAI_CHAT_COMPLETIONS_URL
    cleaned = base_url.strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/chat/completions"
    return cleaned


def validate_llm_config(
    config: LLMConfig,
    *,
    app_env: str | None = None,
    workflow_encryption_key: str | None = None,
) -> None:
    """Validate LLM configuration strictly when LLM mode is enabled.

    Never allows silent fallback to MockLLMProvider when a real provider is
    explicitly enabled with missing or invalid settings.
    """
    if not config.enabled:
        return

    raw_provider = (config.raw_provider or config.provider or "").strip().lower()
    if raw_provider not in _VALID_PROVIDERS:
        raise LLMConfigurationError(
            "Unsupported LLM_PROVIDER configuration. "
            "Valid Phase 1 providers are 'openai' and 'mock'."
        )

    if config.provider not in _IMPLEMENTED_PROVIDERS:
        raise LLMConfigurationError(
            "Selected LLM provider is not implemented in Phase 1. "
            "Use 'openai' for real LLM integration or 'mock' for local testing."
        )

    if config.data_policy == "PHI_WITH_VERIFIED_BAA" and not config.baa_approved:
        raise LLMConfigurationError(
            "LLM_DATA_POLICY=PHI_WITH_VERIFIED_BAA requires LLM_BAA_APPROVED=true. "
            "Note: LLM_BAA_APPROVED is a configuration safeguard only, not proof of an actual BAA."
        )

    if config.provider == "mock":
        return

    # --- Real OpenAI provider strict checks ---
    if not config.api_key or not config.api_key.strip():
        raise LLMConfigurationError(
            "LLM_API_KEY must be set when LLM_ENABLED=true and LLM_PROVIDER=openai. "
            "Silent fallback to MockLLMProvider is disabled."
        )

    encryption_key = (
        workflow_encryption_key
        if workflow_encryption_key is not None
        else os.getenv("WORKFLOW_ENCRYPTION_KEY", "")
    )
    if encryption_key and config.api_key.strip() == encryption_key.strip():
        raise LLMConfigurationError(
            "LLM_API_KEY must be separate from WORKFLOW_ENCRYPTION_KEY."
        )

    model = (config.model or "").strip()
    if not model or model.lower().startswith("mock"):
        raise LLMConfigurationError(
            "LLM_MODEL must specify a real OpenAI model name when LLM_PROVIDER=openai "
            "(mock model identifiers are not allowed)."
        )

    resolved_url = resolve_openai_endpoint(config.base_url)
    parsed = urlparse(resolved_url)
    env_name = (
        app_env if app_env is not None else os.getenv("APP_ENV", "development")
    ).strip().lower()

    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise LLMConfigurationError("LLM_BASE_URL must be a valid HTTP(S) URL.")

    if parsed.username is not None or parsed.password is not None:
        raise LLMConfigurationError(
            "LLM_BASE_URL must not contain embedded credentials."
        )

    is_loopback = (parsed.hostname or "").lower() in _LOCAL_LOOPBACK_HOSTS
    if parsed.scheme != "https" and (env_name == "production" or not is_loopback):
        raise LLMConfigurationError(
            "LLM_BASE_URL must use HTTPS for external endpoints."
        )

    if env_name == "production" and not config.baa_approved:
        raise LLMConfigurationError(
            "External OpenAI calls are blocked in production unless LLM_BAA_APPROVED=true "
            "is set after verifying an appropriate healthcare data-processing arrangement and BAA. "
            "Note: LLM_BAA_APPROVED is a configuration safeguard only, not proof of an actual BAA."
        )


def get_llm_config() -> LLMConfig:
    """Read LLM configuration from environment variables only."""
    enabled = _parse_bool_env("LLM_ENABLED", default=False)

    provider_raw = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    provider: LLMProviderType = (
        provider_raw if provider_raw in _VALID_PROVIDERS else "mock"  # type: ignore[assignment]
    )

    model = os.getenv("LLM_MODEL", "mock-preidr-v1").strip() or "mock-preidr-v1"
    api_key = os.getenv("LLM_API_KEY", "").strip() or None
    base_url = os.getenv("LLM_BASE_URL", "").strip() or None
    openai_org_id = os.getenv("LLM_OPENAI_ORG_ID", "").strip() or None
    openai_project_id = os.getenv("LLM_OPENAI_PROJECT_ID", "").strip() or None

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

    try:
        max_tokens = max(128, min(4096, int(os.getenv("LLM_MAX_TOKENS", "1000"))))
    except (ValueError, TypeError):
        max_tokens = 1000

    policy_raw = os.getenv("LLM_DATA_POLICY", "SYNTHETIC_ONLY").strip().upper()
    data_policy: LLMDataPolicy = (
        policy_raw if policy_raw in _VALID_DATA_POLICIES else "SYNTHETIC_ONLY"  # type: ignore[assignment]
    )
    baa_approved = _parse_bool_env("LLM_BAA_APPROVED", default=False)

    return LLMConfig(
        enabled=enabled,
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        openai_org_id=openai_org_id,
        openai_project_id=openai_project_id,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        temperature=temperature,
        max_tokens=max_tokens,
        data_policy=data_policy,
        baa_approved=baa_approved,
        raw_provider=provider_raw,
    )
