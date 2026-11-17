"""Shared LLM service providing fail-safe, structured LLM capabilities to agents."""

import logging
from typing import Any

from .llm_config import LLMConfig, get_llm_config
from .llm_prompts import (
    PY02_DOCUMENT_NARRATIVE_SYSTEM_PROMPT,
    PY02_DOCUMENT_NARRATIVE_USER_PROMPT,
    PY03_RECONCILIATION_EXPLANATION_SYSTEM_PROMPT,
    PY03_RECONCILIATION_EXPLANATION_USER_PROMPT,
    PY09_EVIDENCE_INTERPRETATION_SYSTEM_PROMPT,
    PY09_EVIDENCE_INTERPRETATION_USER_PROMPT,
    PY10_COMMUNICATION_IMPROVEMENT_SYSTEM_PROMPT,
    PY10_COMMUNICATION_IMPROVEMENT_USER_PROMPT,
    PY14_SIMILARITY_EXPLANATION_SYSTEM_PROMPT,
    PY14_SIMILARITY_EXPLANATION_USER_PROMPT,
    sanitize_prompt_input,
)
from .llm_provider import (
    BaseLLMProvider,
    LLMProviderError,
    MockLLMProvider,
    create_llm_provider,
)
from .llm_schemas import (
    CommunicationImprovement,
    DocumentNarrativeAnalysis,
    EvidenceNarrativeInterpretation,
    ReconciliationExplanation,
    SimilarityExplanation,
)

logger = logging.getLogger(__name__)


