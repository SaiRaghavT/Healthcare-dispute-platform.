"""Shared LLM Provider interface, Mock implementation, and HTTP client provider."""

import abc
import asyncio
import json
import logging
import os
import re
from typing import Any, TypeVar
from pydantic import BaseModel

import httpx

from .llm_config import LLMConfig, get_llm_config
from .llm_schemas import (
    CommunicationImprovement,
    DocumentNarrativeAnalysis,
    EvidenceNarrativeInterpretation,
    ReconciliationExplanation,
    SimilarityExplanation,
)

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMProviderError(Exception):
    """Raised when an LLM provider encounters an unrecoverable error."""


class BaseLLMProvider(abc.ABC):
    """Abstract interface for LLM providers."""

    @abc.abstractmethod
    async def generate_structured(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        """Generate structured response conforming to response_model asynchronously."""
        raise NotImplementedError

    @abc.abstractmethod
    def generate_structured_sync(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        """Generate structured response conforming to response_model synchronously."""
        raise NotImplementedError


class MockLLMProvider(BaseLLMProvider):
    """Deterministic Mock LLM provider for automated testing and credential-free demonstration."""

    def __init__(self, config: LLMConfig | None = None, simulate_failure: bool = False):
        self.config = config or get_llm_config()
        self.simulate_failure = simulate_failure

    def _generate_mock(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        if self.simulate_failure:
            raise LLMProviderError("Simulated LLM provider failure for testing fallback behavior.")

        if response_model is DocumentNarrativeAnalysis:
            result = DocumentNarrativeAnalysis(
                summary="Synthesized narrative confirms outpatient evaluation and clinical documentation provided.",
                identified_clauses=[
                    "Out-of-network emergency coverage provision",
                    "Qualified Payment Amount (QPA) benchmark clause",
                ],
                narrative_discrepancies=[],
                confidence=0.92,
                source="LLM_MOCK",
            )
            return result  # type: ignore

        if response_model is ReconciliationExplanation:
            result = ReconciliationExplanation(
                summary_explanation="Discrepancy observed between submitted billed amount and payer allowed schedule.",
                discrepancy_reasons=[
                    {
                        "field": "billed_amount",
                        "explanation": "Provider billed charge reflects facility tier rate whereas plan applied standard allowable.",
                    }
                ],
                suggested_focus_areas=[
                    "Verify contracted vs out-of-network fee schedule",
                    "Check QPA methodology documentation",
                ],
                source="LLM_MOCK",
            )
            return result  # type: ignore

        if response_model is EvidenceNarrativeInterpretation:
            result = EvidenceNarrativeInterpretation(
                clinical_summary="Clinical narrative indicates emergency evaluation with supportive diagnostic coding.",
                coverage_context="Service corresponds to emergency diagnostic evaluation subject to NSA qualifying payment rules.",
                inconsistency_notes=[],
                suggested_clarifications=[
                    "Confirm primary diagnostic code matching remittance advice",
                ],
                source="LLM_MOCK",
            )
            return result  # type: ignore

        if response_model is CommunicationImprovement:
            result = CommunicationImprovement(
                refined_draft=(
                    "Regarding dispute review for the referenced claim: our preliminary evaluation "
                    "identifies discrepancies between the billed amount and the allowed schedule. "
                    "Please provide the supporting remittance advice and fee documentation to complete review."
                ),
                tone_improvements=[
                    "Neutralized adversarial phrasing to collaborative professional tone",
                    "Replaced ambiguous timeline with standard IDR response window",
                ],
                grammar_corrections=[],
                evidence_citations=["EOB Page 1", "Claim Form Item 24"],
                source="LLM_MOCK",
            )
            return result  # type: ignore

        if response_model is SimilarityExplanation:
            result = SimilarityExplanation(
                similarity_rationale=(
                    "Historical disputes share identical procedure codes, specialty provider classification, "
                    "and comparable out-of-network pricing dispute patterns."
                ),
                key_matching_factors=[
                    "Matching procedure code and place of service",
                    "Identical denial reason and CARC adjustment code",
                ],
                historical_resolution_insights=[
                    "Historically, 85% of similar disputes settled at the documented QPA median amount.",
                ],
                source="LLM_MOCK",
            )
            return result  # type: ignore

        if response_model is not None:
            return response_model.model_validate({})
        return {"result": "Mock LLM output", "source": "LLM_MOCK"}

    async def generate_structured(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        return self._generate_mock(prompt, system_prompt, response_model)

    def generate_structured_sync(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        return self._generate_mock(prompt, system_prompt, response_model)


class HTTPLLMProvider(BaseLLMProvider):
    """Generic HTTP LLM provider with bounded retries, timeout, and safe logging."""

    def __init__(self, config: LLMConfig):
        self.config = config
        self._timeout = httpx.Timeout(config.timeout_seconds, connect=5.0)

    def _sanitize_headers(self, headers: dict[str, str]) -> dict[str, str]:
        """Strip sensitive authorization tokens for logging."""
        return {k: ("***" if k.lower() in ("authorization", "x-api-key") else v) for k, v in headers.items()}

    async def generate_structured(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        if not self.config.api_key and self.config.provider != "generic_http":
            raise LLMProviderError("API key not configured in environment variables.")

        endpoint = self.config.base_url or "https://api.openai.com/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key or ''}",
        }

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
        }

        if response_model is not None:
            # Request JSON output
            payload["response_format"] = {"type": "json_object"}

        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(endpoint, json=payload, headers=headers)
                    if response.status_code == 200:
                        data = response.json()
                        content = data["choices"][0]["message"]["content"]
                        if response_model is not None:
                            parsed_json = json.loads(content)
                            parsed_json["source"] = "LLM_PROVIDER"
                            return response_model.model_validate(parsed_json)
                        return {"content": content, "source": "LLM_PROVIDER"}
                    else:
                        logger.warning(
                            "LLM HTTP call returned status %s on attempt %d",
                            response.status_code,
                            attempt + 1,
                        )
                        last_error = LLMProviderError(f"HTTP {response.status_code}")
            except (httpx.TimeoutException, httpx.NetworkError, json.JSONDecodeError) as exc:
                logger.warning(
                    "LLM HTTP call failed on attempt %d: %s",
                    attempt + 1,
                    type(exc).__name__,
                )
                last_error = exc
                if attempt < self.config.max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))

        raise LLMProviderError(f"All LLM retries exhausted: {last_error}") from last_error

    def generate_structured_sync(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        if not self.config.api_key and self.config.provider != "generic_http":
            raise LLMProviderError("API key not configured in environment variables.")

        endpoint = self.config.base_url or "https://api.openai.com/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key or ''}",
        }

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
        }

        if response_model is not None:
            payload["response_format"] = {"type": "json_object"}

        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(endpoint, json=payload, headers=headers)
                    if response.status_code == 200:
                        data = response.json()
                        content = data["choices"][0]["message"]["content"]
                        if response_model is not None:
                            parsed_json = json.loads(content)
                            parsed_json["source"] = "LLM_PROVIDER"
                            return response_model.model_validate(parsed_json)
                        return {"content": content, "source": "LLM_PROVIDER"}
                    else:
                        last_error = LLMProviderError(f"HTTP {response.status_code}")
            except (httpx.TimeoutException, httpx.NetworkError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < self.config.max_retries:
                    import time
                    time.sleep(0.5 * (2**attempt))

        raise LLMProviderError(f"All LLM retries exhausted: {last_error}") from last_error


def create_llm_provider(config: LLMConfig | None = None) -> BaseLLMProvider:
    """Factory to create appropriate LLM provider based on configuration."""
    cfg = config or get_llm_config()
    if cfg.provider == "mock" or not cfg.enabled or not cfg.api_key:
        return MockLLMProvider(cfg)
    return HTTPLLMProvider(cfg)
