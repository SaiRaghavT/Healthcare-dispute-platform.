"""Shared AI Provider interfaces: OpenAI, Grok (xAI), Mock, and separate Embeddings."""

from __future__ import annotations

import abc
import asyncio
import hashlib
import json
import logging
import math
import re
import threading
import time
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .llm_config import (
    EmbeddingConfig,
    LLMConfig,
    get_embedding_config,
    get_llm_config,
    resolve_openai_embeddings_endpoint,
    resolve_provider_chat_endpoint,
    validate_embedding_config,
    validate_llm_config,
)
from .llm_schemas import (
    AICommunicationDimensionScore,
    AICommunicationEvaluationResult,
    AICommunicationIssue,
    AIDocumentClassificationResult,
    AIDocumentExtractionResult,
    AIExtractedFieldItem,
    CommunicationImprovement,
    DocumentNarrativeAnalysis,
    EmbeddingBatchResult,
    EvidenceNarrativeInterpretation,
    ReconciliationExplanation,
    SimilarityExplanation,
    build_openai_response_format,
    get_schema_instruction,
)

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_SERVER_MANAGED_FIELDS = frozenset(
    {
        "source",
        "llm_status",
        "provider",
        "model",
        "latency_ms",
        "ai_enrichment_available",
        "error_code",
        "error_message",
        "redaction_applied",
        "human_review_required",
    }
)


