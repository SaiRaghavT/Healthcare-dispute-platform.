"""Deterministic governed triage queue and assignment state transitions."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import GovernedTriageResult
from .governance_service import verify_triage_evaluation_replay
from .queue_schemas import (
    MAX_QUEUE_HISTORY_REVISIONS,
    MAX_QUEUE_PACKAGE_BYTES,
    PY13QueueAction,
    PY13QueueEvent,
    PY13QueuePackage,
    PY13QueueState,
    PY13QueueType,
)


class PY13QueueWorkflowError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


_TRANSITIONS: dict[PY13QueueAction, tuple[frozenset[PY13QueueState], PY13QueueState]] = {
    PY13QueueAction.ASSIGN: (
        frozenset({PY13QueueState.UNASSIGNED, PY13QueueState.ESCALATED}),
        PY13QueueState.ASSIGNED,
    ),
    PY13QueueAction.REASSIGN: (
        frozenset({PY13QueueState.ASSIGNED, PY13QueueState.IN_REVIEW, PY13QueueState.ESCALATED}),
        PY13QueueState.ASSIGNED,
    ),
    PY13QueueAction.ESCALATE: (
        frozenset({PY13QueueState.UNASSIGNED, PY13QueueState.ASSIGNED, PY13QueueState.IN_REVIEW}),
        PY13QueueState.ESCALATED,
    ),
    PY13QueueAction.START_REVIEW: (
        frozenset({PY13QueueState.UNASSIGNED, PY13QueueState.ASSIGNED, PY13QueueState.ESCALATED}),
        PY13QueueState.IN_REVIEW,
    ),
    PY13QueueAction.COMPLETE: (
        frozenset({PY13QueueState.ASSIGNED, PY13QueueState.IN_REVIEW}),
        PY13QueueState.COMPLETED,
    ),
    PY13QueueAction.CLOSE: (
        frozenset(
            {
                PY13QueueState.UNASSIGNED,
                PY13QueueState.ASSIGNED,
                PY13QueueState.ESCALATED,
                PY13QueueState.COMPLETED,
            }
        ),
        PY13QueueState.CLOSED,
    ),
}


def _pack(data: dict) -> PY13QueuePackage:
    package = PY13QueuePackage(**data, package_digest=snapshot_digest(data))
    if len(snapshot_json(package).encode("utf-8")) > MAX_QUEUE_PACKAGE_BYTES:
        raise PY13QueueWorkflowError("queue_history_limit", "Queue package exceeds storage byte budget.")
    return package


def create_py13_queue_package(
    governed_result: GovernedTriageResult,
    *,
    dispute_id: UUID,
    payer_organization_id: UUID,
    assessment_digest: str,
    queue_entry_id: UUID | None = None,
) -> PY13QueuePackage:
    """Create initial queue entry from verified governed evaluation without inventing owners or tiers."""
    if not isinstance(governed_result, GovernedTriageResult):
        raise PY13QueueWorkflowError("invalid_governed_result", "GovernedTriageResult is required.")
    verify_triage_evaluation_replay(governed_result.audit)
    assessment = governed_result.assessment
    if assessment.dispute_id != str(dispute_id):
        raise PY13QueueWorkflowError("assessment_dispute_mismatch", "Assessment dispute_id disagrees with scope.")

    if assessment.escalation_required:
        queue_type = PY13QueueType.ESCALATION
        queue_state = PY13QueueState.ESCALATED
    elif assessment.human_review_required or governed_result.selection_status != "SELECTED":
        queue_type = PY13QueueType.HUMAN_REVIEW
        queue_state = PY13QueueState.UNASSIGNED
    else:
        queue_type = PY13QueueType.STANDARD
        queue_state = PY13QueueState.UNASSIGNED

    lineage = governed_result.explanation.governance_lineage
    data = {
        "queue_entry_id": queue_entry_id or uuid4(),
        "dispute_id": dispute_id,
        "payer_organization_id": payer_organization_id,
        "assessment_id": assessment.assessment_id,
        "assessment_digest": assessment_digest,
        "revision": 0,
        "queue_type": queue_type,
        "queue_state": queue_state,
        "assigned_to_reference": None,
        "priority_status": assessment.priority_status,
        "priority": assessment.priority,
        "selection_status": governed_result.selection_status,
        "tier_status": governed_result.tier_status,
        "handling_tier": governed_result.handling_tier,
        "bundle_id": lineage.bundle_id,
        "bundle_version": lineage.bundle_version,
        "bundle_digest": lineage.bundle_digest,
        "escalation_required": bool(assessment.escalation_required),
        "escalation_reasons": tuple(assessment.escalation_reasons),
        "human_review_required": bool(assessment.human_review_required),
        "history": (),
        "is_legal_determination": False,
        "is_financial_decision": False,
        "is_settlement_authorization": False,
        "is_payment_authorization": False,
        "is_filing_authorization": False,
    }
    return _pack(data)


def apply_py13_queue_transition(
    package: PY13QueuePackage,
    *,
    actor_reference: str,
    occurred_at: datetime,
    expected_revision: int,
    expected_package_digest: str,
    assessment_digest: str,
    action: PY13QueueAction | str,
    rationale: str,
    evidence_references: tuple[str, ...] | list[str],
    target_assignee_reference: str | None = None,
    assignee_verifier=None,
    evidence_verifier=None,
) -> PY13QueuePackage:
    """Apply CAS-checked single-assignee queue transition with strict duplicate-assignment rejection."""
    package = PY13QueuePackage.model_validate(package.model_dump(mode="python"))
    aware(occurred_at)
    if package.revision >= MAX_QUEUE_HISTORY_REVISIONS:
        raise PY13QueueWorkflowError("queue_history_limit", "Maximum queue revision count reached.")
    if (
        expected_revision != package.revision
        or expected_package_digest != package.package_digest
        or assessment_digest != package.assessment_digest
    ):
        raise PY13QueueWorkflowError("stale_queue_entry", "Queue revision, digest, or assessment digest changed.")
    if not isinstance(actor_reference, str) or not actor_reference.strip():
        raise PY13QueueWorkflowError("invalid_actor", "Authenticated actor identity is required.")
    actor = actor_reference.strip()
    act = PY13QueueAction(action)
    if (
        act == PY13QueueAction.ASSIGN
        and package.assigned_to_reference is not None
        and package.queue_state not in {PY13QueueState.COMPLETED, PY13QueueState.CLOSED}
    ):
        raise PY13QueueWorkflowError("already_assigned", "Queue entry already has an active assignee; use REASSIGN.")
    allowed_states, target_state = _TRANSITIONS[act]
    if package.queue_state not in allowed_states:
        raise PY13QueueWorkflowError(
            "invalid_transition",
            f"Action {act.value} is not permitted from queue state {package.queue_state.value}.",
        )
    if package.history and occurred_at < package.history[-1].occurred_at:
        raise PY13QueueWorkflowError("nonmonotonic_timestamp", "Queue transition timestamp cannot move backwards.")

    refs_tuple = tuple(evidence_references)
    if evidence_verifier is not None and evidence_verifier(actor, frozenset(refs_tuple), occurred_at) is not True:
        raise PY13QueueWorkflowError(
            "evidence_access_denied",
            "Referenced queue evidence is missing, revoked, or unavailable.",
        )

    cleaned_target = target_assignee_reference.strip() if isinstance(target_assignee_reference, str) else None
    if target_assignee_reference is not None and not cleaned_target:
        raise PY13QueueWorkflowError("invalid_assignee", "target_assignee_reference cannot be blank.")

    target_queue = package.queue_type
    next_assignee = package.assigned_to_reference

    if act == PY13QueueAction.ASSIGN:
        if package.assigned_to_reference is not None:
            raise PY13QueueWorkflowError("already_assigned", "Queue entry already has an active assignee; use REASSIGN.")
        if cleaned_target is None:
            raise PY13QueueWorkflowError("assignee_required", "ASSIGN requires target_assignee_reference.")
        next_assignee = cleaned_target
    elif act == PY13QueueAction.REASSIGN:
        if package.assigned_to_reference is None:
            raise PY13QueueWorkflowError("not_assigned", "REASSIGN requires an existing active assignee.")
        if cleaned_target is None:
            raise PY13QueueWorkflowError("assignee_required", "REASSIGN requires target_assignee_reference.")
        if cleaned_target == package.assigned_to_reference:
            raise PY13QueueWorkflowError("redundant_reassignment", "New assignee must differ from active assignee.")
        next_assignee = cleaned_target
    elif act == PY13QueueAction.ESCALATE:
        target_queue = PY13QueueType.ESCALATION
        if cleaned_target is not None:
            next_assignee = cleaned_target
    elif act == PY13QueueAction.START_REVIEW:
        if package.assigned_to_reference is None:
            next_assignee = cleaned_target or actor
        elif package.assigned_to_reference != actor and cleaned_target != actor:
            raise PY13QueueWorkflowError("assignee_mismatch", "Assigned queue item can only be started by its assignee.")
    elif act == PY13QueueAction.COMPLETE:
        if package.assigned_to_reference is not None and package.assigned_to_reference != actor:
            raise PY13QueueWorkflowError("assignee_mismatch", "Assigned queue item can only be completed by its assignee.")
    elif act == PY13QueueAction.CLOSE:
        next_assignee = None

    if (
        act in {PY13QueueAction.ASSIGN, PY13QueueAction.REASSIGN, PY13QueueAction.ESCALATE, PY13QueueAction.START_REVIEW}
        and next_assignee is not None
        and assignee_verifier is not None
        and assignee_verifier(next_assignee, occurred_at) is not True
    ):
        raise PY13QueueWorkflowError(
            "assignee_not_authorized",
            "Target assignee lacks an active dispute-scoped grant.",
        )

    try:
        event = PY13QueueEvent(
            revision=package.revision + 1,
            actor_reference=actor,
            occurred_at=occurred_at,
            expected_revision=package.revision,
            expected_package_digest=package.package_digest,
            assessment_id=package.assessment_id,
            assessment_digest=package.assessment_digest,
            action=act,
            target_queue_type=target_queue,
            target_state=target_state,
            previous_assignee_reference=package.assigned_to_reference,
            target_assignee_reference=next_assignee,
            rationale=rationale,
            evidence_references=refs_tuple,
        )
    except ValueError as exc:
        raise PY13QueueWorkflowError("invalid_queue_event", str(exc)) from exc

    data = package.model_dump(mode="python", exclude={"package_digest"})
    data.update(
        revision=event.revision,
        queue_type=target_queue,
        queue_state=target_state,
        assigned_to_reference=next_assignee,
        history=(*package.history, event),
    )
    return _pack(data)
