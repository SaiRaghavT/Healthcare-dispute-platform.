"""Structured Pydantic schemas and strict JSON schemas for AI provider outputs."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


LLMStatusType = Literal["SUCCEEDED", "DISABLED", "MOCK", "UNAVAILABLE"]
DocumentTypeLiteral = Literal[
    "EOB",
    "ERA",
    "CLAIM_FORM",
    "MEDICAL_RECORD",
    "CLINICAL_NOTES",
    "APPEAL_LETTER",
    "UNKNOWN",
]


class DocumentNarrativeAnalysis(BaseModel):
    """Structured narrative analysis for PY-02 document understanding."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    identified_clauses: list[str] = Field(default_factory=list)
    narrative_discrepancies: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=0.9)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class AIDocumentClassificationResult(BaseModel):
    """Structured AI classification output for PY-02."""

    model_config = ConfigDict(extra="forbid")

    document_type: DocumentTypeLiteral
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    key_indicators: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class AIExtractedFieldItem(BaseModel):
    """Single extracted dispute field returned by AI with confidence and verbatim quote."""

    model_config = ConfigDict(extra="forbid")

    field_name: Literal[
        "claim_id",
        "member_id",
        "provider_id",
        "service_date",
        "billed_amount",
        "allowed_amount",
        "paid_amount",
        "diagnosis_codes",
        "procedure_codes",
    ]
    value: str | None = None
    values: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    source_quote: str = ""


class AIDocumentExtractionResult(BaseModel):
    """Structured AI extraction output for PY-02."""

    model_config = ConfigDict(extra="forbid")

    extracted_fields: list[AIExtractedFieldItem] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    overall_confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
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
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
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
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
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
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class AICommunicationDimensionScore(BaseModel):
    """Individual communication quality dimension score from AI evaluation."""

    model_config = ConfigDict(extra="forbid")

    dimension: Literal[
        "clarity_readability",
        "professional_tone",
        "relevance_to_dispute",
        "completeness",
        "consistency_with_dispute",
    ]
    score: float = Field(ge=0.0, le=100.0)
    explanation: str


class AICommunicationIssue(BaseModel):
    """Specific quality, tone, ambiguity, or contradiction issue identified by AI."""

    model_config = ConfigDict(extra="forbid")

    category: str
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    quote: str = ""
    explanation: str


class AICommunicationEvaluationResult(BaseModel):
    """Comprehensive LLM-based communication quality evaluation for PY-10."""

    model_config = ConfigDict(extra="forbid")

    quality_score: float = Field(ge=0.0, le=100.0)
    dimensions: list[AICommunicationDimensionScore] = Field(default_factory=list)
    tone_assessment: str
    identified_issues: list[AICommunicationIssue] = Field(default_factory=list)
    ambiguous_or_contradictory_statements: list[AICommunicationIssue] = Field(
        default_factory=list
    )
    suggested_improvements: list[str] = Field(default_factory=list)
    explanation: str
    refined_draft: str | None = None
    human_review_required: Literal[True] = True
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
    llm_status: LLMStatusType = "MOCK"
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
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
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
    ai_enrichment_available: bool = True
    error_code: str | None = None
    error_message: str | None = None
    redaction_applied: bool = False


class EmbeddingBatchResult(BaseModel):
    """Structured result from the dedicated embedding provider interface."""

    model_config = ConfigDict(extra="forbid")

    embeddings: list[list[float]]
    dimensions: int
    provider: str
    model: str
    latency_ms: float = 0.0
    source: Literal["EMBEDDING_MOCK", "EMBEDDING_PROVIDER", "UNAVAILABLE"] = "EMBEDDING_PROVIDER"
    status: Literal["SUCCEEDED", "MOCK", "UNAVAILABLE"] = "SUCCEEDED"
    error_code: str | None = None
    error_message: str | None = None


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
    AIDocumentClassificationResult: {
        "name": "ai_document_classification",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "document_type": {
                    "type": "string",
                    "enum": [
                        "EOB",
                        "ERA",
                        "CLAIM_FORM",
                        "MEDICAL_RECORD",
                        "CLINICAL_NOTES",
                        "APPEAL_LETTER",
                        "UNKNOWN",
                    ],
                },
                "confidence": {"type": "number"},
                "rationale": {"type": "string"},
                "key_indicators": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["document_type", "confidence", "rationale", "key_indicators"],
        },
    },
    AIDocumentExtractionResult: {
        "name": "ai_document_extraction",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "extracted_fields": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "field_name": {
                                "type": "string",
                                "enum": [
                                    "claim_id",
                                    "member_id",
                                    "provider_id",
                                    "service_date",
                                    "billed_amount",
                                    "allowed_amount",
                                    "paid_amount",
                                    "diagnosis_codes",
                                    "procedure_codes",
                                ],
                            },
                            "value": {"type": ["string", "null"]},
                            "values": {"type": "array", "items": {"type": "string"}},
                            "confidence": {"type": "number"},
                            "source_quote": {"type": "string"},
                        },
                        "required": [
                            "field_name",
                            "value",
                            "values",
                            "confidence",
                            "source_quote",
                        ],
                    },
                },
                "uncertainties": {"type": "array", "items": {"type": "string"}},
                "overall_confidence": {"type": "number"},
            },
            "required": ["extracted_fields", "uncertainties", "overall_confidence"],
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
    AICommunicationEvaluationResult: {
        "name": "ai_communication_evaluation",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "quality_score": {"type": "number"},
                "dimensions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "dimension": {
                                "type": "string",
                                "enum": [
                                    "clarity_readability",
                                    "professional_tone",
                                    "relevance_to_dispute",
                                    "completeness",
                                    "consistency_with_dispute",
                                ],
                            },
                            "score": {"type": "number"},
                            "explanation": {"type": "string"},
                        },
                        "required": ["dimension", "score", "explanation"],
                    },
                },
                "tone_assessment": {"type": "string"},
                "identified_issues": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "category": {"type": "string"},
                            "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
                            "quote": {"type": "string"},
                            "explanation": {"type": "string"},
                        },
                        "required": ["category", "severity", "quote", "explanation"],
                    },
                },
                "ambiguous_or_contradictory_statements": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "category": {"type": "string"},
                            "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
                            "quote": {"type": "string"},
                            "explanation": {"type": "string"},
                        },
                        "required": ["category", "severity", "quote", "explanation"],
                    },
                },
                "suggested_improvements": {"type": "array", "items": {"type": "string"}},
                "explanation": {"type": "string"},
                "refined_draft": {"type": ["string", "null"]},
            },
            "required": [
                "quality_score",
                "dimensions",
                "tone_assessment",
                "identified_issues",
                "ambiguous_or_contradictory_statements",
                "suggested_improvements",
                "explanation",
                "refined_draft",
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


def get_schema_instruction(response_model: type[BaseModel] | None) -> str | None:
    """Return JSON schema instructions for providers using json_object mode (e.g. Grok)."""
    if response_model is None:
        return None
    spec = _OPENAI_STRICT_SCHEMAS.get(response_model)
    if spec is None:
        return None
    import json
    return (
        "Respond strictly with a single JSON object matching this schema name and structure: "
        + json.dumps(spec["schema"], separators=(",", ":"))
    )
