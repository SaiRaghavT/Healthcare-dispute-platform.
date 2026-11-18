"""Shared LLM module for Payer Pre-IDR engine."""

from .llm_config import (
    LLMConfig,
    LLMConfigurationError,
    get_llm_config,
    resolve_openai_endpoint,
    validate_llm_config,
)
from .llm_schemas import (
    CommunicationImprovement,
    DocumentNarrativeAnalysis,
    EvidenceNarrativeInterpretation,
    ReconciliationExplanation,
    SimilarityExplanation,
    build_openai_response_format,
)
from .llm_provider import (
    BaseLLMProvider,
    HTTPLLMProvider,
    LLMProviderError,
    MockLLMProvider,
    OpenAIHTTPProvider,
    create_llm_provider,
)
from .llm_service import (
    SharedLLMService,
    get_shared_llm_service,
    set_shared_llm_service,
)
from .phi_redactor import (
    PHIRedactionSession,
    RedactionReport,
)

__all__ = [
    "LLMConfig",
    "LLMConfigurationError",
    "get_llm_config",
    "resolve_openai_endpoint",
    "validate_llm_config",
    "DocumentNarrativeAnalysis",
    "ReconciliationExplanation",
    "EvidenceNarrativeInterpretation",
    "CommunicationImprovement",
    "SimilarityExplanation",
    "build_openai_response_format",
    "BaseLLMProvider",
    "MockLLMProvider",
    "OpenAIHTTPProvider",
    "HTTPLLMProvider",
    "LLMProviderError",
    "create_llm_provider",
    "SharedLLMService",
    "get_shared_llm_service",
    "set_shared_llm_service",
    "PHIRedactionSession",
    "RedactionReport",
]