class SharedLLMService:
    """Centralized LLM service used selectively across Pre-IDR agents."""

    def __init__(self, provider: BaseLLMProvider | None = None, config: LLMConfig | None = None):
        self.config = config or get_llm_config()
        self.provider = provider or create_llm_provider(self.config)

    @property
    def is_enabled(self) -> bool:
        return self.config.enabled

    # --- PY-02: Document Narrative Analysis ---

    async def analyze_document_narrative(
        self,
        filename: str,
        document_text: str,
        extracted_fields: dict[str, Any],
    ) -> DocumentNarrativeAnalysis:
        if not self.is_enabled:
            return self._fallback_document_narrative(filename, extracted_fields)

        try:
            safe_text = sanitize_prompt_input(document_text, max_chars=3000)
            prompt = PY02_DOCUMENT_NARRATIVE_USER_PROMPT.format(
                filename=filename,
                extracted_fields=str(extracted_fields),
                document_text=safe_text,
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_NARRATIVE_SYSTEM_PROMPT,
                response_model=DocumentNarrativeAnalysis,
            )
            if isinstance(result, DocumentNarrativeAnalysis):
                return result
            return DocumentNarrativeAnalysis.model_validate(result)
        except Exception as exc:
            logger.warning("LLM document narrative analysis failed, using fallback: %s", type(exc).__name__)
            return self._fallback_document_narrative(filename, extracted_fields)

    def analyze_document_narrative_sync(
        self,
        filename: str,
        document_text: str,
        extracted_fields: dict[str, Any],
    ) -> DocumentNarrativeAnalysis:
        if not self.is_enabled:
            return self._fallback_document_narrative(filename, extracted_fields)

        try:
            safe_text = sanitize_prompt_input(document_text, max_chars=3000)
            prompt = PY02_DOCUMENT_NARRATIVE_USER_PROMPT.format(
                filename=filename,
                extracted_fields=str(extracted_fields),
                document_text=safe_text,
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY02_DOCUMENT_NARRATIVE_SYSTEM_PROMPT,
                response_model=DocumentNarrativeAnalysis,
            )
            if isinstance(result, DocumentNarrativeAnalysis):
                return result
            return DocumentNarrativeAnalysis.model_validate(result)
        except Exception as exc:
            logger.warning("LLM document narrative analysis failed, using fallback: %s", type(exc).__name__)
            return self._fallback_document_narrative(filename, extracted_fields)

    def _fallback_document_narrative(
        self, filename: str, extracted_fields: dict[str, Any]
    ) -> DocumentNarrativeAnalysis:
        doc_type = extracted_fields.get("document_type", "Document")
        return DocumentNarrativeAnalysis(
            summary=f"Deterministic narrative review of {doc_type} '{filename}' with {len(extracted_fields)} extracted fields.",
            identified_clauses=[f"{k}: {v}" for k, v in list(extracted_fields.items())[:3] if v],
            narrative_discrepancies=[],
            confidence=0.85,
            source="DETERMINISTIC_FALLBACK",
        )

    # --- PY-03: Reconciliation Discrepancy Explanation ---

    async def explain_reconciliation_discrepancies(
        self,
        dispute_data: dict[str, Any],
        document_fields: dict[str, Any],
        discrepancies: list[dict[str, Any]],
    ) -> ReconciliationExplanation:
        if not self.is_enabled or not discrepancies:
            return self._fallback_reconciliation_explanation(discrepancies)

        try:
            prompt = PY03_RECONCILIATION_EXPLANATION_USER_PROMPT.format(
                dispute_data=sanitize_prompt_input(str(dispute_data)),
                document_fields=sanitize_prompt_input(str(document_fields)),
                discrepancies=sanitize_prompt_input(str(discrepancies)),
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY03_RECONCILIATION_EXPLANATION_SYSTEM_PROMPT,
                response_model=ReconciliationExplanation,
            )
            if isinstance(result, ReconciliationExplanation):
                return result
            return ReconciliationExplanation.model_validate(result)
        except Exception as exc:
            logger.warning("LLM reconciliation explanation failed, using fallback: %s", type(exc).__name__)
            return self._fallback_reconciliation_explanation(discrepancies)

    def explain_reconciliation_discrepancies_sync(
        self,
        dispute_data: dict[str, Any],
        document_fields: dict[str, Any],
        discrepancies: list[dict[str, Any]],
    ) -> ReconciliationExplanation:
        if not self.is_enabled or not discrepancies:
            return self._fallback_reconciliation_explanation(discrepancies)

        try:
            prompt = PY03_RECONCILIATION_EXPLANATION_USER_PROMPT.format(
                dispute_data=sanitize_prompt_input(str(dispute_data)),
                document_fields=sanitize_prompt_input(str(document_fields)),
                discrepancies=sanitize_prompt_input(str(discrepancies)),
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY03_RECONCILIATION_EXPLANATION_SYSTEM_PROMPT,
                response_model=ReconciliationExplanation,
            )
            if isinstance(result, ReconciliationExplanation):
                return result
            return ReconciliationExplanation.model_validate(result)
        except Exception as exc:
            logger.warning("LLM reconciliation explanation failed, using fallback: %s", type(exc).__name__)
            return self._fallback_reconciliation_explanation(discrepancies)

    def _fallback_reconciliation_explanation(
        self, discrepancies: list[dict[str, Any]]
    ) -> ReconciliationExplanation:
        if not discrepancies:
            return ReconciliationExplanation(
                summary_explanation="No reconciliation discrepancies identified between intake and documents.",
                discrepancy_reasons=[],
                suggested_focus_areas=[],
                source="DETERMINISTIC_FALLBACK",
            )
        reasons = []
        for disc in discrepancies:
            field = disc.get("field", "amount")
            reasons.append({
                "field": field,
                "explanation": f"Discrepancy detected in field '{field}': dispute value differs from document value.",
            })
        return ReconciliationExplanation(
            summary_explanation=f"Deterministic reconciliation detected {len(discrepancies)} field discrepancy(ies).",
            discrepancy_reasons=reasons,
            suggested_focus_areas=[f"Verify source document for field '{d.get('field')}'" for d in discrepancies[:3]],
            source="DETERMINISTIC_FALLBACK",
        )

    # --- PY-09: Evidence Interpretation ---

    async def interpret_narrative_evidence(
        self,
        dispute_data: dict[str, Any],
        available_evidence: list[Any],
        missing_evidence: list[str],
        findings: list[Any],
    ) -> EvidenceNarrativeInterpretation:
        if not self.is_enabled:
            return self._fallback_evidence_interpretation(available_evidence, missing_evidence)

        try:
            prompt = PY09_EVIDENCE_INTERPRETATION_USER_PROMPT.format(
                dispute_data=sanitize_prompt_input(str(dispute_data)),
                available_evidence=sanitize_prompt_input(str(available_evidence)),
                missing_evidence=sanitize_prompt_input(str(missing_evidence)),
                findings=sanitize_prompt_input(str(findings)),
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY09_EVIDENCE_INTERPRETATION_SYSTEM_PROMPT,
                response_model=EvidenceNarrativeInterpretation,
            )
            if isinstance(result, EvidenceNarrativeInterpretation):
                return result
            return EvidenceNarrativeInterpretation.model_validate(result)
        except Exception as exc:
            logger.warning("LLM evidence interpretation failed, using fallback: %s", type(exc).__name__)
            return self._fallback_evidence_interpretation(available_evidence, missing_evidence)

    def interpret_narrative_evidence_sync(
        self,
        dispute_data: dict[str, Any],
        available_evidence: list[Any],
        missing_evidence: list[str],
        findings: list[Any],
    ) -> EvidenceNarrativeInterpretation:
        if not self.is_enabled:
            return self._fallback_evidence_interpretation(available_evidence, missing_evidence)

        try:
            prompt = PY09_EVIDENCE_INTERPRETATION_USER_PROMPT.format(
                dispute_data=sanitize_prompt_input(str(dispute_data)),
                available_evidence=sanitize_prompt_input(str(available_evidence)),
                missing_evidence=sanitize_prompt_input(str(missing_evidence)),
                findings=sanitize_prompt_input(str(findings)),
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY09_EVIDENCE_INTERPRETATION_SYSTEM_PROMPT,
                response_model=EvidenceNarrativeInterpretation,
            )
            if isinstance(result, EvidenceNarrativeInterpretation):
                return result
            return EvidenceNarrativeInterpretation.model_validate(result)
        except Exception as exc:
            logger.warning("LLM evidence interpretation failed, using fallback: %s", type(exc).__name__)
            return self._fallback_evidence_interpretation(available_evidence, missing_evidence)

    def _fallback_evidence_interpretation(
        self, available_evidence: list[Any], missing_evidence: list[str]
    ) -> EvidenceNarrativeInterpretation:
        return EvidenceNarrativeInterpretation(
            clinical_summary=f"Package includes {len(available_evidence)} evidence item(s).",
            coverage_context="Evidence evaluated against applicable payer coverage and QPA guidelines.",
            inconsistency_notes=[],
            suggested_clarifications=[f"Request missing documentation: {item}" for item in missing_evidence],
            source="DETERMINISTIC_FALLBACK",
        )

    # --- PY-10: Communication Improvement ---

    async def improve_communication_draft(
        self,
        draft_text: str,
        tone_findings: list[Any],
        grammar_findings: list[Any],
        evidence_references: list[Any],
    ) -> CommunicationImprovement:
        if not self.is_enabled or not draft_text:
            return self._fallback_communication_improvement(draft_text, tone_findings, grammar_findings)

        try:
            prompt = PY10_COMMUNICATION_IMPROVEMENT_USER_PROMPT.format(
                draft_text=sanitize_prompt_input(draft_text),
                tone_findings=sanitize_prompt_input(str(tone_findings)),
                grammar_findings=sanitize_prompt_input(str(grammar_findings)),
                evidence_references=sanitize_prompt_input(str(evidence_references)),
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY10_COMMUNICATION_IMPROVEMENT_SYSTEM_PROMPT,
                response_model=CommunicationImprovement,
            )
            if isinstance(result, CommunicationImprovement):
                return result
            return CommunicationImprovement.model_validate(result)
        except Exception as exc:
            logger.warning("LLM communication improvement failed, using fallback: %s", type(exc).__name__)
            return self._fallback_communication_improvement(draft_text, tone_findings, grammar_findings)

    def improve_communication_draft_sync(
        self,
        draft_text: str,
        tone_findings: list[Any],
        grammar_findings: list[Any],
        evidence_references: list[Any],
    ) -> CommunicationImprovement:
        if not self.is_enabled or not draft_text:
            return self._fallback_communication_improvement(draft_text, tone_findings, grammar_findings)

        try:
            prompt = PY10_COMMUNICATION_IMPROVEMENT_USER_PROMPT.format(
                draft_text=sanitize_prompt_input(draft_text),
                tone_findings=sanitize_prompt_input(str(tone_findings)),
                grammar_findings=sanitize_prompt_input(str(grammar_findings)),
                evidence_references=sanitize_prompt_input(str(evidence_references)),
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY10_COMMUNICATION_IMPROVEMENT_SYSTEM_PROMPT,
                response_model=CommunicationImprovement,
            )
            if isinstance(result, CommunicationImprovement):
                return result
            return CommunicationImprovement.model_validate(result)
        except Exception as exc:
            logger.warning("LLM communication improvement failed, using fallback: %s", type(exc).__name__)
            return self._fallback_communication_improvement(draft_text, tone_findings, grammar_findings)

    def _fallback_communication_improvement(
        self, draft_text: str, tone_findings: list[Any], grammar_findings: list[Any]
    ) -> CommunicationImprovement:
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
        )

    # --- PY-14: Similarity Explanation ---

    async def explain_dispute_similarity(
        self,
        current_dispute: dict[str, Any],
        similar_matches: list[dict[str, Any]],
        matching_attributes: list[dict[str, Any]],
    ) -> SimilarityExplanation:
        if not self.is_enabled or not similar_matches:
            return self._fallback_similarity_explanation(similar_matches)

        try:
            prompt = PY14_SIMILARITY_EXPLANATION_USER_PROMPT.format(
                current_dispute=sanitize_prompt_input(str(current_dispute)),
                similar_matches=sanitize_prompt_input(str(similar_matches)),
                matching_attributes=sanitize_prompt_input(str(matching_attributes)),
            )
            result = await self.provider.generate_structured(
                prompt=prompt,
                system_prompt=PY14_SIMILARITY_EXPLANATION_SYSTEM_PROMPT,
                response_model=SimilarityExplanation,
            )
            if isinstance(result, SimilarityExplanation):
                return result
            return SimilarityExplanation.model_validate(result)
        except Exception as exc:
            logger.warning("LLM similarity explanation failed, using fallback: %s", type(exc).__name__)
            return self._fallback_similarity_explanation(similar_matches)

    def explain_dispute_similarity_sync(
        self,
        current_dispute: dict[str, Any],
        similar_matches: list[dict[str, Any]],
        matching_attributes: list[dict[str, Any]],
    ) -> SimilarityExplanation:
        if not self.is_enabled or not similar_matches:
            return self._fallback_similarity_explanation(similar_matches)

        try:
            prompt = PY14_SIMILARITY_EXPLANATION_USER_PROMPT.format(
                current_dispute=sanitize_prompt_input(str(current_dispute)),
                similar_matches=sanitize_prompt_input(str(similar_matches)),
                matching_attributes=sanitize_prompt_input(str(matching_attributes)),
            )
            result = self.provider.generate_structured_sync(
                prompt=prompt,
                system_prompt=PY14_SIMILARITY_EXPLANATION_SYSTEM_PROMPT,
                response_model=SimilarityExplanation,
            )
            if isinstance(result, SimilarityExplanation):
                return result
            return SimilarityExplanation.model_validate(result)
        except Exception as exc:
            logger.warning("LLM similarity explanation failed, using fallback: %s", type(exc).__name__)
            return self._fallback_similarity_explanation(similar_matches)

    def _fallback_similarity_explanation(
        self, similar_matches: list[dict[str, Any]]
    ) -> SimilarityExplanation:
        if not similar_matches:
            return SimilarityExplanation(
                similarity_rationale="No historical dispute matches exceeded the similarity threshold.",
                key_matching_factors=[],
                historical_resolution_insights=[],
                source="DETERMINISTIC_FALLBACK",
            )
        return SimilarityExplanation(
            similarity_rationale=f"Found {len(similar_matches)} similar historical disputes based on weighted attribute matching.",
            key_matching_factors=["Claim Type", "Provider", "Reason Code", "Service Code"],
            historical_resolution_insights=["Review past settlement patterns on matching claims."],
            source="DETERMINISTIC_FALLBACK",
        )


_shared_llm_service: SharedLLMService | None = None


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
