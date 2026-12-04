from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QPAValidationInput(AgentInput):
    dispute: dict[str, Any]
    document_result: dict[str, Any] | None = None
    document_results: list[Any] | None = None
    reconciliation_result: dict[str, Any] | None = None
    validation_result: dict[str, Any] | None = None
    payment_validation_result: dict[str, Any] | None = None
    qpa_input: dict[str, Any] | None = None
    qpa_rules: dict[str, Any] | None = None


class QPAValidationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: Literal["PY-05"] = "PY-05"
    agent_name: Literal["QPA Validation"] = "QPA Validation"
    status: Literal["VALIDATED", "FLAGGED", "UNABLE_TO_VALIDATE", "NEEDS_REVIEW"]
    review_required: bool
    dispute_id: str | None = None
    claim_id: str | None = None
    supplied_qpa: Decimal | None = None
    validated_qpa: Decimal | None = None
    validation_checks: list[dict[str, Any]] = Field(default_factory=list)
    discrepancies: list[dict[str, Any]] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    methodology_reference: dict[str, Any] = Field(default_factory=dict)
    explanation: str
    confidence: float | None = None
    limitations: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    upstream_references: dict[str, Any] = Field(default_factory=dict)
    executed_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    configuration_governance: dict[str, Any] | None = None


class EligibilityPathwayInput(AgentInput):
    dispute: dict[str, Any]
    document_result: dict[str, Any] | None = None
    document_results: list[Any] | None = None
    reconciliation_result: dict[str, Any] | None = None
    validation_result: dict[str, Any] | None = None
    qpa_validation_result: dict[str, Any] | None = None
    payment_validation_result: dict[str, Any] | None = None
    eligibility_input: dict[str, Any] | None = None
    eligibility_rules: dict[str, Any] | None = None


class EligibilityPathwayResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: Literal["PY-07"] = "PY-07"
    agent_name: Literal["Eligibility & Pathway"] = "Eligibility & Pathway"
    status: Literal[
        "ELIGIBLE",
        "INELIGIBLE",
        "ALTERNATIVE_PATHWAY",
        "UNABLE_TO_DETERMINE",
        "NEEDS_REVIEW",
    ]
    review_required: bool
    dispute_id: str | None = None
    claim_id: str | None = None
    dispute_type: str
    is_payment_disagreement: bool | None = None
    coverage_context: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility: Literal[
        "ELIGIBLE",
        "INELIGIBLE",
        "INDETERMINATE",
        "PENDING_REVIEW",
    ]
    selected_pathway: str
    eligibility_conditions: list[dict[str, Any]] = Field(default_factory=list)
    failed_conditions: list[dict[str, Any]] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    applicable_exclusions: list[dict[str, Any]] = Field(default_factory=list)
    rule_references: list[dict[str, Any]] = Field(default_factory=list)
    explanation: str
    confidence: float | None = None
    limitations: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    upstream_references: dict[str, Any] = Field(default_factory=dict)
    executed_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    configuration_governance: dict[str, Any] | None = None


class DeadlineComplianceInput(AgentInput):
    dispute: dict[str, Any]
    document_result: dict[str, Any] | None = None
    document_results: list[Any] | None = None
    reconciliation_result: dict[str, Any] | None = None
    validation_result: dict[str, Any] | None = None
    qpa_validation_result: dict[str, Any] | None = None
    payment_validation_result: dict[str, Any] | None = None
    eligibility_pathway_result: dict[str, Any] | None = None
    deadline_input: dict[str, Any] | None = None
    deadline_rules: dict[str, Any] | None = None
    crm_events: list[dict[str, Any]] | None = None


class DeadlineRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deadline_id: str
    deadline_name: str
    stage: str
    trigger_event: str
    trigger_date: str | None = None
    due_date: str | None = None
    calculation_method: Literal[
        "CALENDAR_DAYS", "BUSINESS_DAYS", "EXPLICIT_DATE", "NOT_CONFIGURED"
    ]
    offset_value: int | None = None
    rule_id: str
    rule_version: str
    rule_effective_date: str | None = None
    rule_provenance: Literal["CONFIGURED", "NOT_CONFIGURED"]
    status: Literal[
        "UPCOMING",
        "DUE_SOON",
        "OVERDUE",
        "COMPLETED",
        "NOT_APPLICABLE",
        "UNABLE_TO_CALCULATE",
    ]
    completed_at: str | None = None
    remaining_days: int | None = None
    overdue_days: int | None = None
    timezone: str
    explanation: str
    recommended_action: str | None = None
    calculation_inputs: dict[str, Any] = Field(default_factory=dict)


class DeadlineComplianceResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: Literal["PY-08"] = "PY-08"
    agent_name: Literal["Deadline & Compliance"] = "Deadline & Compliance"
    status: Literal[
        "COMPLETED",
        "NEEDS_ATTENTION",
        "OVERDUE",
        "UNABLE_TO_CALCULATE",
        "NEEDS_REVIEW",
    ]
    review_required: bool
    dispute_id: str | None = None
    claim_id: str | None = None
    selected_pathway: str | None = None
    eligibility_reference: dict[str, Any] = Field(default_factory=dict)
    deadlines: list[dict[str, Any]] = Field(default_factory=list)
    upcoming_deadlines: list[dict[str, Any]] = Field(default_factory=list)
    overdue_deadlines: list[dict[str, Any]] = Field(default_factory=list)
    completed_deadlines: list[dict[str, Any]] = Field(default_factory=list)
    compliance_findings: list[dict[str, Any]] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    rule_references: list[dict[str, Any]] = Field(default_factory=list)
    explanation: str
    recommended_actions: list[str] = Field(default_factory=list)
    upstream_references: dict[str, Any] = Field(default_factory=dict)
    executed_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    configuration_governance: dict[str, Any] | None = None


