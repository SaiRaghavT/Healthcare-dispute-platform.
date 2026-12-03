"""Fail-closed validation and preparation for PY-16 downstream handoff packages."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import ReadinessEvaluationSnapshot
from .governance_service import verify_readiness_evaluation_replay
from .handoff_schemas import (
    REQUIRED_UPSTREAM_PIN_SOURCES,
    PY16DownstreamHandoffPackage,
    PY16HandoffStatus,
)
from .integration_schemas import CanonicalReadinessScope
from .review_schemas import (
    PY16ReviewAction,
    PY16ReviewDisposition,
    PY16ReviewPackage,
    PY16ReviewState,
)
from .schemas import ReadinessStatus


class PY16HandoffError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def prepare_py16_downstream_handoff(
    audit: ReadinessEvaluationSnapshot,
    *,
    scope: CanonicalReadinessScope,
    scope_key: str,
    assessment_revision: int,
    assessment_digest: str,
    current_head_revision: int,
    current_head_digest: str,
    review_package: PY16ReviewPackage,
    upstream_pins: dict[str, str],
    prepared_by_reference: str,
    prepared_by_role: str,
    prepared_at: datetime,
    rationale: str,
    open_blocker_count: int = 0,
    has_active_reassessment: bool = False,
    grant_verifier=None,
    policy_verifier=None,
    evidence_verifier=None,
    provider_verifier=None,
    handoff_id: UUID | None = None,
) -> PY16DownstreamHandoffPackage:
    """Prepare a non-authorizing downstream handoff package ONLY from current, reviewed, and revalidated readiness."""
    aware(prepared_at)
    if prepared_by_role not in {"ASSESSOR", "REVIEWER", "SUPERVISOR"}:
        raise PY16HandoffError("forbidden_role", "Role cannot prepare downstream handoff.")
    if not isinstance(audit, ReadinessEvaluationSnapshot):
        raise PY16HandoffError("invalid_audit", "ReadinessEvaluationSnapshot is required.")
    verify_readiness_evaluation_replay(audit)

    if audit.status != "SELECTED" or audit.scoped.status != "READY":
        raise PY16HandoffError("readiness_not_selected", "Handoff requires a SELECTED and READY evaluation.")
    assessment = audit.assessment
    if assessment.overall_status not in {
        ReadinessStatus.READY_FOR_NEXT_STAGE,
        ReadinessStatus.READY_FOR_HUMAN_REVIEW,
    }:
        raise PY16HandoffError("readiness_blocked", "Handoff requires READY_FOR_NEXT_STAGE or READY_FOR_HUMAN_REVIEW.")
    if assessment.is_submission_authorization:
        raise PY16HandoffError("autonomous_submission_forbidden", "Automatic submission flag must remain False.")
    if has_active_reassessment:
        raise PY16HandoffError("reassessment_pending", "Handoff is blocked while reassessment is pending.")
    if open_blocker_count > 0:
        raise PY16HandoffError("unresolved_blockers", "Handoff is blocked while open readiness blockers exist.")
    if (
        assessment_revision != current_head_revision
        or assessment_digest != current_head_digest
    ):
        raise PY16HandoffError("stale_assessment", "Stale or superseded assessment cannot be used for handoff.")

    if (
        review_package.state != PY16ReviewState.COMPLETED
        or review_package.disposition != PY16ReviewDisposition.APPROVED_FOR_HANDOFF
    ):
        raise PY16HandoffError("review_not_approved", "Handoff requires COMPLETED review with APPROVED_FOR_HANDOFF.")
    if (
        review_package.assessment_id != assessment.assessment_id
        or review_package.assessment_revision != assessment_revision
        or review_package.assessment_digest != assessment_digest
        or review_package.dispute_id != scope.dispute_id
    ):
        raise PY16HandoffError("review_binding_mismatch", "Review package does not match current assessment revision.")

    complete_events = [e for e in review_package.history if e.action == PY16ReviewAction.COMPLETE]
    if not complete_events:
        raise PY16HandoffError("missing_completion_event", "Review completion event missing.")
    latest_complete = complete_events[-1]
    if latest_complete.actor_reference == review_package.assessment_actor_reference:
        raise PY16HandoffError("maker_checker_violation", "Handoff cannot rely on self-approved assessment review.")

    if grant_verifier is not None and grant_verifier(prepared_by_reference, scope, prepared_at) is not True:
        raise PY16HandoffError("grant_invalid", "Caller lacks active dispute/member grant for handoff preparation.")

    if set(upstream_pins) != REQUIRED_UPSTREAM_PIN_SOURCES:
        raise PY16HandoffError("missing_upstream_pins", "All eight canonical upstream pin digests are required.")

    bundle_data = restore_snapshot(audit.selected_bundle_snapshot)
    if review_package.bundle_digest != audit.selected_bundle_digest or not review_package.release_digest:
        raise PY16HandoffError("policy_release_mismatch", "Policy bundle or release binding is missing or mismatched.")

    if policy_verifier is not None:
        gov_data = restore_snapshot(audit.governance_snapshot)
        if policy_verifier(
            prepared_by_reference,
            scope,
            audit.selected_bundle_digest,
            snapshot_digest(gov_data),
            prepared_at,
        ) is not True:
            raise PY16HandoffError("policy_revoked", "Approved policy authority or release was revoked.")

    if provider_verifier is not None:
        if provider_verifier(prepared_by_reference, scope, upstream_pins, prepared_at) is not True:
            raise PY16HandoffError("provider_revoked", "One or more upstream/canonical providers are unavailable or revoked.")

    evidence_refs = tuple(sorted(set(review_package.verified_evidence_references)))
    if not evidence_refs:
        raise PY16HandoffError("missing_evidence", "Verified evidence references are required for handoff.")
    if evidence_verifier is not None and evidence_verifier(prepared_by_reference, scope, frozenset(evidence_refs), prepared_at) is not True:
        raise PY16HandoffError("evidence_revoked", "Required readiness evidence was revoked or denied.")

    if not scope.negotiation_cycle_id:
        raise PY16HandoffError("missing_cycle", "Negotiation cycle binding is required for downstream handoff.")

    body = dict(
        handoff_id=handoff_id or uuid4(),
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        scope_key=scope_key,
        canonical_scope_digest=snapshot_digest(scope),
        claims=scope.claims,
        negotiation_cycle_id=scope.negotiation_cycle_id,
        assessment_id=assessment.assessment_id,
        assessment_revision=assessment_revision,
        assessment_digest=assessment_digest,
        head_revision=current_head_revision,
        review_id=review_package.review_id,
        review_revision=review_package.revision,
        review_package_digest=review_package.package_digest,
        reviewer_reference=latest_complete.actor_reference,
        review_completed_at=latest_complete.occurred_at,
        overall_status=assessment.overall_status,
        handling_tier=audit.scoped.handling_tier,
        exempted_dimensions=audit.exempted_dimensions,
        bundle_id=bundle_data["bundle_id"],
        bundle_version=bundle_data["version"],
        bundle_digest=audit.selected_bundle_digest,
        release_digest=review_package.release_digest,
        upstream_pin_digests=dict(upstream_pins),
        verified_evidence_references=evidence_refs,
        status=PY16HandoffStatus.PREPARED,
        prepared_by_reference=prepared_by_reference.strip(),
        prepared_at=prepared_at,
        rationale=rationale,
        is_submission_authorization=False,
        is_filing_authorization=False,
        is_legal_determination=False,
        is_payment_authorization=False,
    )
    return PY16DownstreamHandoffPackage(**body, handoff_digest=snapshot_digest(body))
