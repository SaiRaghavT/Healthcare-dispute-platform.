"""Shared LLM Provider interface, Mock implementation, and hardened OpenAI HTTP provider."""

from __future__ import annotations

import abc
import asyncio
import json
import logging
import time
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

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

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_SERVER_MANAGED_FIELDS = frozenset(
    {
        "source",
        "llm_status",
        "ai_enrichment_available",
        "error_code",
        "error_message",
        "redaction_applied",
    }
)


class LLMProviderError(Exception):
    """Raised when an LLM provider encounters an error (never includes credentials or PHI)."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "LLM_ERROR",
        retryable: bool = False,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.http_status = http_status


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
    """Deterministic Mock LLM provider for explicit mock mode and automated testing."""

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
            raise LLMProviderError(
                "Simulated LLM provider failure for testing fallback behavior.",
                code="LLM_SIMULATED_ERROR",
                retryable=False,
            )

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
                llm_status="MOCK",
                ai_enrichment_available=True,
            )
            return result  # type: ignore[return-value]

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
                llm_status="MOCK",
                ai_enrichment_available=True,
            )
            return result  # type: ignore[return-value]

        if response_model is EvidenceNarrativeInterpretation:
            result = EvidenceNarrativeInterpretation(
                clinical_summary="Clinical narrative indicates emergency evaluation with supportive diagnostic coding.",
                coverage_context="Service corresponds to emergency diagnostic evaluation subject to NSA qualifying payment rules.",
                inconsistency_notes=[],
                suggested_clarifications=[
                    "Confirm primary diagnostic code matching remittance advice",
                ],
                source="LLM_MOCK",
                llm_status="MOCK",
                ai_enrichment_available=True,
            )
            return result  # type: ignore[return-value]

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
                llm_status="MOCK",
                ai_enrichment_available=True,
            )
            return result  # type: ignore[return-value]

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
                llm_status="MOCK",
                ai_enrichment_available=True,
            )
            return result  # type: ignore[return-value]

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


def _retry_delay_seconds(attempt: int, retry_after_header: str | None = None) -> float:
    base_delay = min(5.0, 0.5 * (2**attempt))
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if parsed >= 0:
                return min(5.0, parsed)
        except ValueError:
            pass
    return base_delay


class OpenAIHTTPProvider(BaseLLMProvider):
    """Hardened OpenAI Chat Completions provider with structured outputs, auth, and bounded retries."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        sync_transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        validate_llm_config(config)
        self.config = config
        self._endpoint = resolve_openai_endpoint(config.base_url)
        self._timeout = httpx.Timeout(config.timeout_seconds, connect=min(5.0, config.timeout_seconds))
        self._sync_transport = sync_transport
        self._async_transport = async_transport

    def _sanitize_headers(self, headers: dict[str, str]) -> dict[str, str]:
        """Strip sensitive authorization tokens for logging."""
        return {
            k: ("***" if k.lower() in ("authorization", "x-api-key", "api-key") else v)
            for k, v in headers.items()
        }

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key or ''}",
        }
        if self.config.openai_org_id:
            headers["OpenAI-Organization"] = self.config.openai_org_id
        if self.config.openai_project_id:
            headers["OpenAI-Project"] = self.config.openai_project_id
        return headers

    def _build_payload(
        self,
        prompt: str,
        system_prompt: str | None,
        response_model: type[T] | None,
    ) -> dict[str, Any]:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        response_format = build_openai_response_format(response_model)
        if response_format is not None:
            payload["response_format"] = response_format
        return payload

    def _classify_http_status(self, status_code: int) -> LLMProviderError:
        if 300 <= status_code < 400:
            return LLMProviderError(
                f"OpenAI request redirect blocked (HTTP {status_code}).",
                code="LLM_REDIRECT_BLOCKED",
                retryable=False,
                http_status=status_code,
            )
        if status_code in (401, 403):
            return LLMProviderError(
                f"OpenAI authentication or authorization failed (HTTP {status_code}).",
                code="LLM_AUTH_ERROR",
                retryable=False,
                http_status=status_code,
            )
        if status_code == 429:
            return LLMProviderError(
                "OpenAI rate limit exceeded (HTTP 429).",
                code="LLM_RATE_LIMITED",
                retryable=True,
                http_status=status_code,
            )
        if 400 <= status_code < 500:
            return LLMProviderError(
                f"OpenAI rejected the request (HTTP {status_code}).",
                code="LLM_BAD_REQUEST",
                retryable=False,
                http_status=status_code,
            )
        return LLMProviderError(
            f"OpenAI upstream service error (HTTP {status_code}).",
            code="LLM_UPSTREAM_ERROR",
            retryable=True,
            http_status=status_code,
        )

    def _parse_response(
        self,
        response: httpx.Response,
        response_model: type[T] | None,
    ) -> T | dict[str, Any]:
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise LLMProviderError(
                "OpenAI returned non-JSON response payload.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            ) from exc

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMProviderError(
                "OpenAI response did not include a valid choices array.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            )

        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMProviderError(
                "OpenAI response choice did not include a message object.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            )

        refusal = message.get("refusal")
        if refusal:
            raise LLMProviderError(
                "OpenAI model refused the structured output request.",
                code="LLM_REFUSAL",
                retryable=False,
                http_status=response.status_code,
            )

        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMProviderError(
                "OpenAI response message content was empty.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            )

        if response_model is None:
            return {"content": content, "source": "LLM_PROVIDER"}

        try:
            parsed_json = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMProviderError(
                "OpenAI structured content was not valid JSON.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            ) from exc

        if not isinstance(parsed_json, dict):
            raise LLMProviderError(
                "OpenAI structured content must be a JSON object.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            )

        cleaned = {
            key: value
            for key, value in parsed_json.items()
            if key not in _SERVER_MANAGED_FIELDS
        }
        cleaned.update(
            {
                "source": "LLM_PROVIDER",
                "llm_status": "SUCCEEDED",
                "ai_enrichment_available": True,
                "error_code": None,
                "error_message": None,
            }
        )
        try:
            return response_model.model_validate(cleaned)
        except ValidationError as exc:
            raise LLMProviderError(
                "OpenAI structured output failed Pydantic schema validation.",
                code="LLM_SCHEMA_ERROR",
                retryable=False,
                http_status=response.status_code,
            ) from exc

    async def generate_structured(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        headers = self._build_headers()
        payload = self._build_payload(prompt, system_prompt, response_model)
        last_error: LLMProviderError | None = None

        for attempt in range(self.config.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    follow_redirects=False,
                    transport=self._async_transport,
                ) as client:
                    response = await client.post(self._endpoint, json=payload, headers=headers)

                if response.status_code == 200:
                    return self._parse_response(response, response_model)

                error = self._classify_http_status(response.status_code)
                logger.warning(
                    "OpenAI HTTP call failed provider=%s model=%s status=%s code=%s attempt=%d",
                    self.config.provider,
                    self.config.model,
                    response.status_code,
                    error.code,
                    attempt + 1,
                )
                last_error = error
                if not error.retryable:
                    raise error
                if attempt < self.config.max_retries:
                    await asyncio.sleep(
                        _retry_delay_seconds(attempt, response.headers.get("Retry-After"))
                    )
            except LLMProviderError:
                raise
            except httpx.TimeoutException as exc:
                logger.warning(
                    "OpenAI HTTP call timed out provider=%s model=%s attempt=%d",
                    self.config.provider,
                    self.config.model,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    "OpenAI request timed out.",
                    code="LLM_TIMEOUT",
                    retryable=True,
                )
                if attempt < self.config.max_retries:
                    await asyncio.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc
            except httpx.HTTPError as exc:
                logger.warning(
                    "OpenAI HTTP transport error provider=%s model=%s error_type=%s attempt=%d",
                    self.config.provider,
                    self.config.model,
                    type(exc).__name__,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    "OpenAI network or transport error occurred.",
                    code="LLM_NETWORK_ERROR",
                    retryable=True,
                )
                if attempt < self.config.max_retries:
                    await asyncio.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc

        assert last_error is not None
        raise last_error

    def generate_structured_sync(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        headers = self._build_headers()
        payload = self._build_payload(prompt, system_prompt, response_model)
        last_error: LLMProviderError | None = None

        for attempt in range(self.config.max_retries + 1):
            try:
                with httpx.Client(
                    timeout=self._timeout,
                    follow_redirects=False,
                    transport=self._sync_transport,
                ) as client:
                    response = client.post(self._endpoint, json=payload, headers=headers)

                if response.status_code == 200:
                    return self._parse_response(response, response_model)

                error = self._classify_http_status(response.status_code)
                logger.warning(
                    "OpenAI HTTP call failed provider=%s model=%s status=%s code=%s attempt=%d",
                    self.config.provider,
                    self.config.model,
                    response.status_code,
                    error.code,
                    attempt + 1,
                )
                last_error = error
                if not error.retryable:
                    raise error
                if attempt < self.config.max_retries:
                    time.sleep(
                        _retry_delay_seconds(attempt, response.headers.get("Retry-After"))
                    )
            except LLMProviderError:
                raise
            except httpx.TimeoutException as exc:
                logger.warning(
                    "OpenAI HTTP call timed out provider=%s model=%s attempt=%d",
                    self.config.provider,
                    self.config.model,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    "OpenAI request timed out.",
                    code="LLM_TIMEOUT",
                    retryable=True,
                )
                if attempt < self.config.max_retries:
                    time.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc
            except httpx.HTTPError as exc:
                logger.warning(
                    "OpenAI HTTP transport error provider=%s model=%s error_type=%s attempt=%d",
                    self.config.provider,
                    self.config.model,
                    type(exc).__name__,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    "OpenAI network or transport error occurred.",
                    code="LLM_NETWORK_ERROR",
                    retryable=True,
                )
                if attempt < self.config.max_retries:
                    time.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc

        assert last_error is not None
        raise last_error


# Backward-compatible alias
HTTPLLMProvider = OpenAIHTTPProvider


def create_llm_provider(config: LLMConfig | None = None) -> BaseLLMProvider:
    """Factory to create configured LLM provider without silent mock fallback in real mode."""
    cfg = config or get_llm_config()
    if not cfg.enabled:
        return MockLLMProvider(cfg)
    validate_llm_config(cfg)
    if cfg.provider == "mock":
        return MockLLMProvider(cfg)
    return OpenAIHTTPProvider(cfg)