class EvidenceReadinessInput(AgentInput):
    dispute: dict[str, Any]
    document_result: dict[str, Any] = Field(default_factory=dict)
    document_results: list[Any] | None = None
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    evidence_rules: dict[str, list[str]] = Field(default_factory=dict)
    evidence_rule_source: Literal[
        "CONFIGURED", "SYNTHETIC_DEMO", "NOT_CONFIGURED"
    ] | None = None


class EvidenceReadinessResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: Literal["PY-09"] = "PY-09"
    readiness_status: Literal[
        "READY", "INCOMPLETE", "REVIEW_REQUIRED", "NOT_ASSESSED"
    ]
    evidence_rule_source: Literal[
        "CONFIGURED", "SYNTHETIC_DEMO", "NOT_CONFIGURED"
    ] = "NOT_CONFIGURED"
    evidence_score: float | None = None
    available_evidence: list[dict[str, Any]] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    inconclusive_evidence: list[dict[str, Any]] = Field(default_factory=list)
    conflicting_evidence: list[dict[str, Any]] = Field(default_factory=list)
    review_required: bool
    findings: list[dict[str, Any]] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    source_references: list[dict[str, Any]] = Field(default_factory=list)
    narrative_interpretation: dict[str, Any] | None = None
    ai_enrichment: dict[str, Any] | None = None
    configuration_governance: dict[str, Any] | None = None


class CommunicationQualityInput(AgentInput):
    dispute: dict[str, Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    evidence_readiness_result: dict[str, Any]
    communication_draft: str | None = None
    generate_communication_draft: bool = False
    communication_template: Literal[
        "GENERAL_REVIEW",
        "MISSING_INFORMATION",
        "SUPPORTING_DOCUMENTATION",
        "CLAIM_PAYMENT_DISCREPANCY",
        "EVIDENCE_CLARIFICATION",
        "DISPUTE_STATUS",
        "INTERNAL_REVIEWER_SUMMARY",
    ] = "GENERAL_REVIEW"
    required_information: list[str] = Field(default_factory=list)
    max_sentence_words: int | None = Field(default=None, ge=1, le=200)
    tone_review_terms: list[str] = Field(default_factory=list)


class CommunicationQualityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: Literal["PY-10"] = "PY-10"
    communication_status: Literal["NO_DRAFT", "REVIEW_REQUIRED"]
    clarity_score: float | None = None
    completeness_score: float | None = None
    quality_score: float | None = None
    tone_assessment: str
    evaluation_dimensions: list[dict[str, Any]] = Field(default_factory=list)
    identified_issues: list[dict[str, Any]] = Field(default_factory=list)
    explanation: str | None = None
    missing_information: list[str] = Field(default_factory=list)
    contradictions: list[dict[str, Any]] = Field(default_factory=list)
    unsupported_statements: list[dict[str, Any]] = Field(default_factory=list)
    ambiguous_statements: list[dict[str, Any]] = Field(default_factory=list)
    tone_findings: list[dict[str, Any]] = Field(default_factory=list)
    terminology_findings: list[dict[str, Any]] = Field(default_factory=list)
    grammar_findings: list[dict[str, Any]] = Field(default_factory=list)
    upstream_findings: list[dict[str, Any]] = Field(default_factory=list)
    source_references: list[dict[str, Any]] = Field(default_factory=list)
    suggested_improvements: list[str] = Field(default_factory=list)
    suggested_corrections: list[dict[str, Any]] = Field(default_factory=list)
    template_used: str | None = None
    generated_draft: str | None = None
    original_draft: str | None = None
    human_review_required: bool = True
    evaluated_checks: list[dict[str, Any]] = Field(default_factory=list)
    ai_evaluation: dict[str, Any] | None = None
    suggested_draft_improvement: dict[str, Any] | None = None
    ai_execution: dict[str, Any] | None = None
    ai_enrichment: dict[str, Any] | None = None


class SimilarDisputeInput(AgentInput):
    dispute: dict[str, Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any] = Field(default_factory=dict)
    payment_validation_result: dict[str, Any]
    evidence_readiness_result: dict[str, Any]
    communication_quality_result: dict[str, Any] = Field(default_factory=dict)
    historical_disputes: list[Any] = Field(default_factory=list)
    result_limit: int = Field(default=10, ge=1, le=100)
    similarity_config: dict[str, Any] | None = None
    historical_embeddings: dict[str, dict[str, Any]] | None = None
    organization_id: str | None = None


class SimilarDisputeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: Literal["PY-14"] = "PY-14"
    status: Literal["MATCHES_FOUND", "INSUFFICIENT_DATA"]
    similar_disputes: list[dict[str, Any]] = Field(default_factory=list)
    similarity_scores: list[float] = Field(default_factory=list)
    matching_attributes: list[dict[str, Any]] = Field(default_factory=list)
    pattern_categories: list[str] = Field(default_factory=list)
    recurring_issues: list[str] = Field(default_factory=list)
    analysis_context: dict[str, Any] = Field(default_factory=dict)
    data_warnings: list[str] = Field(default_factory=list)
    historical_resolution_summary: str | None = None
    confidence: float | None = None
    recommended_actions: list[str] = Field(default_factory=list)
    review_required: bool = False
    vector_search_metadata: dict[str, Any] | None = None
    similarity_explanation: dict[str, Any] | None = None
    ai_execution: dict[str, Any] | None = None
    ai_enrichment: dict[str, Any] | None = None
