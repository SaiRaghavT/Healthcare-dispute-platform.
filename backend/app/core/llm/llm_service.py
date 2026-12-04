"""Shared LLM service providing PHI-redacted, fail-safe structured LLM capabilities."""

from __future__ import annotations

import logging
from typing import Any, TypeVar

from pydantic import BaseModel

from .llm_config import EmbeddingConfig, LLMConfig, get_embedding_config, get_llm_config
from .llm_prompts import (
    PY02_DOCUMENT_CLASSIFICATION_SYSTEM_PROMPT,
    PY02_DOCUMENT_CLASSIFICATION_USER_PROMPT,
    PY02_DOCUMENT_EXTRACTION_SYSTEM_PROMPT,
    PY02_DOCUMENT_EXTRACTION_USER_PROMPT,
    PY02_DOCUMENT_NARRATIVE_SYSTEM_PROMPT,
    PY02_DOCUMENT_NARRATIVE_USER_PROMPT,
    PY03_RECONCILIATION_EXPLANATION_SYSTEM_PROMPT,
    PY03_RECONCILIATION_EXPLANATION_USER_PROMPT,
    PY09_EVIDENCE_INTERPRETATION_SYSTEM_PROMPT,
    PY09_EVIDENCE_INTERPRETATION_USER_PROMPT,
    PY10_COMMUNICATION_EVALUATION_SYSTEM_PROMPT,
    PY10_COMMUNICATION_EVALUATION_USER_PROMPT,
    PY10_COMMUNICATION_IMPROVEMENT_SYSTEM_PROMPT,
    PY10_COMMUNICATION_IMPROVEMENT_USER_PROMPT,
    PY14_SIMILARITY_EXPLANATION_SYSTEM_PROMPT,
    PY14_SIMILARITY_EXPLANATION_USER_PROMPT,
    sanitize_prompt_input,
)
from .llm_provider import (
    BaseEmbeddingProvider,
    BaseLLMProvider,
    LLMProviderError,
    create_embedding_provider,
    create_llm_provider,
)
from .llm_schemas import (
    AICommunicationEvaluationResult,
    AIDocumentClassificationResult,
    AIDocumentExtractionResult,
    CommunicationImprovement,
    DocumentNarrativeAnalysis,
    EmbeddingBatchResult,
    EvidenceNarrativeInterpretation,
    LLMStatusType,
    ReconciliationExplanation,
    SimilarityExplanation,
)
from .phi_redactor import PHIRedactionSession

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


_SAFE_PROVIDER_ERROR_MESSAGES: dict[str, str] = {
    "LLM_AUTH_ERROR": "AI provider authentication failed.",
    "LLM_BAD_REQUEST": "AI provider rejected the request.",
    "LLM_RATE_LIMITED": "AI provider rate limit exceeded.",
    "LLM_UPSTREAM_ERROR": "AI provider service is temporarily unavailable.",
    "LLM_TIMEOUT": "AI provider request timed out.",
    "LLM_NETWORK_ERROR": "AI provider network error occurred.",
    "LLM_SCHEMA_ERROR": "AI provider returned an invalid structured response.",
    "LLM_REFUSAL": "AI provider refused the structured output request.",
    "LLM_REDIRECT_BLOCKED": "AI provider redirect response was blocked.",
    "LLM_SIMULATED_ERROR": "AI provider reported a simulated failure.",
    "LLM_CONFIGURATION_ERROR": "AI provider configuration is invalid.",
    "LLM_EMBEDDING_LOAD_ERROR": "Local embedding model could not be loaded or executed.",
    "LLM_ERROR": "AI enrichment is currently unavailable.",
}


