"""Shared LLM module for Payer Pre-IDR engine."""

from .llm_config import LLMConfig, get_llm_config
from .llm_schemas import (
    CommunicationImprovement,
    DocumentNarrativeAnalysis,
    EvidenceNarrativeInterpretation,
    ReconciliationExplanation,
    SimilarityExplanation,
)
from .llm_provider import (
    BaseLLMProvider,
    HTTPLLMProvider,
    LLMProviderError,
    MockLLMProvider,
    create_llm_provider,
)
from .llm_service import (
    SharedLLMService,
    get_shared_llm_service,
    set_shared_llm_service,
)

__all__ = [
    "LLMConfig",
    "get_llm_config",
    "DocumentNarrativeAnalysis",
    "ReconciliationExplanation",
    "EvidenceNarrativeInterpretation",
    "CommunicationImprovement",
    "SimilarityExplanation",
    "BaseLLMProvider",
    "MockLLMProvider",
    "HTTPLLMProvider",
    "LLMProviderError",
    "create_llm_provider",
    "SharedLLMService",
    "get_shared_llm_service",
    "set_shared_llm_service",
]
