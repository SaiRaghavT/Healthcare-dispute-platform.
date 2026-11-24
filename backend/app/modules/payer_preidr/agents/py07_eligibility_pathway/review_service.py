"""Pure human-review transitions with caller-owned trusted authorization and CAS."""
from copy import deepcopy
from dataclasses import dataclass

from .fact_schemas import EligibilityPreparationResult
from .governance_schemas import GovernanceAudit, restore_snapshot, snapshot_digest, snapshot_json
from .pathway_schemas import PathwayScreeningResult
from .review_schemas import (
    AutomatedReviewSnapshot, PY07HumanReviewPackage, ReviewAction, ReviewAuditEvent,
    ReviewAuthorizationSnapshot, ReviewCommand, ReviewPermission, ReviewState, derive_review_contents,
)
from .schemas import EligibilityAssessmentResponse


class ReviewWorkflowError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class ReviewAuthorizationError(PermissionError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class TrustedReviewContext:
    """Server-supplied policy/current-state assertions, never request-body grants.

    The trusted integration authenticates subjects, resolves permissions, supplies
    current assessment/package digests and validates evidence/resolution receipts.
    Persistence and atomic compare-and-swap remain that integration's responsibility.
    """
    authorization: ReviewAuthorizationSnapshot

    def __post_init__(self):
        if not isinstance(self.authorization, ReviewAuthorizationSnapshot):
            raise TypeError("trusted review context requires a typed authorization snapshot")
        _validated(ReviewAuthorizationSnapshot, self.authorization)


def _validated(model, value):
    return model.model_validate(deepcopy(value.model_dump(mode="python", warnings=False)
                                         if isinstance(value, model) else value))


def _authorize(package, command, authorization):
    if (command.actor_reference != authorization.authenticated_subject
            or command.actor_reference not in authorization.authorized_reviewer_references
            or package.review_id not in authorization.authorized_review_ids
            or ReviewPermission(command.action.value) not in authorization.permissions):
        raise ReviewAuthorizationError("review_not_authorized", "Trusted authorization does not permit this review action.")


def _current(package, authorization, revision, package_digest):
    if authorization.current_assessment_digest != package.assessment.digest:
        raise ReviewWorkflowError("stale_assessment", "The trusted current assessment differs from this review snapshot.")
    if authorization.current_revision != revision or authorization.current_package_digest != package_digest:
        raise ReviewWorkflowError("stale_review_update", "The supplied review package is not the trusted current revision.")


def _verified_evidence(package, authorization, occurred_at):
    valid, invalid = {}, []
    for receipt in authorization.evidence_receipts:
        if (receipt.review_id != package.review_id or receipt.assessment_digest != package.assessment.digest
                or receipt.verified_by_reference not in authorization.authorized_evidence_verifier_references
                or not receipt.available or receipt.verified_at > occurred_at
                or receipt.verified_at < package.assessment.eligibility.assessment_timestamp
                or receipt.valid_until <= authorization.evaluated_at):
            invalid.append(receipt.evidence_reference)
        else:
            valid[receipt.evidence_reference] = receipt
    return valid, invalid


def _completion_checks(package, command, authorization, verified, invalid):
    if invalid or not command.evidence_references:
        raise ReviewWorkflowError("evidence_incomplete", "Completion requires current, authorized evidence verification.")
    required = set(package.assessment.evidence_references)
    if not required.issubset(verified) or not required.issubset(command.evidence_references):
        raise ReviewWorkflowError("evidence_incomplete", "All assessment evidence must remain available and explicitly reviewed.")
    if not set(command.evidence_references).issubset(verified):
        raise ReviewWorkflowError("evidence_unverified", "Completion cannot rely on unverified evidence references.")
    resolutions = {item.issue_id: item for item in authorization.issue_resolutions}
    known = {issue.issue_id for issue in package.assessment.issues}
    if not set(resolutions).issubset(known):
        raise ReviewWorkflowError("unknown_issue_resolution", "Issue resolution does not belong to this assessment.")
    for resolution in resolutions.values():
        if (resolution.review_id != package.review_id or resolution.assessment_digest != package.assessment.digest
                or resolution.resolver_reference not in authorization.authorized_resolver_references
                or not package.created_at <= resolution.resolved_at <= command.occurred_at
                or not set(resolution.evidence_references).issubset(verified)
                or not set(resolution.evidence_references).issubset(command.evidence_references)):
            raise ReviewWorkflowError("resolution_not_authorized", "A current, authorized and evidenced issue resolution is required.")
    for issue in package.assessment.issues:
        if issue.requires_reassessment:
            raise ReviewWorkflowError("reassessment_required", "Automated processing or governance failure requires a new assessment.")
        if issue.kind == "unverified_evidence":
            continue  # Explicit trusted evidence verification above resolves this gate.
        resolution = resolutions.get(issue.issue_id)
        if resolution is None:
            raise ReviewWorkflowError("unresolved_review_issue", "Missing, conflicting or uncertain information remains unresolved.")


def _next_state(state, action):
    transitions = {
        ReviewState.PENDING: {ReviewAction.START: ReviewState.IN_REVIEW, ReviewAction.CANCEL: ReviewState.CANCELLED},
        ReviewState.IN_REVIEW: {ReviewAction.OBSERVE: ReviewState.IN_REVIEW,
            ReviewAction.REQUEST_INFORMATION: ReviewState.NEEDS_MORE_INFORMATION,
            ReviewAction.COMPLETE: ReviewState.COMPLETED, ReviewAction.CANCEL: ReviewState.CANCELLED},
        ReviewState.NEEDS_MORE_INFORMATION: {ReviewAction.START: ReviewState.IN_REVIEW,
            ReviewAction.OBSERVE: ReviewState.NEEDS_MORE_INFORMATION, ReviewAction.CANCEL: ReviewState.CANCELLED},
        ReviewState.COMPLETED: {}, ReviewState.CANCELLED: {},
    }
    if action not in transitions[state]:
        raise ReviewWorkflowError("invalid_review_transition", "Review action is not valid in the current state.")
    return transitions[state][action]


def _validate_action(package, command, authorization, state, revision, active_reviewer, previous_digest, previous_time):
    _authorize(package, command, authorization)
    _current(package, authorization, revision, previous_digest)
    if (command.review_id != package.review_id or command.assessment_digest != package.assessment.digest
            or command.expected_revision != revision or command.expected_package_digest != previous_digest):
        raise ReviewWorkflowError("stale_review_update", "Command identity or expected revision does not match this package.")
    if not package.created_at <= command.occurred_at <= authorization.evaluated_at:
        raise ReviewWorkflowError("invalid_review_time", "Review event time must be explicit, current and chronological.")
    if command.occurred_at < previous_time:
        raise ReviewWorkflowError("invalid_review_time", "Review event timestamps cannot move backwards.")
    if authorization.evaluated_at >= package.assessment_valid_until:
        raise ReviewWorkflowError("stale_assessment", "Assessment validity has expired; obtain a fresh assessment.")
    target = _next_state(state, command.action)
    if command.action != ReviewAction.CANCEL and state != ReviewState.PENDING and command.actor_reference != active_reviewer:
        raise ReviewAuthorizationError("reviewer_not_assigned", "Action must be recorded by the active reviewer.")
    verified, invalid = _verified_evidence(package, authorization, command.occurred_at)
    refs = set(command.evidence_references)
    refs.update(ref for observation in command.observations for ref in observation.evidence_references)
    if not refs.issubset(set(package.assessment.evidence_references) | set(verified)):
        raise ReviewWorkflowError("unknown_review_evidence", "Review references must identify snapshot evidence or trusted verified artifacts.")
    if command.action == ReviewAction.COMPLETE:
        _completion_checks(package, command, authorization, verified, invalid)
    reviewer = command.actor_reference if state == ReviewState.PENDING and command.action == ReviewAction.START else active_reviewer
    return target, reviewer


def validate_review_history(package):
    """Replay the immutable event chain without trusting it as an authentication source."""
    payload = package.model_dump(mode="python", warnings=False)
    payload.update(state=ReviewState.PENDING, revision=0, active_reviewer=None, history=())
    state, active, revision, previous_time, seen = ReviewState.PENDING, None, 0, package.created_at, set()
    for event in package.history:
        command = event.command
        if command.request_id in seen:
            raise ReviewWorkflowError("duplicate_history_event", "A request cannot appear twice in review history.")
        digest = snapshot_digest(payload)
        if event.sequence != revision + 1 or event.from_state != state or event.previous_package_digest != digest:
            raise ReviewWorkflowError("invalid_review_history", "Review sequence or previous snapshot digest is inconsistent.")
        target, active = _validate_action(package, command, event.authorization, state, revision, active, digest, previous_time)
        if event.to_state != target:
            raise ReviewWorkflowError("invalid_review_history", "Recorded state does not match the review action.")
        seen.add(command.request_id)
        state, revision, previous_time = target, event.sequence, command.occurred_at
        payload.update(state=state, revision=revision, active_reviewer=active,
                       history=(*payload["history"], event.model_dump(mode="python")))
    if (package.state, package.revision, package.active_reviewer) != (state, revision, active):
        raise ReviewWorkflowError("invalid_review_history", "Package state or revision does not match its immutable event history.")


def _check_sources(eligibility, pathways, preparation, governance):
    if pathways is not None and pathways.scope.dispute_id != eligibility.dispute_id:
        raise ValueError("candidate pathways do not belong to this dispute")
    if preparation is not None:
        if preparation.request is not None and (preparation.request.dispute_id, preparation.request.assessment_id,
                preparation.request.correlation_id) != (eligibility.dispute_id, eligibility.assessment_id, eligibility.correlation_id):
            raise ValueError("prepared facts do not belong to this assessment")
        if any(item.original.scope.dispute_id != eligibility.dispute_id
               for fact in preparation.report.facts for item in fact.observations):
            raise ValueError("prepared provenance belongs to another dispute")
        if any(source.scope.dispute_id != eligibility.dispute_id for source in preparation.report.source_results):
            raise ValueError("prepared source result belongs to another dispute")
        if pathways is not None and any(not pathways.scope.contains(item.original.scope)
               for fact in preparation.report.facts for item in fact.observations):
            raise ValueError("candidate and preparation claim/line scopes differ")
    if governance is not None:
        original = restore_snapshot(governance.input_snapshot)
        if (original["dispute_id"], original["assessment_id"], original["correlation_id"]) != (
            eligibility.dispute_id, eligibility.assessment_id, eligibility.correlation_id
        ):
            raise ValueError("governance audit belongs to another assessment")
        current = eligibility.model_dump(mode="python")
        current.pop("assessment_timestamp")
        output = restore_snapshot(governance.output_snapshot)
        if snapshot_json(current) != snapshot_json(output["eligibility"]):
            raise ValueError("automated assessment differs from the governed outcome snapshot")
        if pathways is not None and output["pathway_screening"] is not None and snapshot_json(pathways) != snapshot_json(output["pathway_screening"]):
            raise ValueError("candidate result differs from the governed outcome snapshot")
        if pathways is not None and output["pathway_screening"] is None and (
            preparation is None or preparation.request is None or snapshot_json(preparation.request) != snapshot_json(original)
        ):
            raise ValueError("supplemental candidate screening requires the exact governed input preparation")


def build_py07_review_snapshot(eligibility, *, pathway_screening=None, preparation=None, governance_audit=None):
    """Freeze automation without creating a review; shared by persistence and review preparation."""
    eligibility = _validated(EligibilityAssessmentResponse, eligibility)
    preparation = _validated(EligibilityPreparationResult, preparation) if preparation is not None else None
    governance = _validated(GovernanceAudit, governance_audit) if governance_audit is not None else None
    if pathway_screening is None and governance is not None:
        pathway_screening = restore_snapshot(governance.output_snapshot)["pathway_screening"]
    pathways = _validated(PathwayScreeningResult, pathway_screening) if pathway_screening is not None else None
    _check_sources(eligibility, pathways, preparation, governance)
    return AutomatedReviewSnapshot(
        dispute_id=eligibility.dispute_id, assessment_id=eligibility.assessment_id, correlation_id=eligibility.correlation_id,
        eligibility_payload=snapshot_json(eligibility), pathway_payload=snapshot_json(pathways) if pathways is not None else None,
        preparation_payload=snapshot_json(preparation) if preparation is not None else None,
        governance_payload=snapshot_json(governance) if governance is not None else None,
        **derive_review_contents(eligibility, pathways, preparation, governance),
    )


def prepare_py07_review(eligibility, *, review_id, created_at, assessment_valid_until,
                        pathway_screening=None, preparation=None, governance_audit=None):
    """Copy automation into a pending package; generate no reviewer or decision."""
    snapshot = build_py07_review_snapshot(eligibility, pathway_screening=pathway_screening,
                                          preparation=preparation, governance_audit=governance_audit)
    return PY07HumanReviewPackage(review_id=review_id, assessment=snapshot, created_at=created_at,
                                  assessment_valid_until=assessment_valid_until)


def record_py07_review_action(package, command, *, context: TrustedReviewContext):
    """Return a new immutable revision. Caller must atomically persist using CAS."""
    if not isinstance(context, TrustedReviewContext):
        raise ReviewAuthorizationError("trusted_context_required", "Reviewer identity alone cannot authorize a review action.")
    package, command = _validated(PY07HumanReviewPackage, package), _validated(ReviewCommand, command)
    authorization = _validated(ReviewAuthorizationSnapshot, context.authorization)
    _authorize(package, command, authorization)
    _current(package, authorization, package.revision, package.digest)
    if authorization.evaluated_at < (package.history[-1].command.occurred_at if package.history else package.created_at):
        raise ReviewWorkflowError("invalid_review_time", "Trusted review time precedes the current package history.")
    existing = next((e for e in package.history if e.command.request_id == command.request_id), None)
    if existing is not None:
        if existing.command != command:
            raise ReviewWorkflowError("idempotency_conflict", "Request ID already belongs to a different review action.")
        return package  # Exact retries append nothing; authorization/currentness were rechecked.
    previous_time = package.history[-1].command.occurred_at if package.history else package.created_at
    state, active = _validate_action(package, command, authorization, package.state, package.revision,
                                     package.active_reviewer, package.digest, previous_time)
    event = ReviewAuditEvent(sequence=package.revision + 1, command=command, from_state=package.state,
                             to_state=state, previous_package_digest=package.digest, authorization=authorization)
    data = package.model_dump(mode="python")
    data.update(state=state, revision=package.revision + 1, active_reviewer=active,
                history=(*package.history, event))
    return PY07HumanReviewPackage.model_validate(data)
