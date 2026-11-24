"""Immutable human-review records, separate from automated eligibility findings."""
from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, StringConstraints, model_validator

from .fact_schemas import EligibilityPreparationResult
from .governance_schemas import FrozenGovernanceModel, GovernanceAudit, restore_snapshot, snapshot_digest, snapshot_json
from .pathway_schemas import CandidatePathway, PathwayScreeningResult
from .schemas import EligibilityAssessmentResponse


ReviewIdentifier = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]


class ReviewState(StrEnum):
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    NEEDS_MORE_INFORMATION = "NEEDS_MORE_INFORMATION"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ReviewAction(StrEnum):
    START = "START"
    OBSERVE = "OBSERVE"
    REQUEST_INFORMATION = "REQUEST_INFORMATION"
    COMPLETE = "COMPLETE"
    CANCEL = "CANCEL"


class ReviewPermission(StrEnum):
    START = "START"
    OBSERVE = "OBSERVE"
    REQUEST_INFORMATION = "REQUEST_INFORMATION"
    COMPLETE = "COMPLETE"
    CANCEL = "CANCEL"


class ReviewDisposition(StrEnum):
    REVIEW_RECORDED = "REVIEW_RECORDED"
    NEEDS_MORE_INFORMATION = "NEEDS_MORE_INFORMATION"
    CANCELLED = "CANCELLED"


class AutomatedReviewFinding(FrozenGovernanceModel):
    origin: Literal["eligibility", "pathway", "preparation", "governance"]
    code: str
    explanation: str
    status: str
    rule_id: str | None = None
    evidence_references: tuple[ReviewIdentifier, ...] = ()


class CandidateReviewSummary(FrozenGovernanceModel):
    pathway: CandidatePathway
    status: Literal["UNKNOWN", "CONFLICT"]
    explanation_codes: tuple[str, ...]
    evidence_references: tuple[ReviewIdentifier, ...]


class ReviewIssue(FrozenGovernanceModel):
    issue_id: ReviewIdentifier
    kind: Literal["missing_fact", "conflicting_fact", "unverified_evidence", "uncertainty", "processing", "governance"]
    code: str
    explanation: str
    fact_path: str | None = None
    evidence_references: tuple[ReviewIdentifier, ...] = ()
    requires_reassessment: StrictBool = False


class ReviewRuleReference(FrozenGovernanceModel):
    rule_id: str
    version: str
    source_reference: str | None = None
    snapshot_digest: str | None = None


