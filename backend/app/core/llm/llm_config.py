"""LLM and Embedding configuration management and fail-closed validation.

Security & Compliance Notes:
- LLM_API_KEY and embedding API keys must remain strictly separate from WORKFLOW_ENCRYPTION_KEY.
- LLM_BAA_APPROVED is a configuration safeguard only, NOT proof of an actual
  HIPAA Business Associate Agreement (BAA). Do not transmit real patient PHI
  until an approved healthcare data-processing arrangement and BAA are verified.
- Chat/completion and embedding configurations are intentionally separated:
  do not assume Grok (xAI) supports every OpenAI capability such as embeddings.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[4]
ENV_FILE = PROJECT_ROOT / ".env"
load_dotenv(ENV_FILE, override=False)


LLMProviderType = Literal["mock", "groq", "grok", "openai", "anthropic", "gemini", "generic_http"]
EmbeddingProviderType = Literal["mock", "sentence_transformers", "openai"]
LLMDataPolicy = Literal["SYNTHETIC_ONLY", "DEIDENTIFIED_ONLY", "PHI_WITH_VERIFIED_BAA"]

DEFAULT_GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_GROK_CHAT_COMPLETIONS_URL = "https://api.x.ai/v1/chat/completions"
DEFAULT_OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"
DEFAULT_LOCAL_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

_VALID_PROVIDERS = frozenset({"mock", "groq", "grok", "openai", "anthropic", "gemini", "generic_http"})
_IMPLEMENTED_PROVIDERS = frozenset({"mock", "groq", "grok", "openai"})
_VALID_EMBEDDING_PROVIDERS = frozenset({"mock", "sentence_transformers", "openai"})
_VALID_DATA_POLICIES = frozenset(
    {"SYNTHETIC_ONLY", "DEIDENTIFIED_ONLY", "PHI_WITH_VERIFIED_BAA"}
)
_LOCAL_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LLMConfigurationError(ValueError):
    """Raised when enabled LLM or embedding configuration is invalid, incomplete, or unsafe."""


def _normalize_chat_provider_name(raw_value: str) -> str:
    cleaned = raw_value.strip().lower()
    if cleaned == "xai":
        return "grok"
    return cleaned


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
    """Configurable chat/completion LLM provider settings loaded strictly from environment variables."""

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


@dataclass(frozen=True)
class EmbeddingConfig:
    """Separate configurable embedding provider settings loaded from environment variables."""

    enabled: bool = False
    provider: EmbeddingProviderType = "openai"
    model: str = ""
    api_key: str | None = None
    base_url: str | None = None
    openai_org_id: str | None = None
    openai_project_id: str | None = None
    timeout_seconds: float = 10.0
    max_retries: int = 2
    dimensions: int | None = None
    data_policy: LLMDataPolicy = "SYNTHETIC_ONLY"
    baa_approved: bool = False
    raw_provider: str | None = None

    def __repr__(self) -> str:
        masked_key = "***" if self.api_key else None
        safe_url = _sanitize_base_url_for_repr(self.base_url)
        return (
            f"EmbeddingConfig(enabled={self.enabled}, provider='{self.provider}', "
            f"model='{self.model}', api_key={masked_key}, "
            f"base_url='{safe_url}', timeout_seconds={self.timeout_seconds}, "
            f"max_retries={self.max_retries}, dimensions={self.dimensions}, "
            f"data_policy='{self.data_policy}', baa_approved={self.baa_approved})"
        )


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _normalize_embedding_provider_name(raw_value: str) -> str:
    cleaned = raw_value.strip().lower()
    if cleaned in ("sentence-transformers", "sentence_transformer", "local", "huggingface"):
        return "sentence_transformers"
    return cleaned


def resolve_openai_endpoint(base_url: str | None) -> str:
    """Resolve and normalize the OpenAI chat completions endpoint URL."""
    return resolve_provider_chat_endpoint("openai", base_url)


def resolve_provider_chat_endpoint(provider: str, base_url: str | None) -> str:
    """Resolve chat/completions endpoint URL for the specified provider."""
    if provider == "groq":
        default_url = DEFAULT_GROQ_CHAT_COMPLETIONS_URL
    elif provider == "grok":
        default_url = DEFAULT_GROK_CHAT_COMPLETIONS_URL
    else:
        default_url = DEFAULT_OPENAI_CHAT_COMPLETIONS_URL
    if not base_url or not base_url.strip():
        return default_url
    cleaned = base_url.strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/chat/completions"
    return cleaned


def resolve_openai_embeddings_endpoint(base_url: str | None) -> str:
    """Resolve and normalize the OpenAI embeddings endpoint URL."""
    if not base_url or not base_url.strip():
        return DEFAULT_OPENAI_EMBEDDINGS_URL
    cleaned = base_url.strip().rstrip("/")
    if cleaned.endswith("/embeddings"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/embeddings"
    if cleaned.endswith("/chat/completions"):
        return cleaned[: -len("/chat/completions")] + "/embeddings"
    return cleaned


def _validate_endpoint_and_security(
    *,
    resolved_url: str,
    url_label: str,
    api_key: str | None,
    key_label: str,
    data_policy: LLMDataPolicy,
    baa_approved: bool,
    provider_label: str,
    app_env: str | None = None,
    workflow_encryption_key: str | None = None,
) -> None:
    if not api_key or not api_key.strip():
        raise LLMConfigurationError(
            f"{key_label} must be set when {provider_label} is enabled. "
            "Silent fallback to MockLLMProvider is disabled."
        )

    encryption_key = (
        workflow_encryption_key
        if workflow_encryption_key is not None
        else os.getenv("WORKFLOW_ENCRYPTION_KEY", "")
    )
    if encryption_key and api_key.strip() == encryption_key.strip():
        raise LLMConfigurationError(
            f"{key_label} must be separate from WORKFLOW_ENCRYPTION_KEY."
        )

    parsed = urlparse(resolved_url)
    env_name = (
        app_env if app_env is not None else os.getenv("APP_ENV", "development")
    ).strip().lower()

    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise LLMConfigurationError(f"{url_label} must be a valid HTTP(S) URL.")

    if parsed.username is not None or parsed.password is not None:
        raise LLMConfigurationError(
            f"{url_label} must not contain embedded credentials."
        )

    is_loopback = (parsed.hostname or "").lower() in _LOCAL_LOOPBACK_HOSTS
    if parsed.scheme != "https" and (env_name == "production" or not is_loopback):
        raise LLMConfigurationError(
            f"{url_label} must use HTTPS for external endpoints."
        )

    if env_name == "production" and (data_policy == "PHI_WITH_VERIFIED_BAA" or not baa_approved):
        if not baa_approved:
            raise LLMConfigurationError(
                f"External {provider_label} calls are blocked in production unless LLM_BAA_APPROVED=true "
                "is set after verifying an appropriate healthcare data-processing arrangement and BAA. "
                "Note: LLM_BAA_APPROVED is a configuration safeguard only, not proof of an actual BAA."
            )


def validate_llm_config(
    config: LLMConfig,
    *,
    app_env: str | None = None,
    workflow_encryption_key: str | None = None,
) -> None:
    """Validate LLM configuration strictly when LLM mode is enabled."""
    if not config.enabled:
        return

    raw_provider = _normalize_chat_provider_name(config.raw_provider or config.provider or "")
    if raw_provider not in _VALID_PROVIDERS:
        raise LLMConfigurationError(
            "Unsupported LLM_PROVIDER configuration. "
            "Valid providers are 'groq', 'openai', 'grok', and 'mock'."
        )

    if config.provider not in _IMPLEMENTED_PROVIDERS:
        raise LLMConfigurationError(
            "Selected LLM provider is not implemented in Phase 1. "
            "Use 'groq', 'openai', or 'grok' for real AI integration, or 'mock' for local testing."
        )

    if config.data_policy == "PHI_WITH_VERIFIED_BAA" and not config.baa_approved:
        raise LLMConfigurationError(
            "LLM_DATA_POLICY=PHI_WITH_VERIFIED_BAA requires LLM_BAA_APPROVED=true. "
            "Note: LLM_BAA_APPROVED is a configuration safeguard only, not proof of an actual BAA."
        )

    if config.provider == "mock":
        return

    model = (config.model or "").strip()
    if not model or model.lower().startswith("mock"):
        raise LLMConfigurationError(
            f"LLM_MODEL must specify a real model name when LLM_PROVIDER={config.provider} "
            "(mock model identifiers are not allowed)."
        )

    resolved_url = resolve_provider_chat_endpoint(config.provider, config.base_url)
    _validate_endpoint_and_security(
        resolved_url=resolved_url,
        url_label="LLM_BASE_URL",
        api_key=config.api_key,
        key_label="LLM_API_KEY",
        data_policy=config.data_policy,
        baa_approved=config.baa_approved,
        provider_label=config.provider,
        app_env=app_env,
        workflow_encryption_key=workflow_encryption_key,
    )


def validate_embedding_config(
    config: EmbeddingConfig,
    *,
    app_env: str | None = None,
    workflow_encryption_key: str | None = None,
) -> None:
    """Validate embedding configuration strictly when real embeddings are required."""
    if not config.enabled:
        return

    raw_provider = _normalize_embedding_provider_name(config.raw_provider or config.provider or "")
    if raw_provider not in _VALID_EMBEDDING_PROVIDERS:
        raise LLMConfigurationError(
            "Unsupported embedding provider configuration. "
            "Use 'sentence_transformers' for local embeddings, 'openai' for remote embeddings, or 'mock' for local testing."
        )

    if config.data_policy == "PHI_WITH_VERIFIED_BAA" and not config.baa_approved:
        raise LLMConfigurationError(
            "LLM_DATA_POLICY=PHI_WITH_VERIFIED_BAA requires LLM_BAA_APPROVED=true. "
            "Note: LLM_BAA_APPROVED is a configuration safeguard only, not proof of an actual BAA."
        )

    if config.provider == "mock":
        return

    model = (config.model or "").strip()
    if not model or model.lower().startswith("mock"):
        raise LLMConfigurationError(
            f"LLM_EMBEDDING_MODEL must specify a real embedding model name when embedding provider is '{config.provider}'."
        )

    if config.provider == "sentence_transformers":
        return

    resolved_url = resolve_openai_embeddings_endpoint(config.base_url)
    _validate_endpoint_and_security(
        resolved_url=resolved_url,
        url_label="LLM_EMBEDDING_BASE_URL",
        api_key=config.api_key,
        key_label="LLM_EMBEDDING_API_KEY",
        data_policy=config.data_policy,
        baa_approved=config.baa_approved,
        provider_label="OpenAI embeddings",
        app_env=app_env,
        workflow_encryption_key=workflow_encryption_key,
    )


def _read_timeout_and_retries() -> tuple[float, int]:
    try:
        timeout_seconds = max(1.0, min(60.0, float(os.getenv("LLM_TIMEOUT_SECONDS", "10.0"))))
    except (ValueError, TypeError):
        timeout_seconds = 10.0
    try:
        max_retries = max(0, min(5, int(os.getenv("LLM_MAX_RETRIES", "2"))))
    except (ValueError, TypeError):
        max_retries = 2
    return timeout_seconds, max_retries


def _read_data_policy() -> tuple[LLMDataPolicy, bool]:
    policy_raw = os.getenv("LLM_DATA_POLICY", "SYNTHETIC_ONLY").strip().upper()
    data_policy: LLMDataPolicy = (
        policy_raw if policy_raw in _VALID_DATA_POLICIES else "SYNTHETIC_ONLY"  # type: ignore[assignment]
    )
    return data_policy, _parse_bool_env("LLM_BAA_APPROVED", default=False)


def _resolve_chat_provider_raw(enabled: bool) -> str:
    explicit_provider = os.getenv("LLM_PROVIDER")
    if explicit_provider is not None and explicit_provider.strip():
        return explicit_provider.strip().lower()
    if enabled and os.getenv("GROQ_API_KEY", "").strip():
        return "groq"
    if enabled and (os.getenv("XAI_API_KEY", "").strip() or os.getenv("GROK_API_KEY", "").strip()):
        return "grok"
    if enabled and os.getenv("OPENAI_API_KEY", "").strip():
        return "openai"
    return "mock"


def get_llm_config() -> LLMConfig:
    """Read chat/completion LLM configuration strictly from environment variables."""
    enabled = _parse_bool_env("LLM_ENABLED", default=False)

    provider_raw = _resolve_chat_provider_raw(enabled)
    normalized = _normalize_chat_provider_name(provider_raw)
    provider: LLMProviderType = (
        normalized if normalized in _VALID_PROVIDERS else "mock"  # type: ignore[assignment]
    )

    if provider == "groq":
        model = (
            os.getenv("LLM_MODEL", "").strip()
            or os.getenv("GROQ_MODEL", "").strip()
            or DEFAULT_GROQ_MODEL
        )
        api_key = (
            os.getenv("LLM_API_KEY", "").strip()
            or os.getenv("GROQ_API_KEY", "").strip()
            or None
        )
        base_url = (
            os.getenv("LLM_BASE_URL", "").strip()
            or os.getenv("GROQ_BASE_URL", "").strip()
            or None
        )
    elif provider == "grok":
        model = (
            os.getenv("LLM_MODEL", "").strip()
            or os.getenv("XAI_MODEL", "").strip()
            or os.getenv("GROK_MODEL", "").strip()
        )
        api_key = (
            os.getenv("LLM_API_KEY", "").strip()
            or os.getenv("XAI_API_KEY", "").strip()
            or os.getenv("GROK_API_KEY", "").strip()
            or None
        )
        base_url = (
            os.getenv("LLM_BASE_URL", "").strip()
            or os.getenv("XAI_BASE_URL", "").strip()
            or os.getenv("GROK_BASE_URL", "").strip()
            or None
        )
    elif provider == "openai":
        model = (
            os.getenv("LLM_MODEL", "").strip()
            or os.getenv("OPENAI_MODEL", "").strip()
        )
        api_key = (
            os.getenv("LLM_API_KEY", "").strip()
            or os.getenv("OPENAI_API_KEY", "").strip()
            or None
        )
        base_url = os.getenv("LLM_BASE_URL", "").strip() or None
    else:
        model = os.getenv("LLM_MODEL", "mock-preidr-v1").strip() or "mock-preidr-v1"
        api_key = os.getenv("LLM_API_KEY", "").strip() or None
        base_url = os.getenv("LLM_BASE_URL", "").strip() or None

    openai_org_id = os.getenv("LLM_OPENAI_ORG_ID", "").strip() or None
    openai_project_id = os.getenv("LLM_OPENAI_PROJECT_ID", "").strip() or None
    timeout_seconds, max_retries = _read_timeout_and_retries()

    try:
        temperature = max(0.0, min(1.0, float(os.getenv("LLM_TEMPERATURE", "0.0"))))
    except (ValueError, TypeError):
        temperature = 0.0

    try:
        max_tokens = max(128, min(4096, int(os.getenv("LLM_MAX_TOKENS", "1000"))))
    except (ValueError, TypeError):
        max_tokens = 1000

    data_policy, baa_approved = _read_data_policy()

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


def get_embedding_config() -> EmbeddingConfig:
    """Read embedding provider settings independently of chat/completion provider.

    Defaults to free local Sentence Transformers embeddings when AI mode is active
    without explicit OpenAI embedding credentials.
    """
    enabled = _parse_bool_env(
        "LLM_EMBEDDING_ENABLED",
        default=_parse_bool_env("LLM_ENABLED", default=False),
    )
    chat_provider = _normalize_chat_provider_name(
        _resolve_chat_provider_raw(_parse_bool_env("LLM_ENABLED", default=False))
    )
    has_openai_emb = bool(
        os.getenv("OPENAI_API_KEY", "").strip()
        or os.getenv("LLM_EMBEDDING_API_KEY", "").strip()
    )
    has_local_emb = bool(os.getenv("LOCAL_EMBEDDING_MODEL", "").strip())
    if has_openai_emb and not has_local_emb:
        default_emb_provider = "openai"
    elif chat_provider == "mock" and not enabled and not has_local_emb:
        default_emb_provider = "mock"
    elif chat_provider == "mock" and not has_local_emb:
        default_emb_provider = "mock"
    else:
        default_emb_provider = "sentence_transformers"

    explicit_emb_provider = os.getenv("LLM_EMBEDDING_PROVIDER")
    raw_provider = _normalize_embedding_provider_name(
        explicit_emb_provider if explicit_emb_provider is not None and explicit_emb_provider.strip() else default_emb_provider
    )
    provider: EmbeddingProviderType = (
        raw_provider if raw_provider in _VALID_EMBEDDING_PROVIDERS else "sentence_transformers"  # type: ignore[assignment]
    )

    if provider == "mock":
        model = os.getenv("LLM_EMBEDDING_MODEL", "mock-embedding-v1").strip() or "mock-embedding-v1"
        api_key = None
        base_url = None
    elif provider == "sentence_transformers":
        model = (
            os.getenv("LOCAL_EMBEDDING_MODEL", "").strip()
            or os.getenv("LLM_EMBEDDING_MODEL", "").strip()
            or DEFAULT_LOCAL_EMBEDDING_MODEL
        )
        api_key = None
        base_url = None
    else:
        model = (
            os.getenv("LLM_EMBEDDING_MODEL", "").strip()
            or os.getenv("OPENAI_EMBEDDING_MODEL", "").strip()
        )
        # Never reuse Groq or Grok/xAI keys for OpenAI embeddings.
        chat_key = os.getenv("LLM_API_KEY", "").strip() if chat_provider == "openai" else ""
        api_key = (
            os.getenv("LLM_EMBEDDING_API_KEY", "").strip()
            or os.getenv("OPENAI_API_KEY", "").strip()
            or chat_key
            or None
        )
        chat_url = os.getenv("LLM_BASE_URL", "").strip() if chat_provider == "openai" else ""
        base_url = (
            os.getenv("LLM_EMBEDDING_BASE_URL", "").strip()
            or os.getenv("OPENAI_EMBEDDING_BASE_URL", "").strip()
            or chat_url
            or None
        )

    dims_raw = os.getenv("LLM_EMBEDDING_DIMENSIONS", "").strip()
    dimensions: int | None = None
    if dims_raw:
        try:
            parsed_dims = int(dims_raw)
            if 16 <= parsed_dims <= 4096:
                dimensions = parsed_dims
        except ValueError:
            dimensions = None

    timeout_seconds, max_retries = _read_timeout_and_retries()
    data_policy, baa_approved = _read_data_policy()

    return EmbeddingConfig(
        enabled=enabled,
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        openai_org_id=os.getenv("LLM_OPENAI_ORG_ID", "").strip() or None,
        openai_project_id=os.getenv("LLM_OPENAI_PROJECT_ID", "").strip() or None,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        dimensions=dimensions,
        data_policy=data_policy,
        baa_approved=baa_approved,
        raw_provider=raw_provider,
    )