class LLMProviderError(Exception):
    """Raised when an LLM or embedding provider encounters an error (never includes credentials or PHI)."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "LLM_ERROR",
        retryable: bool = False,
        http_status: int | None = None,
        provider: str | None = None,
        model: str | None = None,
        latency_ms: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.http_status = http_status
        self.provider = provider
        self.model = model
        self.latency_ms = latency_ms


class BaseLLMProvider(abc.ABC):
    """Abstract interface for chat/completion LLM providers."""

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


class BaseEmbeddingProvider(abc.ABC):
    """Separate interface dedicated strictly to text embedding generation."""

    @abc.abstractmethod
    async def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        """Generate embedding vectors for texts asynchronously."""
        raise NotImplementedError

    @abc.abstractmethod
    def embed_texts_sync(self, texts: list[str]) -> EmbeddingBatchResult:
        """Generate embedding vectors for texts synchronously."""
        raise NotImplementedError


class MockLLMProvider(BaseLLMProvider):
    """Deterministic Mock LLM provider strictly for explicit mock mode and automated testing."""

    def __init__(self, config: LLMConfig | None = None, simulate_failure: bool = False):
        self.config = config or get_llm_config()
        self.simulate_failure = simulate_failure

    def _generate_mock(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        started = time.monotonic()
        if self.simulate_failure:
            raise LLMProviderError(
                "Simulated LLM provider failure for testing fallback behavior.",
                code="LLM_SIMULATED_ERROR",
                retryable=False,
                provider=self.config.provider,
                model=self.config.model,
                latency_ms=round((time.monotonic() - started) * 1000, 2),
            )

        latency_ms = round((time.monotonic() - started) * 1000, 2)
        meta = {
            "source": "LLM_MOCK",
            "llm_status": "MOCK",
            "provider": self.config.provider,
            "model": self.config.model,
            "latency_ms": latency_ms,
            "ai_enrichment_available": True,
        }

        if response_model is AIDocumentClassificationResult:
            match = re.search(
                r"<untrusted_document>\s*(.*?)\s*</untrusted_document>",
                prompt,
                flags=re.DOTALL | re.IGNORECASE,
            )
            lowered = (match.group(1) if match else prompt).lower()
            doc_type = "EOB"
            if "electronic remittance advice" in lowered or "835" in lowered:
                doc_type = "ERA"
            elif "explanation of benefits" in lowered or "allowed amount" in lowered:
                doc_type = "EOB"
            elif "claim form" in lowered or "cms-1500" in lowered or "ub-04" in lowered:
                doc_type = "CLAIM_FORM"
            elif "medical record" in lowered or "discharge" in lowered:
                doc_type = "MEDICAL_RECORD"
            elif "clinical notes" in lowered or "soap note" in lowered or "assessment and plan" in lowered:
                doc_type = "CLINICAL_NOTES"
            elif "appeal" in lowered or "reconsideration" in lowered:
                doc_type = "APPEAL_LETTER"
            else:
                doc_type = "UNKNOWN"
            conf = 0.25 if doc_type == "UNKNOWN" else 0.94
            return AIDocumentClassificationResult(  # type: ignore[return-value]
                document_type=doc_type,
                confidence=conf,
                rationale=f"Mock AI classified document as {doc_type}.",
                key_indicators=[doc_type],
                **meta,
            )

        if response_model is AIDocumentExtractionResult:
            return AIDocumentExtractionResult(  # type: ignore[return-value]
                extracted_fields=[],
                uncertainties=[],
                overall_confidence=0.90,
                **meta,
            )

        if response_model is DocumentNarrativeAnalysis:
            return DocumentNarrativeAnalysis(  # type: ignore[return-value]
                summary="Synthesized narrative confirms outpatient evaluation and clinical documentation provided.",
                identified_clauses=[
                    "Out-of-network emergency coverage provision",
                    "Qualified Payment Amount (QPA) benchmark clause",
                ],
                narrative_discrepancies=[],
                confidence=0.92,
                **meta,
            )

        if response_model is ReconciliationExplanation:
            return ReconciliationExplanation(  # type: ignore[return-value]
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
                **meta,
            )

        if response_model is EvidenceNarrativeInterpretation:
            return EvidenceNarrativeInterpretation(  # type: ignore[return-value]
                clinical_summary="Clinical narrative indicates emergency evaluation with supportive diagnostic coding.",
                coverage_context="Service corresponds to emergency diagnostic evaluation subject to NSA qualifying payment rules.",
                inconsistency_notes=[],
                suggested_clarifications=[
                    "Confirm primary diagnostic code matching remittance advice",
                ],
                **meta,
            )

        if response_model is AICommunicationEvaluationResult:
            return AICommunicationEvaluationResult(  # type: ignore[return-value]
                quality_score=84.0,
                dimensions=[
                    AICommunicationDimensionScore(
                        dimension="clarity_readability",
                        score=86.0,
                        explanation="Structured sentences communicate the dispute review request clearly.",
                    ),
                    AICommunicationDimensionScore(
                        dimension="professional_tone",
                        score=85.0,
                        explanation="Tone is objective and suitable for formal payer-provider communication.",
                    ),
                    AICommunicationDimensionScore(
                        dimension="relevance_to_dispute",
                        score=88.0,
                        explanation="Directly addresses the disputed claim and payment items.",
                    ),
                    AICommunicationDimensionScore(
                        dimension="completeness",
                        score=80.0,
                        explanation="Includes key dispute elements pending reviewer verification.",
                    ),
                    AICommunicationDimensionScore(
                        dimension="consistency_with_dispute",
                        score=81.0,
                        explanation="Consistent with supplied reconciliation and validation context.",
                    ),
                ],
                tone_assessment="PROFESSIONAL",
                identified_issues=[],
                ambiguous_or_contradictory_statements=[],
                suggested_improvements=[
                    "Confirm exact response timeframe and supporting attachments before authorized dispatch."
                ],
                explanation="Mock AI evaluation completed across five communication quality dimensions; human approval required.",
                refined_draft=None,
                **meta,
            )

        if response_model is CommunicationImprovement:
            return CommunicationImprovement(  # type: ignore[return-value]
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
                **meta,
            )

        if response_model is SimilarityExplanation:
            return SimilarityExplanation(  # type: ignore[return-value]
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
                **meta,
            )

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


class MockEmbeddingProvider(BaseEmbeddingProvider):
    """Deterministic unit-test embedding provider (hashed token bag, never used in production without explicit config)."""

    def __init__(self, config: EmbeddingConfig | None = None, simulate_failure: bool = False):
        self.config = config or EmbeddingConfig(
            enabled=True,
            provider="mock",
            model="mock-embedding-v1",
            dimensions=64,
        )
        self.simulate_failure = simulate_failure

    def _embed_one(self, text: str, dims: int) -> list[float]:
        vec = [0.0] * dims
        tokens = [tok for tok in text.lower().split() if tok]
        if not tokens:
            vec[0] = 1.0
            return vec
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % dims
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [round(v / norm, 8) for v in vec]

    def _generate_mock_batch(self, texts: list[str]) -> EmbeddingBatchResult:
        started = time.monotonic()
        if self.simulate_failure:
            raise LLMProviderError(
                "Simulated embedding provider failure.",
                code="LLM_SIMULATED_ERROR",
                retryable=False,
                provider=self.config.provider,
                model=self.config.model,
                latency_ms=round((time.monotonic() - started) * 1000, 2),
            )
        dims = self.config.dimensions or 64
        vectors = [self._embed_one(text, dims) for text in texts]
        return EmbeddingBatchResult(
            embeddings=vectors,
            dimensions=dims,
            provider=self.config.provider,
            model=self.config.model,
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            source="EMBEDDING_MOCK",
            status="MOCK",
        )

    async def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        return self._generate_mock_batch(texts)

    def embed_texts_sync(self, texts: list[str]) -> EmbeddingBatchResult:
        return self._generate_mock_batch(texts)


def _parse_rate_limit_duration_seconds(raw_value: str | None) -> float | None:
    if not raw_value:
        return None
    cleaned = raw_value.strip().lower()
    if not cleaned:
        return None
    try:
        parsed = float(cleaned)
        return parsed if parsed >= 0 else None
    except ValueError:
        pass
    total = 0.0
    matched = False
    for amount, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", cleaned):
        matched = True
        val = float(amount)
        if unit == "ms":
            total += val / 1000.0
        elif unit == "s":
            total += val
        elif unit == "m":
            total += val * 60.0
        elif unit == "h":
            total += val * 3600.0
    return total if matched and total >= 0 else None


def _retry_delay_seconds(
    attempt: int,
    retry_after_header: str | None = None,
    reset_header: str | None = None,
) -> float:
    base_delay = min(5.0, 0.5 * (2**attempt))
    for candidate in (retry_after_header, reset_header):
        parsed = _parse_rate_limit_duration_seconds(candidate)
        if parsed is not None:
            return min(10.0, parsed)
    return base_delay


class _HTTPResilienceMixin:
    """Shared HTTP transport retry, error classification, header redaction, and latency logging."""

    _provider_label: str
    _model_name: str
    _endpoint: str
    _timeout: httpx.Timeout
    _max_retries: int
    _sync_transport: httpx.BaseTransport | None
    _async_transport: httpx.AsyncBaseTransport | None

    def _sanitize_headers(self, headers: dict[str, str]) -> dict[str, str]:
        """Strip sensitive authorization tokens for logging."""
        return {
            k: ("***" if k.lower() in ("authorization", "x-api-key", "api-key") else v)
            for k, v in headers.items()
        }

    def _classify_http_status(self, status_code: int, latency_ms: float) -> LLMProviderError:
        kwargs = {
            "http_status": status_code,
            "provider": self._provider_label,
            "model": self._model_name,
            "latency_ms": latency_ms,
        }
        if 300 <= status_code < 400:
            return LLMProviderError(
                f"{self._provider_label} request redirect blocked (HTTP {status_code}).",
                code="LLM_REDIRECT_BLOCKED",
                retryable=False,
                **kwargs,
            )
        if status_code in (401, 403):
            return LLMProviderError(
                f"{self._provider_label} authentication failed (HTTP {status_code}).",
                code="LLM_AUTH_ERROR",
                retryable=False,
                **kwargs,
            )
        if status_code == 429:
            return LLMProviderError(
                f"{self._provider_label} rate limit exceeded (HTTP 429).",
                code="LLM_RATE_LIMITED",
                retryable=True,
                **kwargs,
            )
        if 400 <= status_code < 500:
            return LLMProviderError(
                f"{self._provider_label} rejected the request (HTTP {status_code}).",
                code="LLM_BAD_REQUEST",
                retryable=False,
                **kwargs,
            )
        return LLMProviderError(
            f"{self._provider_label} upstream service error (HTTP {status_code}).",
            code="LLM_UPSTREAM_ERROR",
            retryable=True,
            **kwargs,
        )

    async def _post_json_async(
        self,
        *,
        operation: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        parser,
    ):
        started = time.monotonic()
        last_error: LLMProviderError | None = None
        for attempt in range(self._max_retries + 1):
            attempt_start = time.monotonic()
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    follow_redirects=False,
                    transport=self._async_transport,
                ) as client:
                    response = await client.post(self._endpoint, json=payload, headers=headers)
                latency_ms = round((time.monotonic() - attempt_start) * 1000, 2)
                if response.status_code == 200:
                    parsed = parser(response, latency_ms)
                    logger.info(
                        "AI call succeeded provider=%s model=%s operation=%s status=SUCCEEDED latency_ms=%.2f",
                        self._provider_label,
                        self._model_name,
                        operation,
                        round((time.monotonic() - started) * 1000, 2),
                    )
                    return parsed
                error = self._classify_http_status(response.status_code, latency_ms)
                logger.warning(
                    "AI HTTP call failed provider=%s model=%s operation=%s status=%s code=%s latency_ms=%.2f attempt=%d",
                    self._provider_label,
                    self._model_name,
                    operation,
                    response.status_code,
                    error.code,
                    latency_ms,
                    attempt + 1,
                )
                last_error = error
                if not error.retryable:
                    raise error
                if attempt < self._max_retries:
                    await asyncio.sleep(
                        _retry_delay_seconds(
                            attempt,
                            response.headers.get("Retry-After"),
                            response.headers.get("x-ratelimit-reset-tokens"),
                        )
                    )
            except LLMProviderError:
                raise
            except httpx.TimeoutException as exc:
                latency_ms = round((time.monotonic() - attempt_start) * 1000, 2)
                logger.warning(
                    "AI HTTP call timed out provider=%s model=%s operation=%s latency_ms=%.2f attempt=%d",
                    self._provider_label,
                    self._model_name,
                    operation,
                    latency_ms,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    f"{self._provider_label} request timed out.",
                    code="LLM_TIMEOUT",
                    retryable=True,
                    provider=self._provider_label,
                    model=self._model_name,
                    latency_ms=latency_ms,
                )
                if attempt < self._max_retries:
                    await asyncio.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc
            except httpx.HTTPError as exc:
                latency_ms = round((time.monotonic() - attempt_start) * 1000, 2)
                logger.warning(
                    "AI HTTP transport error provider=%s model=%s operation=%s error_type=%s latency_ms=%.2f attempt=%d",
                    self._provider_label,
                    self._model_name,
                    operation,
                    type(exc).__name__,
                    latency_ms,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    f"{self._provider_label} network error occurred.",
                    code="LLM_NETWORK_ERROR",
                    retryable=True,
                    provider=self._provider_label,
                    model=self._model_name,
                    latency_ms=latency_ms,
                )
                if attempt < self._max_retries:
                    await asyncio.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc
        assert last_error is not None
        raise last_error

    def _post_json_sync(
        self,
        *,
        operation: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        parser,
    ):
        started = time.monotonic()
        last_error: LLMProviderError | None = None
        for attempt in range(self._max_retries + 1):
            attempt_start = time.monotonic()
            try:
                with httpx.Client(
                    timeout=self._timeout,
                    follow_redirects=False,
                    transport=self._sync_transport,
                ) as client:
                    response = client.post(self._endpoint, json=payload, headers=headers)
                latency_ms = round((time.monotonic() - attempt_start) * 1000, 2)
                if response.status_code == 200:
                    parsed = parser(response, latency_ms)
                    logger.info(
                        "AI call succeeded provider=%s model=%s operation=%s status=SUCCEEDED latency_ms=%.2f",
                        self._provider_label,
                        self._model_name,
                        operation,
                        round((time.monotonic() - started) * 1000, 2),
                    )
                    return parsed
                error = self._classify_http_status(response.status_code, latency_ms)
                logger.warning(
                    "AI HTTP call failed provider=%s model=%s operation=%s status=%s code=%s latency_ms=%.2f attempt=%d",
                    self._provider_label,
                    self._model_name,
                    operation,
                    response.status_code,
                    error.code,
                    latency_ms,
                    attempt + 1,
                )
                last_error = error
                if not error.retryable:
                    raise error
                if attempt < self._max_retries:
                    time.sleep(
                        _retry_delay_seconds(
                            attempt,
                            response.headers.get("Retry-After"),
                            response.headers.get("x-ratelimit-reset-tokens"),
                        )
                    )
            except LLMProviderError:
                raise
            except httpx.TimeoutException as exc:
                latency_ms = round((time.monotonic() - attempt_start) * 1000, 2)
                logger.warning(
                    "AI HTTP call timed out provider=%s model=%s operation=%s latency_ms=%.2f attempt=%d",
                    self._provider_label,
                    self._model_name,
                    operation,
                    latency_ms,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    f"{self._provider_label} request timed out.",
                    code="LLM_TIMEOUT",
                    retryable=True,
                    provider=self._provider_label,
                    model=self._model_name,
                    latency_ms=latency_ms,
                )
                if attempt < self._max_retries:
                    time.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc
            except httpx.HTTPError as exc:
                latency_ms = round((time.monotonic() - attempt_start) * 1000, 2)
                logger.warning(
                    "AI HTTP transport error provider=%s model=%s operation=%s error_type=%s latency_ms=%.2f attempt=%d",
                    self._provider_label,
                    self._model_name,
                    operation,
                    type(exc).__name__,
                    latency_ms,
                    attempt + 1,
                )
                last_error = LLMProviderError(
                    f"{self._provider_label} network error occurred.",
                    code="LLM_NETWORK_ERROR",
                    retryable=True,
                    provider=self._provider_label,
                    model=self._model_name,
                    latency_ms=latency_ms,
                )
                if attempt < self._max_retries:
                    time.sleep(_retry_delay_seconds(attempt))
                else:
                    raise last_error from exc
        assert last_error is not None
        raise last_error


class OpenAIHTTPProvider(_HTTPResilienceMixin, BaseLLMProvider):
    """Hardened OpenAI Chat Completions provider with strict structured outputs, auth, and bounded retries."""

    _use_strict_json_schema = True
    _include_openai_org_headers = True

    def __init__(
        self,
        config: LLMConfig,
        *,
        sync_transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        validate_llm_config(config)
        self.config = config
        self._provider_label = config.provider
        self._model_name = config.model
        self._endpoint = resolve_provider_chat_endpoint(config.provider, config.base_url)
        self._timeout = httpx.Timeout(config.timeout_seconds, connect=min(5.0, config.timeout_seconds))
        self._max_retries = config.max_retries
        self._sync_transport = sync_transport
        self._async_transport = async_transport

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key or ''}",
        }
        if self._include_openai_org_headers:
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
        effective_system = system_prompt or ""
        if not self._use_strict_json_schema and response_model is not None:
            schema_note = get_schema_instruction(response_model)
            if schema_note:
                effective_system = f"{effective_system}\n\n{schema_note}".strip()
        if effective_system:
            messages.append({"role": "system", "content": effective_system})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        if response_model is not None:
            if self._use_strict_json_schema:
                response_format = build_openai_response_format(response_model)
                if response_format is not None:
                    payload["response_format"] = response_format
            else:
                payload["response_format"] = {"type": "json_object"}
        return payload

    def _parse_response(
        self,
        response: httpx.Response,
        response_model: type[T] | None,
        latency_ms: float = 0.0,
    ) -> T | dict[str, Any]:
        err_meta = {
            "http_status": response.status_code,
            "provider": self._provider_label,
            "model": self._model_name,
            "latency_ms": latency_ms,
        }
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise LLMProviderError("Provider returned non-JSON response payload.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta) from exc

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMProviderError("Provider response did not include a valid choices array.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)

        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMProviderError("Provider response choice did not include a message object.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)

        refusal = message.get("refusal")
        if refusal:
            raise LLMProviderError("Model refused the structured output request.", code="LLM_REFUSAL", retryable=False, **err_meta)

        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMProviderError("Provider response message content was empty.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)

        if response_model is None:
            return {
                "content": content,
                "source": "LLM_PROVIDER",
                "provider": self._provider_label,
                "model": self._model_name,
                "latency_ms": latency_ms,
            }

        try:
            parsed_json = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMProviderError("Provider structured content was not valid JSON.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta) from exc

        if not isinstance(parsed_json, dict):
            raise LLMProviderError("Provider structured content must be a JSON object.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)

        cleaned = {key: value for key, value in parsed_json.items() if key not in _SERVER_MANAGED_FIELDS}
        cleaned.update(
            {
                "source": "LLM_PROVIDER",
                "llm_status": "SUCCEEDED",
                "provider": self._provider_label,
                "model": self._model_name,
                "latency_ms": latency_ms,
                "ai_enrichment_available": True,
                "error_code": None,
                "error_message": None,
            }
        )
        try:
            return response_model.model_validate(cleaned)
        except ValidationError as exc:
            raise LLMProviderError("Provider structured output failed Pydantic schema validation.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta) from exc

    async def generate_structured(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        return await self._post_json_async(
            operation=response_model.__name__ if response_model else "chat",
            payload=self._build_payload(prompt, system_prompt, response_model),
            headers=self._build_headers(),
            parser=lambda resp, latency: self._parse_response(resp, response_model, latency),
        )

    def generate_structured_sync(
        self,
        prompt: str,
        system_prompt: str | None = None,
        response_model: type[T] | None = None,
    ) -> T | dict[str, Any]:
        return self._post_json_sync(
            operation=response_model.__name__ if response_model else "chat",
            payload=self._build_payload(prompt, system_prompt, response_model),
            headers=self._build_headers(),
            parser=lambda resp, latency: self._parse_response(resp, response_model, latency),
        )


class GrokHTTPProvider(OpenAIHTTPProvider):
    """xAI Grok chat/completions provider using JSON object mode without assuming OpenAI-specific headers/strict schemas."""

    _use_strict_json_schema = False
    _include_openai_org_headers = False


class GroqHTTPProvider(OpenAIHTTPProvider):
    """Groq OpenAI-compatible chat/completions provider optimized for free-tier models."""

    _include_openai_org_headers = False

    def _build_payload(
        self,
        prompt: str,
        system_prompt: str | None,
        response_model: type[T] | None,
    ) -> dict[str, Any]:
        is_gpt_oss = self.config.model.strip().lower().startswith("openai/gpt-oss")
        self._use_strict_json_schema = is_gpt_oss
        payload = super()._build_payload(prompt, system_prompt, response_model)
        if is_gpt_oss:
            payload["reasoning_effort"] = "low"
        return payload


_LOCAL_EMBEDDING_MODELS: dict[str, Any] = {}
_LOCAL_EMBEDDING_LOCK = threading.Lock()


def _load_sentence_transformer_model(model_name: str):
    with _LOCAL_EMBEDDING_LOCK:
        cached = _LOCAL_EMBEDDING_MODELS.get(model_name)
        if cached is not None:
            return cached
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import-untyped]
        except ImportError as exc:
            raise LLMProviderError(
                "sentence-transformers package is not installed.",
                code="LLM_EMBEDDING_LOAD_ERROR",
                retryable=False,
                provider="sentence_transformers",
                model=model_name,
            ) from exc
        try:
            model = SentenceTransformer(model_name, device="cpu")
        except Exception as exc:
            raise LLMProviderError(
                "Failed to load local SentenceTransformer embedding model.",
                code="LLM_EMBEDDING_LOAD_ERROR",
                retryable=False,
                provider="sentence_transformers",
                model=model_name,
            ) from exc
        _LOCAL_EMBEDDING_MODELS[model_name] = model
        return model


class LocalSentenceTransformerEmbeddingProvider(BaseEmbeddingProvider):
    """Local offline/free Sentence Transformers embedding provider."""

    def __init__(self, config: EmbeddingConfig) -> None:
        validate_embedding_config(config)
        self.config = config
        self._provider_label = "sentence_transformers"
        self._model_name = config.model

    def embed_texts_sync(self, texts: list[str]) -> EmbeddingBatchResult:
        if not texts:
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self._provider_label,
                model=self._model_name,
                source="EMBEDDING_PROVIDER",
                status="SUCCEEDED",
            )
        started = time.monotonic()
        try:
            st_model = _load_sentence_transformer_model(self._model_name)
            raw_vectors = st_model.encode(
                texts,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            vectors = [[float(v) for v in row] for row in raw_vectors]
        except LLMProviderError:
            raise
        except Exception as exc:
            latency_ms = round((time.monotonic() - started) * 1000, 2)
            raise LLMProviderError(
                "Local SentenceTransformer encoding failed.",
                code="LLM_EMBEDDING_LOAD_ERROR",
                retryable=False,
                provider=self._provider_label,
                model=self._model_name,
                latency_ms=latency_ms,
            ) from exc

        latency_ms = round((time.monotonic() - started) * 1000, 2)
        dims = len(vectors[0]) if vectors else (self.config.dimensions or 0)
        logger.info(
            "Local embedding call succeeded provider=%s model=%s count=%d dims=%d latency_ms=%.2f",
            self._provider_label,
            self._model_name,
            len(vectors),
            dims,
            latency_ms,
        )
        return EmbeddingBatchResult(
            embeddings=vectors,
            dimensions=dims,
            provider=self._provider_label,
            model=self._model_name,
            latency_ms=latency_ms,
            source="EMBEDDING_PROVIDER",
            status="SUCCEEDED",
        )

    async def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        return await asyncio.to_thread(self.embed_texts_sync, texts)


class OpenAIEmbeddingProvider(_HTTPResilienceMixin, BaseEmbeddingProvider):
    """Dedicated OpenAI Embeddings HTTP provider separated from chat/completion calls."""

    def __init__(
        self,
        config: EmbeddingConfig,
        *,
        sync_transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        validate_embedding_config(config)
        self.config = config
        self._provider_label = config.provider
        self._model_name = config.model
        self._endpoint = resolve_openai_embeddings_endpoint(config.base_url)
        self._timeout = httpx.Timeout(config.timeout_seconds, connect=min(5.0, config.timeout_seconds))
        self._max_retries = config.max_retries
        self._sync_transport = sync_transport
        self._async_transport = async_transport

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

    def _build_payload(self, texts: list[str]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "input": texts,
        }
        if self.config.dimensions is not None:
            payload["dimensions"] = self.config.dimensions
        return payload

    def _parse_response(self, response: httpx.Response, expected_count: int, latency_ms: float) -> EmbeddingBatchResult:
        err_meta = {
            "http_status": response.status_code,
            "provider": self._provider_label,
            "model": self._model_name,
            "latency_ms": latency_ms,
        }
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise LLMProviderError("Embedding provider returned non-JSON payload.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta) from exc

        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) != expected_count:
            raise LLMProviderError("Embedding response did not match requested text count.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)

        ordered = sorted(items, key=lambda x: int(x.get("index", 0)) if isinstance(x, dict) else 0)
        vectors: list[list[float]] = []
        dims: int | None = None
        for entry in ordered:
            vec = entry.get("embedding") if isinstance(entry, dict) else None
            if not isinstance(vec, list) or not vec or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v))
                for v in vec
            ):
                raise LLMProviderError("Embedding response contained an invalid vector.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)
            float_vec = [float(v) for v in vec]
            if dims is None:
                dims = len(float_vec)
            elif len(float_vec) != dims:
                raise LLMProviderError("Embedding vectors returned inconsistent dimensions.", code="LLM_SCHEMA_ERROR", retryable=False, **err_meta)
            vectors.append(float_vec)

        return EmbeddingBatchResult(
            embeddings=vectors,
            dimensions=dims or 0,
            provider=self._provider_label,
            model=self._model_name,
            latency_ms=latency_ms,
            source="EMBEDDING_PROVIDER",
            status="SUCCEEDED",
        )

    async def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        if not texts:
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self._provider_label,
                model=self._model_name,
                source="EMBEDDING_PROVIDER",
                status="SUCCEEDED",
            )
        return await self._post_json_async(
            operation="embeddings",
            payload=self._build_payload(texts),
            headers=self._build_headers(),
            parser=lambda resp, latency: self._parse_response(resp, len(texts), latency),
        )

    def embed_texts_sync(self, texts: list[str]) -> EmbeddingBatchResult:
        if not texts:
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self._provider_label,
                model=self._model_name,
                source="EMBEDDING_PROVIDER",
                status="SUCCEEDED",
            )
        return self._post_json_sync(
            operation="embeddings",
            payload=self._build_payload(texts),
            headers=self._build_headers(),
            parser=lambda resp, latency: self._parse_response(resp, len(texts), latency),
        )


# Backward-compatible alias
HTTPLLMProvider = OpenAIHTTPProvider


def create_llm_provider(config: LLMConfig | None = None) -> BaseLLMProvider:
    """Factory to create configured chat/completion provider without silent mock fallback in real mode."""
    cfg = config or get_llm_config()
    if not cfg.enabled:
        return MockLLMProvider(cfg)
    validate_llm_config(cfg)
    if cfg.provider == "mock":
        return MockLLMProvider(cfg)
    if cfg.provider == "groq":
        return GroqHTTPProvider(cfg)
    if cfg.provider == "grok":
        return GrokHTTPProvider(cfg)
    return OpenAIHTTPProvider(cfg)


def create_embedding_provider(config: EmbeddingConfig | None = None) -> BaseEmbeddingProvider:
    """Factory to create configured embedding provider independently of chat provider."""
    cfg = config or get_embedding_config()
    if not cfg.enabled:
        return MockEmbeddingProvider(cfg)
    validate_embedding_config(cfg)
    if cfg.provider == "mock":
        return MockEmbeddingProvider(cfg)
    if cfg.provider == "sentence_transformers":
        return LocalSentenceTransformerEmbeddingProvider(cfg)
    return OpenAIEmbeddingProvider(cfg)
