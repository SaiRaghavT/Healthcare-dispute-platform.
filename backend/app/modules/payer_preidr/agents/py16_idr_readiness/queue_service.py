"""Deterministic readiness escalation queue and assignment state transitions."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest, snapshot_json
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import ReadinessEvaluationSnapshot
from .governance_service import verify_readiness_evaluation_replay
from .queue_schemas import (
    MAX_QUEUE_HISTORY_REVISIONS,
    MAX_QUEUE_PACKAGE_BYTES,
    PY16QueueAction,
    PY16QueueEvent,
    PY16QueuePackage,
    PY16QueueState,
    PY16QueueType,
)
from .schemas import ReadinessStatus


class PY16QueueWorkflowError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


_TRANSITIONS: dict[PY16QueueAction, tuple[frozenset[PY16QueueState], PY16QueueState]] = {
    PY16QueueAction.ASSIGN: (
        frozenset({PY16QueueState.UNASSIGNED, PY16QueueState.ESCALATED, PY16QueueState.REASSESSMENT_REQUIRED}),
        PY16QueueState.ASSIGNED,
    ),
    PY16QueueAction.REASSIGN: (
        frozenset({PY16QueueState.ASSIGNED, PY16QueueState.IN_REVIEW, PY16QueueState.ESCALATED}),
        PY16QueueState.ASSIGNED,
    ),
    PY16QueueAction.ESCALATE: (
        frozenset({PY16QueueState.UNASSIGNED, PY16QueueState.ASSIGNED, PY16QueueState.IN_REVIEW}),
        PY16QueueState.ESCALATED,
    ),
    PY16QueueAction.START_REVIEW: (
        frozenset({PY16QueueState.UNASSIGNED, PY16QueueState.ASSIGNED, PY16QueueState.ESCALATED}),
        PY16QueueState.IN_REVIEW,
    ),
    PY16QueueAction.REQUEST_REASSESSMENT: (
        frozenset({PY16QueueState.UNASSIGNED, PY16QueueState.ASSIGNED, PY16QueueState.ESCALATED, PY16QueueState.IN_REVIEW, PY16QueueState.COMPLETED}),
        PY16QueueState.REASSESSMENT_REQUIRED,
    ),
    PY16QueueAction.COMPLETE: (
        frozenset({PY16QueueState.ASSIGNED, PY16QueueState.IN_REVIEW}),
        PY16QueueState.COMPLETED,
    ),
    PY16QueueAction.CLOSE: (
        frozenset({PY16QueueState.UNASSIGNED, PY16QueueState.ASSIGNED, PY16QueueState.ESCALATED, PY16QueueState.COMPLETED}),
        PY16QueueState.CLOSED,
    ),
}


def _pack(data: dict) -> PY16QueuePackage:
    package = PY16QueuePackage(**data, package_digest=snapshot_digest(data))
    if len(snapshot_json(package).encode("utf-8")) > MAX_QUEUE_PACKAGE_BYTES:
        raise PY16QueueWorkflowError("queue_history_limit", "Queue package exceeds storage byte budget.")
    return package


def create_py16_queue_package(
    audit: ReadinessEvaluationSnapshot,
    *,
    dispute_id: UUID,
    payer_organization_id: UUID,
    scope_key: str,
    assessment_revision: int,
    assessment_digest: str,
    assessment_actor_reference: str,
    blocker_count: int = 0,
    queue_entry_id: UUID | None = None,
) -> PY16QueuePackage:
    """Create initial readiness queue entry from a verified evaluation snapshot."""
    if not isinstance(audit, ReadinessEvaluationSnapshot):
        raise PY16QueueWorkflowError("invalid_audit", "ReadinessEvaluationSnapshot is required.")
    verify_readiness_evaluation_replay(audit)
    assessment = audit.assessment
    if assessment.dispute_id != str(dispute_id):
        raise PY16QueueWorkflowError("assessment_dispute_mismatch", "Assessment dispute_id disagrees with scope.")

    if audit.status != "SELECTED" or assessment.overall_status in {
        ReadinessStatus.CONFLICT,
        ReadinessStatus.NOT_READY,
        ReadinessStatus.UNKNOWN,
    }:
        queue_type = PY16QueueType.ESCALATION
        queue_state = PY16QueueState.ESCALATED
    elif assessment.human_review_requirements or assessment.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW or blocker_count > 0:
        queue_type = PY16QueueType.HUMAN_REVIEW
        queue_state = PY16QueueState.UNASSIGNED
    else:
        queue_type = PY16QueueType.STANDARD
        queue_state = PY16QueueState.UNASSIGNED

    bundle_data = restore_snapshot(audit.selected_bundle_snapshot) if audit.selected_bundle_snapshot else None
    data = {
        "queue_entry_id": queue_entry_id or uuid4(),
        "dispute_id": dispute_id,
        "payer_organization_id": payer_organization_id,
        "scope_key": scope_key,
        "assessment_id": assessment.assessment_id,
        "assessment_revision": assessment_revision,
        "assessment_digest": assessment_digest,
        "assessment_actor_reference": assessment_actor_reference.strip(),
        "revision": 0,
        "queue_type": queue_type,
        "queue_state": queue_state,
        "assigned_to_reference": None,
        "overall_status": assessment.overall_status,
        "selection_status": audit.status,
        "handling_tier": audit.scoped.handling_tier,
        "bundle_id": bundle_data["bundle_id"] if bundle_data else None,
        "bundle_version": bundle_data["version"] if bundle_data else None,
        "bundle_digest": audit.selected_bundle_digest,
        "human_review_required": bool(
            assessment.human_review_requirements
            or assessment.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
            or blocker_count > 0
        ),
        "blocker_count": blocker_count,
        "history": (),
        "is_legal_determination": False,
        "is_financial_decision": False,
        "is_settlement_authorization": False,
        "is_payment_authorization": False,
        "is_submission_authorization": False,
    }
    return _pack(data)


def apply_py16_queue_transition(
    package: PY16QueuePackage,
    *,
    actor_reference: str,
    occurred_at: datetime,
    expected_revision: int,
    expected_package_digest: str,
    assessment_id: UUID,
    assessment_revision: int,
    assessment_digest: str,
    action: PY16QueueAction | str,
    rationale: str,
    evidence_references: tuple[str, ...] | list[str],
    target_assignee_reference: str | None = None,
    assignee_verifier=None,
    evidence_verifier=None,
) -> PY16QueuePackage:
    """Enforce single-assignee routing, CAS, assignee grant check, and evidence access."""
    package = PY16QueuePackage.model_validate(package.model_dump(mode="python"))
    aware(occurred_at)
    if package.revision >= MAX_QUEUE_HISTORY_REVISIONS:
        raise PY16QueueWorkflowError("queue_history_limit", "Maximum queue revision count reached.")
    if (
        expected_revision != package.revision
        or expected_package_digest != package.package_digest
        or assessment_id != package.assessment_id
        or assessment_revision != package.assessment_revision
        or assessment_digest != package.assessment_digest
    ):
        raise PY16QueueWorkflowError("stale_queue", "Queue revision, digest, or assessment version mismatch.")
    if not isinstance(actor_reference, str) or not actor_reference.strip():
        raise PY16QueueWorkflowError("invalid_actor", "Authenticated queue actor is required.")
    actor = actor_reference.strip()

    act = PY16QueueAction(action)
    allowed_states, target_state = _TRANSITIONS[act]
    if package.queue_state not in allowed_states:
        raise PY16QueueWorkflowError(
            "invalid_transition",
            f"Queue action {act.value} is not permitted from state {package.queue_state.value}.",
        )
    if package.history and occurred_at < package.history[-1].occurred_at:
        raise PY16QueueWorkflowError("nonmonotonic_timestamp", "Queue transition timestamp cannot move backwards.")

    refs_tuple = tuple(evidence_references)
    if evidence_verifier is not None and evidence_verifier(actor, frozenset(refs_tuple), occurred_at) is not True:
        raise PY16QueueWorkflowError("evidence_access_denied", "Referenced queue evidence is missing or unavailable.")

    target_assignee = target_assignee_reference.strip() if isinstance(target_assignee_reference, str) else None
    next_assignee = package.assigned_to_reference
    next_queue_type = package.queue_type
    if act in {PY16QueueAction.ASSIGN, PY16QueueAction.REASSIGN}:
        if not target_assignee:
            raise PY16QueueWorkflowError("assignee_required", f"{act.value} requires a target_assignee_reference.")
        if target_assignee == package.assessment_actor_reference and package.queue_type == PY16QueueType.HUMAN_REVIEW:
            raise PY16QueueWorkflowError(
                "maker_checker_violation",
                "Assessment creator cannot be assigned as human reviewer for their own readiness assessment.",
            )
        if assignee_verifier is not None and assignee_verifier(target_assignee, occurred_at) is not True:
            raise PY16QueueWorkflowError("unauthorized_assignee", "Target assignee lacks active dispute/scope grant.")
        next_assignee = target_assignee
    elif act == PY16QueueAction.ESCALATE:
        next_queue_type = PY16QueueType.ESCALATION
        if target_assignee:
            if assignee_verifier is not None and assignee_verifier(target_assignee, occurred_at) is not True:
                raise PY16QueueWorkflowError("unauthorized_assignee", "Escalation target lacks active grant.")
            next_assignee = target_assignee
    elif act == PY16QueueAction.REQUEST_REASSESSMENT:
        next_queue_type = PY16QueueType.REASSESSMENT
    elif act == PY16QueueAction.CLOSE:
        next_assignee = None
    elif act in {PY16QueueAction.START_REVIEW, PY16QueueAction.COMPLETE}:
        if actor == package.assessment_actor_reference:
            raise PY16QueueWorkflowError("maker_checker_violation", "Creator cannot start or complete own review queue.")
        if next_assignee is None:
            next_assignee = actor

    event = PY16QueueEvent(
        revision=package.revision + 1,
        actor_reference=actor,
        occurred_at=occurred_at,
        expected_revision=package.revision,
        expected_package_digest=package.package_digest,
        assessment_id=package.assessment_id,
        assessment_digest=package.assessment_digest,
        action=act,
        target_queue_type=next_queue_type,
        target_state=target_state,
        previous_assignee_reference=package.assigned_to_reference,
        target_assignee_reference=next_assignee,
        rationale=rationale,
        evidence_references=refs_tuple,
    )
    data = package.model_dump(mode="python", exclude={"package_digest"})
    data.update(
        revision=event.revision,
        queue_type=next_queue_type,
        queue_state=target_state,
        assigned_to_reference=next_assignee,
        history=(*package.history, event),
    )
    return _pack(data)
