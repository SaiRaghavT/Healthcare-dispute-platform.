"""Structured Pydantic schemas and strict OpenAI JSON schemas for LLM outputs."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


LLMStatusType = Literal["SUCCEEDED", "DISABLED", "MOCK", "UNAVAILABLE"]


class DocumentNarrativeAnalysis(BaseModel):
    """Structured narrative analysis for PY-02 document understanding."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    identified_clauses: list[str] = Field(default_factory=list)
    narrative_discrepancies: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=0.9)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class ReconciliationExplanation(BaseModel):
    """Discrepancy explanation for PY-03 claim reconciliation."""

    model_config = ConfigDict(extra="forbid")

    summary_explanation: str
    discrepancy_reasons: list[dict[str, Any]] = Field(default_factory=list)
    suggested_focus_areas: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class EvidenceNarrativeInterpretation(BaseModel):
    """Narrative interpretation of evidence for PY-09."""

    model_config = ConfigDict(extra="forbid")

    clinical_summary: str
    coverage_context: str
    inconsistency_notes: list[str] = Field(default_factory=list)
    suggested_clarifications: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class CommunicationImprovement(BaseModel):
    """Draft improvement suggestions for PY-10 communication quality."""

    model_config = ConfigDict(extra="forbid")

    refined_draft: str | None = None
    tone_improvements: list[str] = Field(default_factory=list)
    grammar_corrections: list[dict[str, str]] = Field(default_factory=list)
    evidence_citations: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class SimilarityExplanation(BaseModel):
    """Explanations for PY-14 historical dispute similarity."""

    model_config = ConfigDict(extra="forbid")

    similarity_rationale: str
    key_matching_factors: list[str] = Field(default_factory=list)
    historical_resolution_insights: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


_OPENAI_STRICT_SCHEMAS: dict[type[BaseModel], dict[str, Any]] = {
    DocumentNarrativeAnalysis: {
        "name": "document_narrative_analysis",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
                "identified_clauses": {"type": "array", "items": {"type": "string"}},
                "narrative_discrepancies": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number"},
            },
            "required": [
                "summary",
                "identified_clauses",
                "narrative_discrepancies",
                "confidence",
            ],
        },
    },
    ReconciliationExplanation: {
        "name": "reconciliation_explanation",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary_explanation": {"type": "string"},
                "discrepancy_reasons": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "field": {"type": "string"},
                            "explanation": {"type": "string"},
                        },
                        "required": ["field", "explanation"],
                    },
                },
                "suggested_focus_areas": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "summary_explanation",
                "discrepancy_reasons",
                "suggested_focus_areas",
            ],
        },
    },
    EvidenceNarrativeInterpretation: {
        "name": "evidence_narrative_interpretation",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "clinical_summary": {"type": "string"},
                "coverage_context": {"type": "string"},
                "inconsistency_notes": {"type": "array", "items": {"type": "string"}},
                "suggested_clarifications": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "clinical_summary",
                "coverage_context",
                "inconsistency_notes",
                "suggested_clarifications",
            ],
        },
    },
    CommunicationImprovement: {
        "name": "communication_improvement",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "refined_draft": {"type": ["string", "null"]},
                "tone_improvements": {"type": "array", "items": {"type": "string"}},
                "grammar_corrections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "original": {"type": "string"},
                            "suggestion": {"type": "string"},
                        },
                        "required": ["original", "suggestion"],
                    },
                },
                "evidence_citations": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "refined_draft",
                "tone_improvements",
                "grammar_corrections",
                "evidence_citations",
            ],
        },
    },
    SimilarityExplanation: {
        "name": "similarity_explanation",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "similarity_rationale": {"type": "string"},
                "key_matching_factors": {"type": "array", "items": {"type": "string"}},
                "historical_resolution_insights": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": [
                "similarity_rationale",
                "key_matching_factors",
                "historical_resolution_insights",
            ],
        },
    },
}


def build_openai_response_format(response_model: type[BaseModel] | None) -> dict[str, Any] | None:
    """Build OpenAI Chat Completions response_format using strict JSON Schema where available."""
    if response_model is None:
        return None
    strict_spec = _OPENAI_STRICT_SCHEMAS.get(response_model)
    if strict_spec is not None:
        return {"type": "json_schema", "json_schema": strict_spec}
    return {"type": "json_object"}