def derive_review_contents(eligibility, pathways=None, preparation=None, governance=None):
    """One deterministic derivation shared by package creation and integrity checks."""
    findings, candidates, issues, versions = [], [], [], []
    missing, conflicts = list(eligibility.missing_information), list(eligibility.conflicting_information)
    refs, reasons = list(eligibility.evidence_references), list(eligibility.review_reason_codes)

    def issue(kind, code, explanation, path=None, evidence=(), reassess=False):
        payload = (kind, code, explanation, path, tuple(evidence), reassess)
        item = ReviewIssue(issue_id=f"issue-{snapshot_digest(payload)}", kind=kind, code=code,
                           explanation=explanation, fact_path=path, evidence_references=tuple(evidence),
                           requires_reassessment=reassess)
        if item not in issues:
            issues.append(item)

    for finding in eligibility.findings:
        findings.append(AutomatedReviewFinding(origin="eligibility", code=finding.code,
                         explanation=finding.explanation, status=finding.status.value, rule_id=finding.rule_id,
                         evidence_references=tuple(finding.evidence_references)))
        refs.extend(finding.evidence_references)
        if finding.code == "no_applicable_approved_rules":
            issue("governance", finding.code, finding.explanation, reassess=True)
    for evaluation in eligibility.rule_evaluations:
        versions.append(ReviewRuleReference(rule_id=evaluation.rule_id, version=evaluation.rule_version,
                                           source_reference=evaluation.source_reference))
        refs.extend(evaluation.evidence_references)
    for error in eligibility.validation_errors:
        issue("processing", "automated_processing_error", error, reassess=True)
    if eligibility.assessment_status == "UNKNOWN":
        issue("uncertainty", "eligibility_unknown", "Automated eligibility remains uncertain.")
    if eligibility.assessment_status == "CONFLICT" and not conflicts:
        issue("conflicting_fact", "eligibility_conflict", "Automated assessment reports unresolved conflict.")
    if preparation is not None:
        for fact in preparation.report.facts:
            refs.extend(fact.evidence_references)
            if fact.availability == "missing": missing.append(fact.fact_path)
            if fact.availability == "conflict": conflicts.append(fact.fact_path)
        for finding in preparation.report.completeness.findings:
            findings.append(AutomatedReviewFinding(origin="preparation", code=finding.code,
                            explanation=finding.message, status=preparation.report.completeness.status))
            if finding.code in {"required_fact_missing", "conditional_requirement_unresolved"}:
                missing.append(finding.fact_path or finding.code)
        for error in preparation.report.errors:
            issue("processing", error.code, error.message, path=error.fact_path, reassess=True)
        for source in preparation.report.source_results:
            refs.extend(source.evidence_references)
            if source.status != "available":
                issue("processing", f"source_{source.status}", "A supplied source is not available.", reassess=True)
    if pathways is not None:
        reasons.extend(pathways.explanation_codes)
        for candidate in pathways.candidates:
            candidates.append(CandidateReviewSummary(pathway=candidate.pathway, status=candidate.status,
                              explanation_codes=tuple(candidate.explanation_codes),
                              evidence_references=tuple(candidate.evidence_references)))
            refs.extend(candidate.evidence_references)
            findings.append(AutomatedReviewFinding(origin="pathway", code="candidate_pathway_uncertain",
                            explanation=candidate.explanation, status=candidate.status,
                            evidence_references=tuple(candidate.evidence_references)))
            issue("uncertainty", "candidate_pathway_uncertain", f"Candidate pathway {candidate.pathway.value} is {candidate.status}.",
                  evidence=candidate.evidence_references)
            if "no_approved_pathway_rules" in candidate.explanation_codes:
                issue("governance", "no_approved_pathway_rules", "Approved pathway rules are unavailable.", reassess=True)
            if candidate.rule_evaluation is not None:
                rule = candidate.rule_evaluation
                versions.append(ReviewRuleReference(rule_id=rule.rule_id, version=rule.rule_version,
                                                   source_reference=rule.source_reference))
        for error in pathways.errors:
            issue("processing", error.code, error.message, reassess=True)
    if governance is not None:
        if governance.selection_status != "SELECTED":
            issue("governance", "governance_not_selected", "No approved applicable rule bundle was selected.", reassess=True)
        for finding in governance.findings:
            findings.append(AutomatedReviewFinding(origin="governance", code=finding.code,
                            explanation=finding.explanation, status=governance.selection_status,
                            rule_id=finding.rule_id))
        for rule in governance.rule_evaluations:
            versions.append(ReviewRuleReference(rule_id=rule.rule_id, version=rule.rule_version,
                                               snapshot_digest=rule.rule_snapshot_digest))
            if rule.status == "NOT_RUN":
                issue("processing", "governed_rule_not_evaluated", "A governed rule was not evaluated.", reassess=True)
        for error in governance.evaluation_errors:
            issue("processing", "governed_processing_error", error, reassess=True)
    missing, conflicts = list(dict.fromkeys(missing)), list(dict.fromkeys(conflicts))
    for path in missing:
        issue("missing_fact", "missing_fact", "Required or conditionally required information is missing.", path=path)
    for path in conflicts:
        issue("conflicting_fact", "conflicting_fact", "Source observations require reconciliation.", path=path)
    refs = list(dict.fromkeys(refs))
    # A reference is never treated as verified simply because an automated result is PASS.
    issue("unverified_evidence", "evidence_verification_required",
          "Trusted evidence verification is required before review completion.", evidence=refs)
    reasons = list(dict.fromkeys(reasons + [item.code for item in issues]))
    return {
        "automated_findings": tuple(findings), "candidate_pathways": tuple(candidates),
        "missing_facts": tuple(missing), "conflicting_facts": tuple(conflicts),
        "evidence_references": tuple(refs), "rule_versions": tuple(dict.fromkeys(versions)),
        "review_reasons": tuple(reasons), "issues": tuple(issues),
        "eligibility_ruleset_version": eligibility.ruleset_version,
        "pathway_config_version": pathways.config_version if pathways else None,
        "governance_registry_digest": governance.registry_digest if governance else None,
    }


