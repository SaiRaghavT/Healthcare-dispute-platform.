"""Additive candidate screening contracts; existing eligibility contracts stay intact."""
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from .fact_schemas import FACT_TYPES, PreparationIssue, PreparationModel, PreparationScope, ReconciledFact
from .schemas import EligibilityAssessmentResponse, RuleDefinition, RuleEvaluationResult


class CandidatePathway(StrEnum):
    FEDERAL_IDR = "FEDERAL_IDR"
    STATE_PROCESS = "STATE_PROCESS"
    ALL_PAYER = "ALL_PAYER"
    OTHER = "OTHER"
    UNDETERMINED = "UNDETERMINED"


class PathwayRule(PreparationModel):
    pathway: CandidatePathway
    rule: RuleDefinition

    @model_validator(mode="after")
    def known_fact_paths(self):
        paths = self.rule.required_facts + [c.fact_path for c in self.rule.evaluation.conditions]
        if self.rule.jurisdiction:
            paths.append("jurisdiction.state")
        if self.rule.effective_from or self.rule.effective_to:
            paths.append(self.rule.applicable_date_basis)
        if any(path not in FACT_TYPES for path in paths):
            raise ValueError("candidate rules must use supported typed fact paths")
        if self.pathway == CandidatePathway.UNDETERMINED:
            raise ValueError("UNDETERMINED is a fallback, not a configured pathway rule")
        return self


class PathwayScreeningConfig(PreparationModel):
    version: str = Field(default="py07-empty-pathways-v1", min_length=1)
    rules: list[PathwayRule] = Field(default_factory=list)
    allow_test_fixtures: bool = False

    @model_validator(mode="after")
    def unique_rule_ids(self):
        ids = [item.rule.rule_id for item in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("candidate rule IDs must be unique")
        return self


class CandidatePathwayFinding(PreparationModel):
    pathway: CandidatePathway
    # The existing evidence layer cannot authenticate sources. This stage cannot
    # promote a configured match into a supported or legally eligible pathway.
    status: Literal["UNKNOWN", "CONFLICT"]
    scope: PreparationScope
    explanation_codes: list[str] = Field(min_length=1)
    explanation: str
    evidence_references: list[str] = Field(default_factory=list)
    provenance: list[ReconciledFact] = Field(default_factory=list)
    rule_evaluation: RuleEvaluationResult | None = None
    human_review_required: Literal[True] = True
    legal_eligibility: Literal["NOT_ASSESSED"] = "NOT_ASSESSED"
    assessment_scope: Literal["candidate_pathway_screening_only"] = "candidate_pathway_screening_only"


class PathwayScreeningResult(PreparationModel):
    scope: PreparationScope
    config_version: str
    candidates: list[CandidatePathwayFinding] = Field(min_length=1)
    status: Literal["UNKNOWN", "CONFLICT"]
    explanation_codes: list[str]
    errors: list[PreparationIssue] = Field(default_factory=list)
    ignored_rule_ids: list[str] = Field(default_factory=list)
    human_review_required: Literal[True] = True
    is_legal_determination: Literal[False] = False


class PY07PathwayResult(PreparationModel):
    """Forward eligibility to strict legacy consumers; retain pathways separately."""
    eligibility: EligibilityAssessmentResponse | None
    pathway_screening: PathwayScreeningResult
    human_review_required: bool
    is_legal_determination: Literal[False] = False
