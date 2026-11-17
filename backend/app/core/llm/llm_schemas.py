"""Structured Pydantic schemas for LLM provider outputs."""

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class DocumentNarrativeAnalysis(BaseModel):
    """Structured narrative analysis for PY-02 document understanding."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    identified_clauses: list[str] = Field(default_factory=list)
    narrative_discrepancies: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=0.9)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"


class ReconciliationExplanation(BaseModel):
    """Discrepancy explanation for PY-03 claim reconciliation."""

    model_config = ConfigDict(extra="forbid")

    summary_explanation: str
    discrepancy_reasons: list[dict[str, Any]] = Field(default_factory=list)
    suggested_focus_areas: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"


class EvidenceNarrativeInterpretation(BaseModel):
    """Narrative interpretation of evidence for PY-09."""

    model_config = ConfigDict(extra="forbid")

    clinical_summary: str
    coverage_context: str
    inconsistency_notes: list[str] = Field(default_factory=list)
    suggested_clarifications: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"


class CommunicationImprovement(BaseModel):
    """Draft improvement suggestions for PY-10 communication quality."""

    model_config = ConfigDict(extra="forbid")

    refined_draft: str | None = None
    tone_improvements: list[str] = Field(default_factory=list)
    grammar_corrections: list[dict[str, str]] = Field(default_factory=list)
    evidence_citations: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"


class SimilarityExplanation(BaseModel):
    """Explanations for PY-14 historical dispute similarity."""

    model_config = ConfigDict(extra="forbid")

    similarity_rationale: str
    key_matching_factors: list[str] = Field(default_factory=list)
    historical_resolution_insights: list[str] = Field(default_factory=list)
    source: Literal["LLM_MOCK", "LLM_PROVIDER", "DETERMINISTIC_FALLBACK"] = "LLM_MOCK"
