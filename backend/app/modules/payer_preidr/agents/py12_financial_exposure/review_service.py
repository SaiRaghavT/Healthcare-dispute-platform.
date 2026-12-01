"""Pure state-machine and maker-checker transition verification for PY-12 human reviews."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import GovernedFinancialResult
from .governance_service import verify_financial_evaluation_replay
from .review_schemas import (
    MAX_REVIEW_HISTORY_REVISIONS,
    MAX_REVIEW_PACKAGE_BYTES,
    PY12ReviewAction,
    PY12ReviewDisposition,
    PY12ReviewEvent,
    PY12ReviewPackage,
    PY12ReviewState,
)


class PY12ReviewWorkflowError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


_TRANSITIONS: dict[PY12ReviewAction, tuple[frozenset[PY12ReviewState], PY12ReviewState]] = {
    PY12ReviewAction.START: (frozenset({PY12ReviewState.PENDING}), PY12ReviewState.IN_REVIEW),
    PY12ReviewAction.OBSERVE: (frozenset({PY12ReviewState.IN_REVIEW}), PY12ReviewState.IN_REVIEW),
    PY12ReviewAction.REQUEST_INFORMATION: (frozenset({PY12ReviewState.IN_REVIEW}), PY12ReviewState.PENDING),
    PY12ReviewAction.COMPLETE: (frozenset({PY12ReviewState.IN_REVIEW}), PY12ReviewState.COMPLETED),
    PY12ReviewAction.REJECT: (
        frozenset({PY12ReviewState.PENDING, PY12ReviewState.IN_REVIEW}),
        PY12ReviewState.REJECTED,
    ),
}


def _pack(data: dict) -> PY12ReviewPackage:
    package = PY12ReviewPackage(**data, package_digest=snapshot_digest(data))
    if len(snapshot_json(package).encode("utf-8")) > MAX_REVIEW_PACKAGE_BYTES:
        raise PY12ReviewWorkflowError("review_history_limit", "Review package exceeds storage byte budget.")
    return package


def create_py12_review_package(
    governed_result: GovernedFinancialResult,
    *,
    dispute_id: UUID,
    payer_organization_id: UUID,
    assessment_digest: str,
    assessment_actor_reference: str,
    review_id: UUID | None = None,
) -> PY12ReviewPackage:
    """Create initial review package without mutating deterministic assessment calculations."""
    if not isinstance(governed_result, GovernedFinancialResult):
        raise PY12ReviewWorkflowError("invalid_governed_result", "GovernedFinancialResult is required.")
    verify_financial_evaluation_replay(governed_result.audit)
    assessment = governed_result.assessment
    if assessment.dispute_id != str(dispute_id):
        raise PY12ReviewWorkflowError("assessment_dispute_mismatch", "Assessment dispute_id disagrees with scope.")
    if not isinstance(assessment_actor_reference, str) or not assessment_actor_reference.strip():
        raise PY12ReviewWorkflowError("invalid_actor", "Assessment actor identity is required.")

    initial_state = (
        PY12ReviewState.PENDING if assessment.human_review_required else PY12ReviewState.NOT_REQUIRED
    )
    data = {
        "review_id": review_id or uuid4(),
        "dispute_id": dispute_id,
        "payer_organization_id": payer_organization_id,
        "assessment_id": assessment.assessment_id,
        "assessment_digest": assessment_digest,
        "assessment_actor_reference": assessment_actor_reference.strip(),
        "revision": 0,
        "state": initial_state,
        "classified_assumptions_digest": governed_result.audit.applied_assumptions_digest,
        "review_reasons": tuple(assessment.human_review_reasons),
        "conflict_codes": tuple(assessment.conflict_codes),
        "missing_information": tuple(assessment.missing_information),
        "history": (),
        "is_legal_determination": False,
        "is_settlement_authorization": False,
        "is_payment_authorization": False,
        "is_filing_authorization": False,
    }
    return _pack(data)


def apply_py12_review_transition(
    package: PY12ReviewPackage,
    *,
    actor_reference: str,
    occurred_at: datetime,
    expected_revision: int,
    expected_package_digest: str,
    assessment_digest: str,
    action: PY12ReviewAction | str,
    rationale: str,
    evidence_references: tuple[str, ...] | list[str],
    disposition: PY12ReviewDisposition | str | None = None,
    reviewed_scenario_ids: tuple[str, ...] | list[str] = (),
    valid_scenario_ids: frozenset[str] | None = None,
) -> PY12ReviewPackage:
    """Validate CAS, maker-checker segregation, and state machine before appending an immutable revision."""
    package = PY12ReviewPackage.model_validate(package.model_dump(mode="python"))
    aware(occurred_at)
    if package.revision >= MAX_REVIEW_HISTORY_REVISIONS:
        raise PY12ReviewWorkflowError("review_history_limit", "Maximum review revision count reached.")
    if (
        expected_revision != package.revision
        or expected_package_digest != package.package_digest
        or assessment_digest != package.assessment_digest
    ):
        raise PY12ReviewWorkflowError("stale_review", "Review revision, digest, or assessment digest changed.")
    if not isinstance(actor_reference, str) or not actor_reference.strip():
        raise PY12ReviewWorkflowError("invalid_actor", "Authenticated reviewer identity is required.")
    actor = actor_reference.strip()
    if actor == package.assessment_actor_reference:
        raise PY12ReviewWorkflowError(
            "maker_checker_violation",
            "Assessment creator cannot approve, start, or reject their own financial assessment review.",
        )

    act = PY12ReviewAction(action)
    allowed_states, target_state = _TRANSITIONS[act]
    if package.state not in allowed_states:
        raise PY12ReviewWorkflowError(
            "invalid_transition",
            f"Action {act.value} is not permitted from review state {package.state.value}.",
        )
    if package.history and occurred_at < package.history[-1].occurred_at:
        raise PY12ReviewWorkflowError("nonmonotonic_timestamp", "Review transition timestamp cannot move backwards.")

    refs_tuple = tuple(evidence_references)
    sc_tuple = tuple(reviewed_scenario_ids)
    if valid_scenario_ids is not None and any(sid not in valid_scenario_ids for sid in sc_tuple):
        raise PY12ReviewWorkflowError("invalid_scenario_binding", "Reviewed scenario ID not in assessment.")

    resolved_disp = PY12ReviewDisposition(disposition) if disposition is not None else None
    if act == PY12ReviewAction.REJECT and resolved_disp is None:
        resolved_disp = PY12ReviewDisposition.REJECTED

    try:
        event = PY12ReviewEvent(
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
            reviewed_scenario_ids=sc_tuple,
        )
    except ValueError as exc:
        raise PY12ReviewWorkflowError("invalid_review_event", str(exc)) from exc

    data = package.model_dump(mode="python", exclude={"package_digest"})
    data.update(revision=event.revision, state=target_state, history=(*package.history, event))
    return _pack(data)
