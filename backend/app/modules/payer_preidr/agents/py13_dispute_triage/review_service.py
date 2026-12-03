"""Pure state-machine, evidence revalidation, and maker-checker verification for PY-13 human reviews."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import GovernedTriageResult
from .governance_service import verify_triage_evaluation_replay
from .review_schemas import (
    MAX_REVIEW_HISTORY_REVISIONS,
    MAX_REVIEW_PACKAGE_BYTES,
    PY13ReviewAction,
    PY13ReviewDisposition,
    PY13ReviewEvent,
    PY13ReviewPackage,
    PY13ReviewState,
)


class PY13ReviewWorkflowError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


_TRANSITIONS: dict[PY13ReviewAction, tuple[frozenset[PY13ReviewState], PY13ReviewState]] = {
    PY13ReviewAction.START: (frozenset({PY13ReviewState.PENDING}), PY13ReviewState.IN_REVIEW),
    PY13ReviewAction.OBSERVE: (frozenset({PY13ReviewState.IN_REVIEW}), PY13ReviewState.IN_REVIEW),
    PY13ReviewAction.REQUEST_INFORMATION: (frozenset({PY13ReviewState.IN_REVIEW}), PY13ReviewState.PENDING),
    PY13ReviewAction.COMPLETE: (frozenset({PY13ReviewState.IN_REVIEW}), PY13ReviewState.COMPLETED),
    PY13ReviewAction.REJECT: (
        frozenset({PY13ReviewState.PENDING, PY13ReviewState.IN_REVIEW}),
        PY13ReviewState.REJECTED,
    ),
}


def _pack(data: dict) -> PY13ReviewPackage:
    package = PY13ReviewPackage(**data, package_digest=snapshot_digest(data))
    if len(snapshot_json(package).encode("utf-8")) > MAX_REVIEW_PACKAGE_BYTES:
        raise PY13ReviewWorkflowError("review_history_limit", "Review package exceeds storage byte budget.")
    return package


def create_py13_review_package(
    governed_result: GovernedTriageResult,
    *,
    dispute_id: UUID,
    payer_organization_id: UUID,
    assessment_digest: str,
    assessment_actor_reference: str,
    review_id: UUID | None = None,
) -> PY13ReviewPackage:
    """Create initial immutable-backed PY-13 review package without modifying priority or tier outputs."""
    if not isinstance(governed_result, GovernedTriageResult):
        raise PY13ReviewWorkflowError("invalid_governed_result", "GovernedTriageResult is required.")
    verify_triage_evaluation_replay(governed_result.audit)
    assessment = governed_result.assessment
    if assessment.dispute_id != str(dispute_id):
        raise PY13ReviewWorkflowError("assessment_dispute_mismatch", "Assessment dispute_id disagrees with scope.")
    if not isinstance(assessment_actor_reference, str) or not assessment_actor_reference.strip():
        raise PY13ReviewWorkflowError("invalid_actor", "Assessment actor identity is required.")

    needs_review = bool(assessment.human_review_required or assessment.escalation_required)
    initial_state = PY13ReviewState.PENDING if needs_review else PY13ReviewState.NOT_REQUIRED
    data = {
        "review_id": review_id or uuid4(),
        "dispute_id": dispute_id,
        "payer_organization_id": payer_organization_id,
        "assessment_id": assessment.assessment_id,
        "assessment_digest": assessment_digest,
        "assessment_actor_reference": assessment_actor_reference.strip(),
        "revision": 0,
        "state": initial_state,
        "priority_status": assessment.priority_status,
        "priority": assessment.priority,
        "tier_status": governed_result.tier_status,
        "handling_tier": governed_result.handling_tier,
        "explanation_digest": governed_result.audit.explanation_digest,
        "review_reasons": tuple(assessment.human_review_reasons),
        "conflict_codes": tuple(governed_result.explanation.conflict_codes),
        "missing_information": tuple(assessment.missing_information),
        "escalation_required": bool(assessment.escalation_required),
        "history": (),
        "is_legal_determination": False,
        "is_financial_decision": False,
        "is_settlement_authorization": False,
        "is_payment_authorization": False,
        "is_filing_authorization": False,
    }
    return _pack(data)


def apply_py13_review_transition(
    package: PY13ReviewPackage,
    *,
    actor_reference: str,
    occurred_at: datetime,
    expected_revision: int,
    expected_package_digest: str,
    assessment_digest: str,
    action: PY13ReviewAction | str,
    rationale: str,
    evidence_references: tuple[str, ...] | list[str],
    disposition: PY13ReviewDisposition | str | None = None,
    evidence_verifier=None,
) -> PY13ReviewPackage:
    """Validate CAS, maker-checker segregation, evidence access, and state transitions cleanly."""
    package = PY13ReviewPackage.model_validate(package.model_dump(mode="python"))
    aware(occurred_at)
    if package.revision >= MAX_REVIEW_HISTORY_REVISIONS:
        raise PY13ReviewWorkflowError("review_history_limit", "Maximum review revision count reached.")
    if (
        expected_revision != package.revision
        or expected_package_digest != package.package_digest
        or assessment_digest != package.assessment_digest
    ):
        raise PY13ReviewWorkflowError("stale_review", "Review revision, digest, or assessment digest changed.")
    if not isinstance(actor_reference, str) or not actor_reference.strip():
        raise PY13ReviewWorkflowError("invalid_actor", "Authenticated reviewer identity is required.")
    actor = actor_reference.strip()
    if actor == package.assessment_actor_reference:
        raise PY13ReviewWorkflowError(
            "maker_checker_violation",
            "Assessment creator cannot start, observe, complete, or reject their own triage review.",
        )

    act = PY13ReviewAction(action)
    allowed_states, target_state = _TRANSITIONS[act]
    if package.state not in allowed_states:
        raise PY13ReviewWorkflowError(
            "invalid_transition",
            f"Action {act.value} is not permitted from review state {package.state.value}.",
        )
    if package.history and occurred_at < package.history[-1].occurred_at:
        raise PY13ReviewWorkflowError("nonmonotonic_timestamp", "Review transition timestamp cannot move backwards.")

    refs_tuple = tuple(evidence_references)
    if evidence_verifier is not None and evidence_verifier(actor, frozenset(refs_tuple), occurred_at) is not True:
        raise PY13ReviewWorkflowError(
            "evidence_access_denied",
            "Referenced review evidence is missing, revoked, or unavailable to reviewer.",
        )

    resolved_disp = PY13ReviewDisposition(disposition) if disposition is not None else None
    if act == PY13ReviewAction.REJECT and resolved_disp is None:
        resolved_disp = PY13ReviewDisposition.REJECTED

    try:
        event = PY13ReviewEvent(
            revision=package.revision + 1,
            actor_reference=actor,
            occurred_at=occurred_at,
            expected_revision=package.revision,
            expected_package_digest=package.package_digest,
            assessment_id=package.assessment_id,
            assessment_digest=package.assessment_digest,
            action=act,
            disposition=resolved_disp,
            rationale=rationale,
            evidence_references=refs_tuple,
        )
    except ValueError as exc:
        raise PY13ReviewWorkflowError("invalid_review_event", str(exc)) from exc

    data = package.model_dump(mode="python", exclude={"package_digest"})
    data.update(revision=event.revision, state=target_state, history=(*package.history, event))
    return _pack(data)
