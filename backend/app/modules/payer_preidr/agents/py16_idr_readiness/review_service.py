"""Pure state-machine, evidence revalidation, and maker-checker verification for PY-16 readiness reviews."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest, snapshot_json
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import ReadinessEvaluationSnapshot
from .governance_service import verify_readiness_evaluation_replay
from .review_schemas import (
    MAX_REVIEW_HISTORY_REVISIONS,
    MAX_REVIEW_PACKAGE_BYTES,
    PY16BlockerRecord,
    PY16BlockerState,
    PY16CorrectiveActionRecord,
    PY16ReassessmentRecord,
    PY16ReviewAction,
    PY16ReviewDisposition,
    PY16ReviewEvent,
    PY16ReviewPackage,
    PY16ReviewState,
)
from .schemas import DimensionStatus, ReadinessStatus


class PY16ReviewWorkflowError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


_TRANSITIONS: dict[PY16ReviewAction, tuple[frozenset[PY16ReviewState], PY16ReviewState]] = {
    PY16ReviewAction.START: (frozenset({PY16ReviewState.PENDING}), PY16ReviewState.IN_REVIEW),
    PY16ReviewAction.OBSERVE: (frozenset({PY16ReviewState.IN_REVIEW}), PY16ReviewState.IN_REVIEW),
    PY16ReviewAction.REQUEST_INFORMATION: (frozenset({PY16ReviewState.IN_REVIEW}), PY16ReviewState.PENDING),
    PY16ReviewAction.REQUEST_REASSESSMENT: (
        frozenset({PY16ReviewState.PENDING, PY16ReviewState.IN_REVIEW, PY16ReviewState.COMPLETED}),
        PY16ReviewState.REASSESSMENT_REQUIRED,
    ),
    PY16ReviewAction.COMPLETE: (frozenset({PY16ReviewState.IN_REVIEW}), PY16ReviewState.COMPLETED),
    PY16ReviewAction.REJECT: (
        frozenset({PY16ReviewState.PENDING, PY16ReviewState.IN_REVIEW}),
        PY16ReviewState.REJECTED,
    ),
}

_REVIEW_ROLES = frozenset({"REVIEWER", "SUPERVISOR"})
_REASSESSMENT_ROLES = frozenset({"ASSESSOR", "REVIEWER", "SUPERVISOR"})


def _pack(data: dict) -> PY16ReviewPackage:
    package = PY16ReviewPackage(**data, package_digest=snapshot_digest(data))
    if len(snapshot_json(package).encode("utf-8")) > MAX_REVIEW_PACKAGE_BYTES:
        raise PY16ReviewWorkflowError("review_history_limit", "Review package exceeds storage byte budget.")
    return package


def extract_py16_blockers(
    audit: ReadinessEvaluationSnapshot,
    *,
    assessment_digest: str,
) -> tuple[PY16BlockerRecord, ...]:
    """Derive deterministic readiness blocker records from non-passing dimensions or scoped findings."""
    assessment = audit.assessment
    blockers: list[PY16BlockerRecord] = []
    for dim in assessment.dimensions:
        if dim.status in {DimensionStatus.FAIL, DimensionStatus.CONFLICT, DimensionStatus.UNKNOWN}:
            severity = (
                "CRITICAL"
                if dim.status in {DimensionStatus.FAIL, DimensionStatus.CONFLICT}
                else "HIGH"
                if dim.status == DimensionStatus.UNKNOWN
                else "REVIEW"
            )
            finding_code = f"dimension_{dim.dimension.value}_{dim.status.value.lower()}"
            refs = tuple(sorted(set(dim.source_references)))
            body = dict(
                blocker_id=uuid4(),
                assessment_id=assessment.assessment_id,
                assessment_digest=assessment_digest,
                dimension=dim.dimension,
                finding_code=finding_code,
                status=PY16BlockerState.OPEN,
                severity=severity,
                description=dim.explanation,
                evidence_references=refs,
            )
            blockers.append(PY16BlockerRecord(**body, digest=snapshot_digest(body)))
    return tuple(blockers)


def create_py16_review_package(
    audit: ReadinessEvaluationSnapshot,
    *,
    dispute_id: UUID,
    payer_organization_id: UUID,
    scope_key: str,
    assessment_revision: int,
    assessment_digest: str,
    assessment_actor_reference: str,
    release_digest: str | None = None,
    verified_evidence_references: tuple[str, ...] = (),
    blockers: tuple[PY16BlockerRecord, ...] = (),
    review_id: UUID | None = None,
) -> PY16ReviewPackage:
    """Create initial immutable-backed PY-16 review package starting in PENDING state."""
    if not isinstance(audit, ReadinessEvaluationSnapshot):
        raise PY16ReviewWorkflowError("invalid_audit", "ReadinessEvaluationSnapshot is required.")
    verify_readiness_evaluation_replay(audit)
    assessment = audit.assessment
    if assessment.dispute_id != str(dispute_id):
        raise PY16ReviewWorkflowError("assessment_dispute_mismatch", "Assessment dispute_id disagrees with scope.")
    if not isinstance(assessment_actor_reference, str) or not assessment_actor_reference.strip():
        raise PY16ReviewWorkflowError("invalid_actor", "Assessment actor identity is required.")

    bundle_data = restore_snapshot(audit.selected_bundle_snapshot) if audit.selected_bundle_snapshot else None
    gov_data = restore_snapshot(audit.governance_snapshot)
    resolved_release_digest = release_digest
    if resolved_release_digest is None and audit.selected_bundle_digest is not None:
        for rec in gov_data.get("release_records", ()):
            if rec.get("bundle_digest") == audit.selected_bundle_digest:
                resolved_release_digest = snapshot_digest(rec)
                break

    verified_refs = tuple(sorted(set(verified_evidence_references)))
    data = {
        "review_id": review_id or uuid4(),
        "dispute_id": dispute_id,
        "payer_organization_id": payer_organization_id,
        "scope_key": scope_key,
        "assessment_id": assessment.assessment_id,
        "assessment_revision": assessment_revision,
        "assessment_digest": assessment_digest,
        "assessment_actor_reference": assessment_actor_reference.strip(),
        "revision": 0,
        "state": PY16ReviewState.PENDING,
        "overall_status": assessment.overall_status,
        "selection_status": audit.status,
        "handling_tier": audit.scoped.handling_tier,
        "bundle_id": bundle_data["bundle_id"] if bundle_data else None,
        "bundle_version": bundle_data["version"] if bundle_data else None,
        "bundle_digest": audit.selected_bundle_digest,
        "release_digest": resolved_release_digest,
        "explanation_digest": snapshot_digest(audit.explanation),
        "verified_evidence_references": verified_refs,
        "blocker_ids": tuple(b.blocker_id for b in blockers),
        "corrective_action_ids": (),
        "human_review_reasons": tuple(assessment.human_review_requirements),
        "missing_requirements": tuple(assessment.missing_requirements),
        "disposition": None,
        "history": (),
        "is_legal_determination": False,
        "is_financial_decision": False,
        "is_settlement_authorization": False,
        "is_payment_authorization": False,
        "is_submission_authorization": False,
    }
    return _pack(data)


def apply_py16_review_transition(
    package: PY16ReviewPackage,
    *,
    actor_reference: str,
    actor_role: str,
    occurred_at: datetime,
    expected_revision: int,
    expected_package_digest: str,
    assessment_id: UUID,
    assessment_revision: int,
    assessment_digest: str,
    action: PY16ReviewAction | str,
    rationale: str,
    evidence_references: tuple[str, ...] | list[str],
    current_head_revision: int | None = None,
    open_blocker_count: int = 0,
    disposition: PY16ReviewDisposition | str | None = None,
    evidence_verifier=None,
) -> PY16ReviewPackage:
    """Enforce CAS, version currency, maker-checker separation, roles, and evidence revalidation."""
    package = PY16ReviewPackage.model_validate(package.model_dump(mode="python"))
    aware(occurred_at)
    if package.revision >= MAX_REVIEW_HISTORY_REVISIONS:
        raise PY16ReviewWorkflowError("review_history_limit", "Maximum review revision count reached.")
    if (
        expected_revision != package.revision
        or expected_package_digest != package.package_digest
        or assessment_id != package.assessment_id
        or assessment_revision != package.assessment_revision
        or assessment_digest != package.assessment_digest
    ):
        raise PY16ReviewWorkflowError("stale_review", "Review revision, digest, or assessment version mismatch.")
    if current_head_revision is not None and current_head_revision != package.assessment_revision:
        raise PY16ReviewWorkflowError(
            "stale_assessment_revision",
            "Stale review approvals cannot be reused after a newer assessment revision exists.",
        )

    if not isinstance(actor_reference, str) or not actor_reference.strip():
        raise PY16ReviewWorkflowError("invalid_actor", "Authenticated reviewer identity is required.")
    actor = actor_reference.strip()

    act = PY16ReviewAction(action)
    if act == PY16ReviewAction.REQUEST_REASSESSMENT:
        if actor_role not in _REASSESSMENT_ROLES:
            raise PY16ReviewWorkflowError("forbidden_role", "Role cannot request reassessment.")
    else:
        if actor_role not in _REVIEW_ROLES:
            raise PY16ReviewWorkflowError("forbidden_role", "Independent reviewer or supervisor role is required.")
        if actor == package.assessment_actor_reference:
            raise PY16ReviewWorkflowError(
                "maker_checker_violation",
                "Assessment creator cannot start, observe, complete, or reject their own readiness review.",
            )

    allowed_states, target_state = _TRANSITIONS[act]
    if package.state not in allowed_states:
        raise PY16ReviewWorkflowError(
            "invalid_transition",
            f"Action {act.value} is not permitted from review state {package.state.value}.",
        )
    if package.history and occurred_at < package.history[-1].occurred_at:
        raise PY16ReviewWorkflowError("nonmonotonic_timestamp", "Review timestamp cannot move backwards.")

    refs_tuple = tuple(evidence_references)
    all_refs_to_verify = set(refs_tuple)
    if act == PY16ReviewAction.COMPLETE:
        all_refs_to_verify.update(package.verified_evidence_references)
    if evidence_verifier is not None and evidence_verifier(actor, frozenset(all_refs_to_verify), occurred_at) is not True:
        raise PY16ReviewWorkflowError(
            "evidence_access_denied",
            "Referenced readiness or review evidence is missing, revoked, or unavailable.",
        )

    resolved_disp = PY16ReviewDisposition(disposition) if disposition is not None else package.disposition
    if act == PY16ReviewAction.REJECT:
        resolved_disp = PY16ReviewDisposition.REJECTED
    elif act == PY16ReviewAction.REQUEST_REASSESSMENT:
        resolved_disp = PY16ReviewDisposition.REASSESSMENT_REQUIRED
    elif act == PY16ReviewAction.COMPLETE:
        if resolved_disp == PY16ReviewDisposition.APPROVED_FOR_HANDOFF:
            if package.selection_status != "SELECTED" or package.overall_status not in {
                ReadinessStatus.READY_FOR_NEXT_STAGE,
                ReadinessStatus.READY_FOR_HUMAN_REVIEW,
            }:
                raise PY16ReviewWorkflowError(
                    "not_handoff_ready",
                    "Cannot approve handoff when readiness evaluation is not SELECTED/READY.",
                )
            if open_blocker_count > 0:
                raise PY16ReviewWorkflowError(
                    "unresolved_blockers",
                    "Cannot approve handoff while unresolved readiness blockers remain; request reassessment.",
                )

    try:
        event = PY16ReviewEvent(
            revision=package.revision + 1,
            actor_reference=actor,
            actor_role=actor_role,
            occurred_at=occurred_at,
            expected_revision=package.revision,
            expected_package_digest=package.package_digest,
            assessment_id=package.assessment_id,
            assessment_revision=package.assessment_revision,
            assessment_digest=package.assessment_digest,
            action=act,
            disposition=PY16ReviewDisposition(disposition) if disposition is not None else (
                PY16ReviewDisposition.REJECTED
                if act == PY16ReviewAction.REJECT
                else PY16ReviewDisposition.REASSESSMENT_REQUIRED
                if act == PY16ReviewAction.REQUEST_REASSESSMENT
                else None
            ),
            rationale=rationale,
            evidence_references=refs_tuple,
        )
    except ValueError as exc:
        raise PY16ReviewWorkflowError("invalid_review_event", str(exc)) from exc

    data = package.model_dump(mode="python", exclude={"package_digest"})
    data.update(
        revision=event.revision,
        state=target_state,
        disposition=resolved_disp,
        history=(*package.history, event),
    )
    return _pack(data)


def build_py16_corrective_action(
    *,
    blocker: PY16BlockerRecord,
    dispute_id: UUID,
    actor_reference: str,
    actor_role: str,
    occurred_at: datetime,
    action_summary: str,
    target_status: PY16BlockerState | str,
    evidence_references: tuple[str, ...],
    requires_reassessment: bool = True,
    action_id: UUID | None = None,
) -> PY16CorrectiveActionRecord:
    """Create tamper-evident corrective action bound to a blocker and assessment digest."""
    if actor_role not in _REASSESSMENT_ROLES:
        raise PY16ReviewWorkflowError("forbidden_role", "Role cannot record corrective actions.")
    body = dict(
        action_id=action_id or uuid4(),
        blocker_id=blocker.blocker_id,
        dispute_id=dispute_id,
        assessment_id=blocker.assessment_id,
        assessment_digest=blocker.assessment_digest,
        actor_reference=actor_reference.strip(),
        actor_role=actor_role,
        occurred_at=aware(occurred_at),
        action_summary=action_summary,
        target_status=PY16BlockerState(target_status),
        evidence_references=tuple(evidence_references),
        requires_reassessment=requires_reassessment,
    )
    return PY16CorrectiveActionRecord(**body, digest=snapshot_digest(body))


def build_py16_reassessment_event(
    *,
    dispute_id: UUID,
    scope_key: str,
    prior_assessment_id: UUID,
    prior_assessment_revision: int,
    prior_assessment_digest: str,
    requested_by_reference: str,
    requested_by_role: str,
    requested_at: datetime,
    trigger_reason: str,
    evidence_references: tuple[str, ...],
    prior_review: PY16ReviewPackage | None = None,
    new_assessment_id: UUID | None = None,
    new_assessment_revision: int | None = None,
    new_assessment_digest: str | None = None,
    corrective_action_ids: tuple[UUID, ...] = (),
    reassessment_id: UUID | None = None,
) -> tuple[PY16ReassessmentRecord, PY16ReviewPackage | None]:
    """Create immutable reassessment record and transition any open/completed prior review to REASSESSMENT_REQUIRED."""
    if requested_by_role not in _REASSESSMENT_ROLES:
        raise PY16ReviewWorkflowError("forbidden_role", "Role cannot request reassessment.")
    updated_review = prior_review
    if prior_review is not None and prior_review.state in {
        PY16ReviewState.PENDING,
        PY16ReviewState.IN_REVIEW,
        PY16ReviewState.COMPLETED,
    }:
        updated_review = apply_py16_review_transition(
            prior_review,
            actor_reference=requested_by_reference,
            actor_role=requested_by_role,
            occurred_at=requested_at,
            expected_revision=prior_review.revision,
            expected_package_digest=prior_review.package_digest,
            assessment_id=prior_assessment_id,
            assessment_revision=prior_assessment_revision,
            assessment_digest=prior_assessment_digest,
            action=PY16ReviewAction.REQUEST_REASSESSMENT,
            disposition=PY16ReviewDisposition.REASSESSMENT_REQUIRED,
            rationale=trigger_reason,
            evidence_references=evidence_references,
        )
    body = dict(
        reassessment_id=reassessment_id or uuid4(),
        dispute_id=dispute_id,
        scope_key=scope_key,
        prior_assessment_id=prior_assessment_id,
        prior_assessment_revision=prior_assessment_revision,
        prior_assessment_digest=prior_assessment_digest,
        prior_review_id=prior_review.review_id if prior_review else None,
        prior_review_digest=prior_review.package_digest if prior_review else None,
        new_assessment_id=new_assessment_id,
        new_assessment_revision=new_assessment_revision,
        new_assessment_digest=new_assessment_digest,
        requested_by_reference=requested_by_reference.strip(),
        requested_by_role=requested_by_role,
        requested_at=aware(requested_at),
        trigger_reason=trigger_reason,
        corrective_action_ids=tuple(corrective_action_ids),
        evidence_references=tuple(evidence_references),
    )
    return PY16ReassessmentRecord(**body, digest=snapshot_digest(body)), updated_review