class SharedLLMService:
    """Centralized LLM service used selectively across Pre-IDR workflow hooks."""

    def __init__(self, provider: BaseLLMProvider | None = None, config: LLMConfig | None = None):
        self.config = config or get_llm_config()
        self.provider = provider if provider is not None else create_llm_provider(self.config)

    @property
    def is_enabled(self) -> bool:
        return self.config.enabled

    def _error_details(self, exc: Exception) -> tuple[str, str]:
        if isinstance(exc, LLMProviderError):
            code = exc.code if exc.code in _SAFE_PROVIDER_ERROR_MESSAGES else "LLM_ERROR"
            return code, _SAFE_PROVIDER_ERROR_MESSAGES[code]
        return "LLM_ERROR", _SAFE_PROVIDER_ERROR_MESSAGES["LLM_ERROR"]

    def _error_details_with_meta(
        self, exc: Exception
    ) -> tuple[str, str, float | None, str, str]:
        code, message = self._error_details(exc)
        if isinstance(exc, LLMProviderError):
            return (
                code,
                message,
                exc.latency_ms,
                exc.provider or self.config.provider,
                exc.model or self.config.model,
            )
        return code, message, None, self.config.provider, self.config.model

    def _stamp_redaction(self, result: T, redaction_applied: bool) -> T:
        if hasattr(result, "model_copy"):
            updates: dict[str, Any] = {"redaction_applied": redaction_applied}
            if getattr(result, "provider", None) is None:
                updates["provider"] = self.config.provider
            if getattr(result, "model", None) is None:
                updates["model"] = self.config.model
            return result.model_copy(update=updates)
        return result

    # --- PY-02: AI Document Classification & Extraction ---

    def _build_py02_classification_prompt(
        self,
        filename: str,
        document_text: str,
        context_dispute: dict[str, Any] | None = None,
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        if context_dispute:
            redactor.register_context_identifiers(context_dispute)
        safe_filename = redactor.sanitize_filename(filename)
        safe_text = sanitize_prompt_input(redactor.redact_free_text(document_text), max_chars=3500)
        prompt = PY02_DOCUMENT_CLASSIFICATION_USER_PROMPT.format(
            filename=safe_filename,
            document_text=safe_text,
        )
        return prompt, redactor

    def _build_py02_extraction_prompt(
        self,
        filename: str,
        document_type: str,
        document_text: str,
        context_dispute: dict[str, Any] | None = None,
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        if context_dispute:
            redactor.register_context_identifiers(context_dispute)
        safe_filename = redactor.sanitize_filename(filename)
        safe_text = sanitize_prompt_input(redactor.redact_free_text(document_text), max_chars=4000)
        prompt = PY02_DOCUMENT_EXTRACTION_USER_PROMPT.format(
            filename=safe_filename,
            document_type=str(document_type or "UNKNOWN")[:32],
            document_text=safe_text,
        )
        return prompt, redactor

    def _detokenize_extraction(
        self,
        parsed: AIDocumentExtractionResult,
        redactor: PHIRedactionSession,
    ) -> AIDocumentExtractionResult:
        restored_items = []
        for item in parsed.extracted_fields:
            restored_items.append(
                item.model_copy(
                    update={
                        "value": redactor.detokenize_text(item.value) if item.value is not None else None,
                        "values": redactor.detokenize_list(item.values),
                        "source_quote": redactor.detokenize_text(item.source_quote),
                    }
                )
            )
        return parsed.model_copy(
            update={
                "extracted_fields": restored_items,
                "uncertainties": redactor.detokenize_list(parsed.uncertainties),
            }
        )

    def _fallback_classification(
        self,
        *,
        llm_status: LLMStatusType,
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
        latency_ms: float | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> AIDocumentClassificationResult:
        return AIDocumentClassificationResult(
            document_type="UNKNOWN",
            confidence=0.0,
            rationale="AI document classification unavailable.",
            key_indicators=[],
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            provider=provider or self.config.provider,
            model=model or self.config.model,
            latency_ms=latency_ms,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    def _fallback_extraction(
        self,
        *,
        llm_status: LLMStatusType,
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
        latency_ms: float | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> AIDocumentExtractionResult:
        return AIDocumentExtractionResult(
            extracted_fields=[],
            uncertainties=["AI document field extraction did not execute."],
            overall_confidence=0.0,
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            provider=provider or self.config.provider,
            model=model or self.config.model,
            latency_ms=latency_ms,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    async def classify_document_ai(
        self,
        filename: str,
        document_text: str,
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> AIDocumentClassificationResult:
        if not self.is_enabled:
            return self._fallback_classification(
                llm_status="DISABLED",
                error_code="LLM_DISABLED",
                error_message="AI provider is disabled (LLM_ENABLED=false).",
            )
        try:
            prompt, _ = self._build_py02_classification_prompt(
                filename, document_text, context_dispute=context_dispute
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_CLASSIFICATION_SYSTEM_PROMPT,
                response_model=AIDocumentClassificationResult,
            )
            parsed = (
                result
                if isinstance(result, AIDocumentClassificationResult)
                else AIDocumentClassificationResult.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning("AI document classification failed code=%s error_type=%s", error_code, type(exc).__name__)
            return self._fallback_classification(
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    def classify_document_ai_sync(
        self,
        filename: str,
        document_text: str,
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> AIDocumentClassificationResult:
        if not self.is_enabled:
            return self._fallback_classification(
                llm_status="DISABLED",
                error_code="LLM_DISABLED",
                error_message="AI provider is disabled (LLM_ENABLED=false).",
            )
        try:
            prompt, _ = self._build_py02_classification_prompt(
                filename, document_text, context_dispute=context_dispute
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_CLASSIFICATION_SYSTEM_PROMPT,
                response_model=AIDocumentClassificationResult,
            )
            parsed = (
                result
                if isinstance(result, AIDocumentClassificationResult)
                else AIDocumentClassificationResult.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning("AI document classification failed code=%s error_type=%s", error_code, type(exc).__name__)
            return self._fallback_classification(
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    async def extract_document_fields_ai(
        self,
        filename: str,
        document_type: str,
        document_text: str,
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> AIDocumentExtractionResult:
        if not self.is_enabled:
            return self._fallback_extraction(
                llm_status="DISABLED",
                error_code="LLM_DISABLED",
                error_message="AI provider is disabled (LLM_ENABLED=false).",
            )
        try:
            prompt, redactor = self._build_py02_extraction_prompt(
                filename, document_type, document_text, context_dispute=context_dispute
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_EXTRACTION_SYSTEM_PROMPT,
                response_model=AIDocumentExtractionResult,
            )
            parsed = (
                result
                if isinstance(result, AIDocumentExtractionResult)
                else AIDocumentExtractionResult.model_validate(result)
            )
            parsed = self._detokenize_extraction(parsed, redactor)
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning("AI document field extraction failed code=%s error_type=%s", error_code, type(exc).__name__)
            return self._fallback_extraction(
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    def extract_document_fields_ai_sync(
        self,
        filename: str,
        document_type: str,
        document_text: str,
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> AIDocumentExtractionResult:
        if not self.is_enabled:
            return self._fallback_extraction(
                llm_status="DISABLED",
                error_code="LLM_DISABLED",
                error_message="AI provider is disabled (LLM_ENABLED=false).",
            )
        try:
            prompt, redactor = self._build_py02_extraction_prompt(
                filename, document_type, document_text, context_dispute=context_dispute
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_EXTRACTION_SYSTEM_PROMPT,
                response_model=AIDocumentExtractionResult,
            )
            parsed = (
                result
                if isinstance(result, AIDocumentExtractionResult)
                else AIDocumentExtractionResult.model_validate(result)
            )
            parsed = self._detokenize_extraction(parsed, redactor)
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning("AI document field extraction failed code=%s error_type=%s", error_code, type(exc).__name__)
            return self._fallback_extraction(
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    # --- PY-02: Document Narrative Analysis ---

    def _build_py02_prompt(
        self,
        filename: str,
        document_text: str,
        extracted_fields: dict[str, Any],
        context_dispute: dict[str, Any] | None = None,
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        if context_dispute:
            redactor.register_context_identifiers(context_dispute)
        safe_fields = redactor.redact_extracted_fields(extracted_fields)
        safe_filename = redactor.sanitize_filename(filename)
        safe_text = sanitize_prompt_input(redactor.redact_free_text(document_text), max_chars=3000)
        prompt = PY02_DOCUMENT_NARRATIVE_USER_PROMPT.format(
            filename=safe_filename,
            extracted_fields=sanitize_prompt_input(redactor.serialize(safe_fields), max_chars=2000),
            document_text=safe_text,
        )
        return prompt, redactor

    async def analyze_document_narrative(
        self,
        filename: str,
        document_text: str,
        extracted_fields: dict[str, Any],
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> DocumentNarrativeAnalysis:
        if not self.is_enabled:
            return self._fallback_document_narrative(filename, extracted_fields, llm_status="DISABLED")

        try:
            prompt, _ = self._build_py02_prompt(
                filename,
                document_text,
                extracted_fields,
                context_dispute=context_dispute,
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_NARRATIVE_SYSTEM_PROMPT,
                response_model=DocumentNarrativeAnalysis,
            )
            parsed = (
                result
                if isinstance(result, DocumentNarrativeAnalysis)
                else DocumentNarrativeAnalysis.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM document narrative analysis unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_document_narrative(
                filename,
                extracted_fields,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def analyze_document_narrative_sync(
        self,
        filename: str,
        document_text: str,
        extracted_fields: dict[str, Any],
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> DocumentNarrativeAnalysis:
        if not self.is_enabled:
            return self._fallback_document_narrative(filename, extracted_fields, llm_status="DISABLED")

        try:
            prompt, _ = self._build_py02_prompt(
                filename,
                document_text,
                extracted_fields,
                context_dispute=context_dispute,
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_NARRATIVE_SYSTEM_PROMPT,
                response_model=DocumentNarrativeAnalysis,
            )
            parsed = (
                result
                if isinstance(result, DocumentNarrativeAnalysis)
                else DocumentNarrativeAnalysis.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM document narrative analysis unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_document_narrative(
                filename,
                extracted_fields,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def _fallback_document_narrative(
        self,
        filename: str,
        extracted_fields: dict[str, Any],
        *,
        llm_status: LLMStatusType = "DISABLED",
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
    ) -> DocumentNarrativeAnalysis:
        if llm_status == "UNAVAILABLE":
            return DocumentNarrativeAnalysis(
                summary="AI enrichment unavailable. Deterministic narrative review preserved without AI analysis.",
                identified_clauses=[],
                narrative_discrepancies=[],
                confidence=0.0,
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        doc_type = extracted_fields.get("document_type", "Document")
        return DocumentNarrativeAnalysis(
            summary=f"Deterministic narrative review of {doc_type} '{filename}' with {len(extracted_fields)} extracted fields.",
            identified_clauses=[f"{k}: {v}" for k, v in list(extracted_fields.items())[:3] if v],
            narrative_discrepancies=[],
            confidence=0.85,
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    # --- PY-03: Reconciliation Discrepancy Explanation ---

    def _build_py03_prompt(
        self,
        dispute_data: dict[str, Any],
        document_fields: dict[str, Any],
        discrepancies: list[dict[str, Any]],
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        safe_dispute = redactor.redact_dispute(dispute_data)
        safe_doc_fields = redactor.redact_extracted_fields(document_fields)
        safe_discrepancies = redactor.redact_discrepancies(discrepancies)
        prompt = PY03_RECONCILIATION_EXPLANATION_USER_PROMPT.format(
            dispute_data=sanitize_prompt_input(redactor.serialize(safe_dispute), max_chars=2000),
            document_fields=sanitize_prompt_input(redactor.serialize(safe_doc_fields), max_chars=2000),
            discrepancies=sanitize_prompt_input(redactor.serialize(safe_discrepancies), max_chars=2500),
        )
        return prompt, redactor

    async def explain_reconciliation_discrepancies(
        self,
        dispute_data: dict[str, Any],
        document_fields: dict[str, Any],
        discrepancies: list[dict[str, Any]],
    ) -> ReconciliationExplanation:
        if not self.is_enabled or not discrepancies:
            return self._fallback_reconciliation_explanation(discrepancies, llm_status="DISABLED")

        try:
            prompt, _ = self._build_py03_prompt(dispute_data, document_fields, discrepancies)
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY03_RECONCILIATION_EXPLANATION_SYSTEM_PROMPT,
                response_model=ReconciliationExplanation,
            )
            parsed = (
                result
                if isinstance(result, ReconciliationExplanation)
                else ReconciliationExplanation.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM reconciliation explanation unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_reconciliation_explanation(
                discrepancies,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def explain_reconciliation_discrepancies_sync(
        self,
        dispute_data: dict[str, Any],
        document_fields: dict[str, Any],
        discrepancies: list[dict[str, Any]],
    ) -> ReconciliationExplanation:
        if not self.is_enabled or not discrepancies:
            return self._fallback_reconciliation_explanation(discrepancies, llm_status="DISABLED")

        try:
            prompt, _ = self._build_py03_prompt(dispute_data, document_fields, discrepancies)
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY03_RECONCILIATION_EXPLANATION_SYSTEM_PROMPT,
                response_model=ReconciliationExplanation,
            )
            parsed = (
                result
                if isinstance(result, ReconciliationExplanation)
                else ReconciliationExplanation.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM reconciliation explanation unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_reconciliation_explanation(
                discrepancies,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def _fallback_reconciliation_explanation(
        self,
        discrepancies: list[dict[str, Any]],
        *,
        llm_status: LLMStatusType = "DISABLED",
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
    ) -> ReconciliationExplanation:
        if llm_status == "UNAVAILABLE":
            return ReconciliationExplanation(
                summary_explanation="AI enrichment unavailable. Deterministic reconciliation results were preserved without AI explanation.",
                discrepancy_reasons=[],
                suggested_focus_areas=[],
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        if not discrepancies:
            return ReconciliationExplanation(
                summary_explanation="No reconciliation discrepancies identified between intake and documents.",
                discrepancy_reasons=[],
                suggested_focus_areas=[],
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        reasons = []
        for disc in discrepancies:
            field = disc.get("field", "amount")
            reasons.append(
                {
                    "field": field,
                    "explanation": f"Discrepancy detected in field '{field}': dispute value differs from document value.",
                }
            )
        return ReconciliationExplanation(
            summary_explanation=f"Deterministic reconciliation detected {len(discrepancies)} field discrepancy(ies).",
            discrepancy_reasons=reasons,
            suggested_focus_areas=[f"Verify source document for field '{d.get('field')}'" for d in discrepancies[:3]],
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    # --- PY-09: Evidence Interpretation ---

    def _build_py09_prompt(
        self,
        dispute_data: dict[str, Any],
        available_evidence: list[Any],
        missing_evidence: list[str],
        findings: list[Any],
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        safe_dispute = redactor.redact_dispute(dispute_data)
        safe_evidence = redactor.redact_available_evidence(available_evidence)
        safe_missing = [redactor.redact_free_text(str(item)) for item in missing_evidence]
        safe_findings = redactor.redact_findings(findings)
        prompt = PY09_EVIDENCE_INTERPRETATION_USER_PROMPT.format(
            dispute_data=sanitize_prompt_input(redactor.serialize(safe_dispute), max_chars=2000),
            available_evidence=sanitize_prompt_input(redactor.serialize(safe_evidence), max_chars=2500),
            missing_evidence=sanitize_prompt_input(redactor.serialize(safe_missing), max_chars=1000),
            findings=sanitize_prompt_input(redactor.serialize(safe_findings), max_chars=2000),
        )
        return prompt, redactor

    async def interpret_narrative_evidence(
        self,
        dispute_data: dict[str, Any],
        available_evidence: list[Any],
        missing_evidence: list[str],
        findings: list[Any],
    ) -> EvidenceNarrativeInterpretation:
        if not self.is_enabled:
            return self._fallback_evidence_interpretation(
                available_evidence, missing_evidence, llm_status="DISABLED"
            )

        try:
            prompt, _ = self._build_py09_prompt(
                dispute_data, available_evidence, missing_evidence, findings
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY09_EVIDENCE_INTERPRETATION_SYSTEM_PROMPT,
                response_model=EvidenceNarrativeInterpretation,
            )
            parsed = (
                result
                if isinstance(result, EvidenceNarrativeInterpretation)
                else EvidenceNarrativeInterpretation.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM evidence interpretation unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_evidence_interpretation(
                available_evidence,
                missing_evidence,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def interpret_narrative_evidence_sync(
        self,
        dispute_data: dict[str, Any],
        available_evidence: list[Any],
        missing_evidence: list[str],
        findings: list[Any],
    ) -> EvidenceNarrativeInterpretation:
        if not self.is_enabled:
            return self._fallback_evidence_interpretation(
                available_evidence, missing_evidence, llm_status="DISABLED"
            )

        try:
            prompt, _ = self._build_py09_prompt(
                dispute_data, available_evidence, missing_evidence, findings
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY09_EVIDENCE_INTERPRETATION_SYSTEM_PROMPT,
                response_model=EvidenceNarrativeInterpretation,
            )
            parsed = (
                result
                if isinstance(result, EvidenceNarrativeInterpretation)
                else EvidenceNarrativeInterpretation.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM evidence interpretation unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_evidence_interpretation(
                available_evidence,
                missing_evidence,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def _fallback_evidence_interpretation(
        self,
        available_evidence: list[Any],
        missing_evidence: list[str],
        *,
        llm_status: LLMStatusType = "DISABLED",
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
    ) -> EvidenceNarrativeInterpretation:
        if llm_status == "UNAVAILABLE":
            return EvidenceNarrativeInterpretation(
                clinical_summary=f"AI enrichment unavailable. Package includes {len(available_evidence)} evidence item(s); deterministic findings were preserved.",
                coverage_context="AI coverage interpretation unavailable.",
                inconsistency_notes=[],
                suggested_clarifications=[],
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        return EvidenceNarrativeInterpretation(
            clinical_summary=f"Package includes {len(available_evidence)} evidence item(s).",
            coverage_context="Evidence evaluated against applicable payer coverage and QPA guidelines.",
            inconsistency_notes=[],
            suggested_clarifications=[f"Request missing documentation: {item}" for item in missing_evidence],
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    # --- PY-10: Comprehensive AI Communication Evaluation ---

    def _build_py10_evaluation_prompt(
        self,
        draft_text: str,
        dispute_data: dict[str, Any],
        upstream_findings: list[Any],
        deterministic_findings: dict[str, Any],
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        if dispute_data:
            redactor.register_context_identifiers(dispute_data)
        safe_dispute = redactor.redact_dispute(dispute_data)
        safe_findings = redactor.redact_findings(upstream_findings)
        safe_det = redactor.redact_findings(deterministic_findings.get("tone_findings", []))
        safe_draft = sanitize_prompt_input(redactor.redact_free_text(draft_text), max_chars=3500)
        prompt = PY10_COMMUNICATION_EVALUATION_USER_PROMPT.format(
            draft_text=safe_draft,
            dispute_data=sanitize_prompt_input(redactor.serialize(safe_dispute), max_chars=2000),
            upstream_findings=sanitize_prompt_input(redactor.serialize(safe_findings), max_chars=1500),
            deterministic_findings=sanitize_prompt_input(redactor.serialize(safe_det), max_chars=1500),
        )
        return prompt, redactor

    def _fallback_communication_evaluation(
        self,
        *,
        llm_status: LLMStatusType,
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
        latency_ms: float | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> AICommunicationEvaluationResult:
        return AICommunicationEvaluationResult(
            quality_score=0.0,
            dimensions=[],
            tone_assessment="AI_EVALUATION_UNAVAILABLE",
            identified_issues=[],
            ambiguous_or_contradictory_statements=[],
            suggested_improvements=[],
            explanation="AI communication quality evaluation could not be completed.",
            refined_draft=None,
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            provider=provider or self.config.provider,
            model=model or self.config.model,
            latency_ms=latency_ms,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    async def evaluate_communication_quality_ai(
        self,
        draft_text: str,
        dispute_data: dict[str, Any],
        upstream_findings: list[Any],
        deterministic_findings: dict[str, Any],
    ) -> AICommunicationEvaluationResult:
        if not self.is_enabled or not draft_text:
            return self._fallback_communication_evaluation(
                llm_status="DISABLED",
                error_code="LLM_DISABLED",
                error_message="AI provider is disabled (LLM_ENABLED=false).",
            )
        try:
            prompt, _ = self._build_py10_evaluation_prompt(
                draft_text, dispute_data, upstream_findings, deterministic_findings
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY10_COMMUNICATION_EVALUATION_SYSTEM_PROMPT,
                response_model=AICommunicationEvaluationResult,
            )
            parsed = (
                result
                if isinstance(result, AICommunicationEvaluationResult)
                else AICommunicationEvaluationResult.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning("AI communication evaluation failed code=%s error_type=%s", error_code, type(exc).__name__)
            return self._fallback_communication_evaluation(
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    def evaluate_communication_quality_ai_sync(
        self,
        draft_text: str,
        dispute_data: dict[str, Any],
        upstream_findings: list[Any],
        deterministic_findings: dict[str, Any],
    ) -> AICommunicationEvaluationResult:
        if not self.is_enabled or not draft_text:
            return self._fallback_communication_evaluation(
                llm_status="DISABLED",
                error_code="LLM_DISABLED",
                error_message="AI provider is disabled (LLM_ENABLED=false).",
            )
        try:
            prompt, _ = self._build_py10_evaluation_prompt(
                draft_text, dispute_data, upstream_findings, deterministic_findings
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY10_COMMUNICATION_EVALUATION_SYSTEM_PROMPT,
                response_model=AICommunicationEvaluationResult,
            )
            parsed = (
                result
                if isinstance(result, AICommunicationEvaluationResult)
                else AICommunicationEvaluationResult.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning("AI communication evaluation failed code=%s error_type=%s", error_code, type(exc).__name__)
            return self._fallback_communication_evaluation(
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    # --- PY-10: Communication Improvement ---

    def _build_py10_prompt(
        self,
        draft_text: str,
        tone_findings: list[Any],
        grammar_findings: list[Any],
        evidence_references: list[Any],
        context_dispute: dict[str, Any] | None = None,
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        if context_dispute:
            redactor.register_context_identifiers(context_dispute)
        safe_refs = redactor.redact_evidence_references(evidence_references)
        safe_tone = redactor.redact_findings(tone_findings)
        safe_grammar = redactor.redact_findings(grammar_findings)
        safe_draft = sanitize_prompt_input(redactor.redact_free_text(draft_text), max_chars=3500)
        prompt = PY10_COMMUNICATION_IMPROVEMENT_USER_PROMPT.format(
            draft_text=safe_draft,
            tone_findings=sanitize_prompt_input(redactor.serialize(safe_tone), max_chars=1500),
            grammar_findings=sanitize_prompt_input(redactor.serialize(safe_grammar), max_chars=1500),
            evidence_references=sanitize_prompt_input(redactor.serialize(safe_refs), max_chars=2000),
        )
        return prompt, redactor

    async def improve_communication_draft(
        self,
        draft_text: str,
        tone_findings: list[Any],
        grammar_findings: list[Any],
        evidence_references: list[Any],
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> CommunicationImprovement:
        if not self.is_enabled or not draft_text:
            return self._fallback_communication_improvement(
                draft_text, tone_findings, grammar_findings, llm_status="DISABLED"
            )

        try:
            prompt, _ = self._build_py10_prompt(
                draft_text,
                tone_findings,
                grammar_findings,
                evidence_references,
                context_dispute=context_dispute,
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY10_COMMUNICATION_IMPROVEMENT_SYSTEM_PROMPT,
                response_model=CommunicationImprovement,
            )
            parsed = (
                result
                if isinstance(result, CommunicationImprovement)
                else CommunicationImprovement.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM communication improvement unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_communication_improvement(
                draft_text,
                tone_findings,
                grammar_findings,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def improve_communication_draft_sync(
        self,
        draft_text: str,
        tone_findings: list[Any],
        grammar_findings: list[Any],
        evidence_references: list[Any],
        *,
        context_dispute: dict[str, Any] | None = None,
    ) -> CommunicationImprovement:
        if not self.is_enabled or not draft_text:
            return self._fallback_communication_improvement(
                draft_text, tone_findings, grammar_findings, llm_status="DISABLED"
            )

        try:
            prompt, _ = self._build_py10_prompt(
                draft_text,
                tone_findings,
                grammar_findings,
                evidence_references,
                context_dispute=context_dispute,
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY10_COMMUNICATION_IMPROVEMENT_SYSTEM_PROMPT,
                response_model=CommunicationImprovement,
            )
            parsed = (
                result
                if isinstance(result, CommunicationImprovement)
                else CommunicationImprovement.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message = self._error_details(exc)
            logger.warning(
                "LLM communication improvement unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_communication_improvement(
                draft_text,
                tone_findings,
                grammar_findings,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
            )

    def _fallback_communication_improvement(
        self,
        draft_text: str,
        tone_findings: list[Any],
        grammar_findings: list[Any],
        *,
        llm_status: LLMStatusType = "DISABLED",
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
    ) -> CommunicationImprovement:
        if llm_status == "UNAVAILABLE":
            return CommunicationImprovement(
                refined_draft=draft_text,
                tone_improvements=[],
                grammar_corrections=[],
                evidence_citations=[],
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        tone_notes = [f"Address tone note: {f.get('phrase', '')}" for f in tone_findings if isinstance(f, dict)]
        grammar_notes = [
            {"original": str(g.get("word", "")), "suggestion": str(g.get("suggestion", ""))}
            for g in grammar_findings
            if isinstance(g, dict)
        ]
        return CommunicationImprovement(
            refined_draft=draft_text,
            tone_improvements=tone_notes,
            grammar_corrections=grammar_notes,
            evidence_citations=[],
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )

    # --- PY-14: Similarity Explanation ---

    def _build_py14_prompt(
        self,
        current_dispute: dict[str, Any],
        similar_matches: list[dict[str, Any]],
        matching_attributes: list[dict[str, Any]],
    ) -> tuple[str, PHIRedactionSession]:
        redactor = PHIRedactionSession()
        safe_current = redactor.redact_dispute(current_dispute)
        safe_matches = redactor.redact_similar_matches(similar_matches)
        safe_attrs = redactor.redact_matching_attributes(matching_attributes)
        prompt = PY14_SIMILARITY_EXPLANATION_USER_PROMPT.format(
            current_dispute=sanitize_prompt_input(redactor.serialize(safe_current), max_chars=2000),
            similar_matches=sanitize_prompt_input(redactor.serialize(safe_matches), max_chars=2500),
            matching_attributes=sanitize_prompt_input(redactor.serialize(safe_attrs), max_chars=2000),
        )
        return prompt, redactor

    async def explain_dispute_similarity(
        self,
        current_dispute: dict[str, Any],
        similar_matches: list[dict[str, Any]],
        matching_attributes: list[dict[str, Any]],
    ) -> SimilarityExplanation:
        if not self.is_enabled or not similar_matches:
            return self._fallback_similarity_explanation(similar_matches, llm_status="DISABLED")

        try:
            prompt, _ = self._build_py14_prompt(current_dispute, similar_matches, matching_attributes)
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY14_SIMILARITY_EXPLANATION_SYSTEM_PROMPT,
                response_model=SimilarityExplanation,
            )
            parsed = (
                result
                if isinstance(result, SimilarityExplanation)
                else SimilarityExplanation.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning(
                "LLM similarity explanation unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_similarity_explanation(
                similar_matches,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    def explain_dispute_similarity_sync(
        self,
        current_dispute: dict[str, Any],
        similar_matches: list[dict[str, Any]],
        matching_attributes: list[dict[str, Any]],
    ) -> SimilarityExplanation:
        if not self.is_enabled or not similar_matches:
            return self._fallback_similarity_explanation(similar_matches, llm_status="DISABLED")

        try:
            prompt, _ = self._build_py14_prompt(current_dispute, similar_matches, matching_attributes)
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY14_SIMILARITY_EXPLANATION_SYSTEM_PROMPT,
                response_model=SimilarityExplanation,
            )
            parsed = (
                result
                if isinstance(result, SimilarityExplanation)
                else SimilarityExplanation.model_validate(result)
            )
            return self._stamp_redaction(parsed, redaction_applied=True)
        except Exception as exc:
            error_code, error_message, latency_ms, provider_name, model_name = self._error_details_with_meta(exc)
            logger.warning(
                "LLM similarity explanation unavailable code=%s error_type=%s",
                error_code,
                type(exc).__name__,
            )
            return self._fallback_similarity_explanation(
                similar_matches,
                llm_status="UNAVAILABLE",
                error_code=error_code,
                error_message=error_message,
                redaction_applied=True,
                latency_ms=latency_ms,
                provider=provider_name,
                model=model_name,
            )

    def _fallback_similarity_explanation(
        self,
        similar_matches: list[dict[str, Any]],
        *,
        llm_status: LLMStatusType = "DISABLED",
        error_code: str | None = None,
        error_message: str | None = None,
        redaction_applied: bool = False,
        latency_ms: float | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> SimilarityExplanation:
        resolved_provider = provider or self.config.provider
        resolved_model = model or self.config.model
        if llm_status == "UNAVAILABLE":
            rationale = (
                f"AI enrichment unavailable. Found {len(similar_matches)} similar historical disputes; "
                "deterministic similarity results were preserved without AI explanation."
                if similar_matches
                else "AI enrichment unavailable. No historical dispute matches exceeded the similarity threshold."
            )
            return SimilarityExplanation(
                similarity_rationale=rationale,
                key_matching_factors=[],
                historical_resolution_insights=[],
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                provider=resolved_provider,
                model=resolved_model,
                latency_ms=latency_ms,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        if not similar_matches:
            return SimilarityExplanation(
                similarity_rationale="No historical dispute matches exceeded the similarity threshold.",
                key_matching_factors=[],
                historical_resolution_insights=[],
                source="DETERMINISTIC_FALLBACK",
                llm_status=llm_status,
                provider=resolved_provider,
                model=resolved_model,
                latency_ms=latency_ms,
                ai_enrichment_available=False,
                error_code=error_code,
                error_message=error_message,
                redaction_applied=redaction_applied,
            )
        return SimilarityExplanation(
            similarity_rationale=f"Found {len(similar_matches)} similar historical disputes based on weighted attribute matching.",
            key_matching_factors=["Claim Type", "Provider", "Reason Code", "Service Code"],
            historical_resolution_insights=["Review past settlement patterns on matching claims."],
            source="DETERMINISTIC_FALLBACK",
            llm_status=llm_status,
            provider=resolved_provider,
            model=resolved_model,
            latency_ms=latency_ms,
            ai_enrichment_available=False,
            error_code=error_code,
            error_message=error_message,
            redaction_applied=redaction_applied,
        )


class SharedEmbeddingService:
    """Dedicated embedding service decoupled from chat/completion models."""

    def __init__(
        self,
        provider: BaseEmbeddingProvider | None = None,
        config: EmbeddingConfig | None = None,
    ) -> None:
        self.config = config or get_embedding_config()
        self.provider = provider if provider is not None else create_embedding_provider(self.config)

    @property
    def is_enabled(self) -> bool:
        return self.config.enabled

    def embed_texts_sync(self, texts: list[str]) -> EmbeddingBatchResult:
        if not self.is_enabled:
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self.config.provider,
                model=self.config.model,
                source="UNAVAILABLE",
                status="UNAVAILABLE",
                error_code="LLM_DISABLED",
                error_message="Embedding generation is disabled.",
            )
        try:
            return self.provider.embed_texts_sync(texts)
        except Exception as exc:
            code = exc.code if isinstance(exc, LLMProviderError) and exc.code in _SAFE_PROVIDER_ERROR_MESSAGES else "LLM_ERROR"
            logger.warning("Embedding generation failed code=%s error_type=%s", code, type(exc).__name__)
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self.config.provider,
                model=self.config.model,
                latency_ms=getattr(exc, "latency_ms", 0.0) or 0.0,
                source="UNAVAILABLE",
                status="UNAVAILABLE",
                error_code=code,
                error_message=_SAFE_PROVIDER_ERROR_MESSAGES[code],
            )

    async def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        if not self.is_enabled:
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self.config.provider,
                model=self.config.model,
                source="UNAVAILABLE",
                status="UNAVAILABLE",
                error_code="LLM_DISABLED",
                error_message="Embedding generation is disabled.",
            )
        try:
            return await self.provider.embed_texts(texts)
        except Exception as exc:
            code = exc.code if isinstance(exc, LLMProviderError) and exc.code in _SAFE_PROVIDER_ERROR_MESSAGES else "LLM_ERROR"
            logger.warning("Embedding generation failed code=%s error_type=%s", code, type(exc).__name__)
            return EmbeddingBatchResult(
                embeddings=[],
                dimensions=self.config.dimensions or 0,
                provider=self.config.provider,
                model=self.config.model,
                latency_ms=getattr(exc, "latency_ms", 0.0) or 0.0,
                source="UNAVAILABLE",
                status="UNAVAILABLE",
                error_code=code,
                error_message=_SAFE_PROVIDER_ERROR_MESSAGES[code],
            )


_shared_llm_service: SharedLLMService | None = None
_shared_embedding_service: SharedEmbeddingService | None = None


def get_shared_llm_service() -> SharedLLMService:
    """Return singleton or configured shared LLM service instance."""
    global _shared_llm_service
    if _shared_llm_service is None:
        _shared_llm_service = SharedLLMService()
    return _shared_llm_service


def set_shared_llm_service(service: SharedLLMService | None) -> None:
    """Explicitly override shared LLM service for testing."""
    global _shared_llm_service
    _shared_llm_service = service


def get_shared_embedding_service() -> SharedEmbeddingService:
    """Return singleton or configured shared embedding service instance."""
    global _shared_embedding_service
    if _shared_embedding_service is None:
        _shared_embedding_service = SharedEmbeddingService()
    return _shared_embedding_service


def set_shared_embedding_service(service: SharedEmbeddingService | None) -> None:
    """Explicitly override shared embedding service for testing."""
    global _shared_embedding_service
    _shared_embedding_service = service