class AutomatedReviewSnapshot(FrozenGovernanceModel):
    dispute_id: ReviewIdentifier
    assessment_id: UUID
    correlation_id: ReviewIdentifier
    eligibility_payload: str
    pathway_payload: str | None = None
    preparation_payload: str | None = None
    governance_payload: str | None = None
    automated_findings: tuple[AutomatedReviewFinding, ...]
    candidate_pathways: tuple[CandidateReviewSummary, ...]
    missing_facts: tuple[str, ...]
    conflicting_facts: tuple[str, ...]
    evidence_references: tuple[ReviewIdentifier, ...]
    rule_versions: tuple[ReviewRuleReference, ...]
    review_reasons: tuple[str, ...]
    issues: tuple[ReviewIssue, ...]
    eligibility_ruleset_version: str
    pathway_config_version: str | None
    governance_registry_digest: str | None

    @property
    def eligibility(self):
        return EligibilityAssessmentResponse.model_validate(restore_snapshot(self.eligibility_payload))

    @property
    def digest(self):
        return snapshot_digest(self)

    @model_validator(mode="after")
    def preserve_automation(self):
        eligibility = self.eligibility
        if eligibility.assessment_timestamp.tzinfo is None or eligibility.assessment_timestamp.utcoffset() is None:
            raise ValueError("automated assessment timestamps must be timezone-aware")
        if (eligibility.dispute_id, eligibility.assessment_id, eligibility.correlation_id) != (
            self.dispute_id, self.assessment_id, self.correlation_id
        ):
            raise ValueError("review snapshot identifiers do not match its automated assessment")
        pathways = PathwayScreeningResult.model_validate(restore_snapshot(self.pathway_payload)) if self.pathway_payload else None
        preparation = EligibilityPreparationResult.model_validate(restore_snapshot(self.preparation_payload)) if self.preparation_payload else None
        governance = GovernanceAudit.model_validate(restore_snapshot(self.governance_payload)) if self.governance_payload else None
        from .review_service import _check_sources
        _check_sources(eligibility, pathways, preparation, governance)
        expected = derive_review_contents(eligibility, pathways, preparation, governance)
        if any(getattr(self, key) != value for key, value in expected.items()):
            raise ValueError("review summaries cannot replace or remove automated findings")
        return self


class ReviewerObservation(FrozenGovernanceModel):
    note: ReviewIdentifier
    fact_path: ReviewIdentifier | None = None
    evidence_references: tuple[ReviewIdentifier, ...] = ()


class ReviewCommand(FrozenGovernanceModel):
    request_id: ReviewIdentifier
    review_id: ReviewIdentifier
    assessment_digest: Digest
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    actor_reference: ReviewIdentifier
    occurred_at: AwareDatetime
    action: ReviewAction
    rationale: ReviewIdentifier
    evidence_references: tuple[ReviewIdentifier, ...] = ()
    observations: tuple[ReviewerObservation, ...] = ()
    disposition: ReviewDisposition | None = None

    @model_validator(mode="after")
    def explicit_decision(self):
        expected = {ReviewAction.COMPLETE: ReviewDisposition.REVIEW_RECORDED,
                    ReviewAction.REQUEST_INFORMATION: ReviewDisposition.NEEDS_MORE_INFORMATION,
                    ReviewAction.CANCEL: ReviewDisposition.CANCELLED}
        if self.disposition != expected.get(self.action):
            raise ValueError("review disposition must match the explicit action")
        if self.action == ReviewAction.OBSERVE and not self.observations:
            raise ValueError("observation actions require explicit reviewer observations")
        if self.action != ReviewAction.OBSERVE and self.observations:
            raise ValueError("observations and authorized dispositions must be separate actions")
        return self


class VerifiedReviewEvidence(FrozenGovernanceModel):
    review_id: ReviewIdentifier
    assessment_digest: Digest
    evidence_reference: ReviewIdentifier
    content_sha256: Digest
    verification_reference: ReviewIdentifier
    verified_by_reference: ReviewIdentifier
    verified_at: AwareDatetime
    valid_until: AwareDatetime
    available: StrictBool = False

    @model_validator(mode="after")
    def valid_window(self):
        if self.valid_until <= self.verified_at:
            raise ValueError("evidence validity must follow verification")
        return self


class ReviewIssueResolution(FrozenGovernanceModel):
    review_id: ReviewIdentifier
    assessment_digest: Digest
    issue_id: ReviewIdentifier
    resolver_reference: ReviewIdentifier
    resolved_at: AwareDatetime
    rationale: ReviewIdentifier
    evidence_references: tuple[ReviewIdentifier, ...] = Field(min_length=1)


class ReviewAuthorizationSnapshot(FrozenGovernanceModel):
    authenticated_subject: ReviewIdentifier
    authorization_reference: ReviewIdentifier
    authorized_reviewer_references: frozenset[ReviewIdentifier]
    permissions: frozenset[ReviewPermission]
    authorized_review_ids: frozenset[ReviewIdentifier]
    current_assessment_digest: Digest
    current_package_digest: Digest
    current_revision: StrictInt = Field(ge=0)
    evaluated_at: AwareDatetime
    authorized_evidence_verifier_references: frozenset[ReviewIdentifier] = frozenset()
    authorized_resolver_references: frozenset[ReviewIdentifier] = frozenset()
    evidence_receipts: tuple[VerifiedReviewEvidence, ...] = ()
    issue_resolutions: tuple[ReviewIssueResolution, ...] = ()

    @model_validator(mode="after")
    def unambiguous_receipts(self):
        evidence = [r.evidence_reference for r in self.evidence_receipts]
        resolutions = [r.issue_id for r in self.issue_resolutions]
        if len(evidence) != len(set(evidence)) or len(resolutions) != len(set(resolutions)):
            raise ValueError("duplicate or conflicting verification/resolution receipts are not allowed")
        return self


class ReviewAuditEvent(FrozenGovernanceModel):
    sequence: StrictInt = Field(ge=1)
    command: ReviewCommand
    from_state: ReviewState
    to_state: ReviewState
    previous_package_digest: Digest
    authorization: ReviewAuthorizationSnapshot


class PY07HumanReviewPackage(FrozenGovernanceModel):
    review_id: ReviewIdentifier
    assessment: AutomatedReviewSnapshot
    created_at: AwareDatetime
    assessment_valid_until: AwareDatetime
    state: ReviewState = ReviewState.PENDING
    revision: StrictInt = Field(default=0, ge=0)
    active_reviewer: ReviewIdentifier | None = None
    history: tuple[ReviewAuditEvent, ...] = ()
    review_scope: Literal["review_disposition_only"] = "review_disposition_only"
    is_legal_determination: Literal[False] = False

    @property
    def digest(self):
        return snapshot_digest(self)

    @model_validator(mode="after")
    def valid_history(self):
        if self.assessment_valid_until <= self.created_at:
            raise ValueError("assessment review validity must follow package creation")
        if self.created_at < self.assessment.eligibility.assessment_timestamp:
            raise ValueError("review package cannot precede its automated assessment")
        # Replay validation is pure and uses the captured authorization assertions.
        # Authenticity/currentness is independently enforced by the trusted service.
        from .review_service import validate_review_history
        validate_review_history(self)
        return self
