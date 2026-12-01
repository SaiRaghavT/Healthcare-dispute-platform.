"""A07 assessment from tenant-scoped persisted inputs, used by API and workflow."""

from uuid import UUID

from sqlalchemy.orm import Session

from .agent import a07_agent
from .assessment_repository import batch_repository
from .persisted_candidates import CandidateUnresolved, current_evaluation_date, load_owned_claim, resolve_candidate
from .schemas import BatchAssessmentResult, BatchGenerationRequest, PersistedBatchRequest, PersistedCandidateSelection, UnresolvedClaim


def assess_persisted_batch(
    request: PersistedBatchRequest, organization: UUID, db: Session, *, regenerate: bool = False,
) -> BatchAssessmentResult:
    as_of = current_evaluation_date()
    claim_ids = {item.canonical_claim_id for item in request.candidates}
    if len(claim_ids) != len(request.candidates):
        raise ValueError("Choose at least two distinct canonical claims.")

    candidates = []
    evidence = []
    unresolved = []
    for selected in request.candidates:
        claim = load_owned_claim(db, organization, selected.canonical_claim_id)
        if claim is None:
            raise LookupError("Canonical claim unavailable in this provider organization.")
        try:
            candidate, references = resolve_candidate(db, claim, selected, as_of)
        except CandidateUnresolved as exc:
            unresolved.append(UnresolvedClaim(claim_id=str(selected.canonical_claim_id), reason=str(exc)))
            continue
        candidates.append(candidate)
        evidence.append(references)

    result = a07_agent.service.generate_and_validate_batches(BatchGenerationRequest(
        tenant_id=str(organization), claims=candidates, as_of_date=as_of, use_llm_assist=False,
    ))
    groups = [group for group in result.proposed_batches if len(set(group.claim_ids)) >= 2]
    singleton_lines = {line for group in result.proposed_batches if len(set(group.claim_ids)) < 2
                       for line in group.line_item_ids}
    result = result.model_copy(update={
        "candidate_selections": tuple(request.candidates),
        "candidate_evidence": tuple(evidence),
        "total_claims_evaluated": len(request.candidates),
        "proposed_batches": groups,
        "unresolved_claims": [*result.unresolved_claims, *unresolved],
        "unassigned_line_items": sorted(set(result.unassigned_line_items) | singleton_lines),
    })
    return batch_repository.save_assessment(result, db=db, evaluation_date=as_of, regenerate=regenerate)


def node_a07_batching_intelligence(state: dict) -> dict:
    """Assess explicitly selected claims from the provider's persisted evidence."""
    requested = state.get("run_batching_intelligence", False)
    claim_ids = state.get("batching_claim_ids")
    db = state.get("db_session")
    organization_id = state.get("organization_id")
    reason = "Authorized persisted batching candidates are required."
    if requested and claim_ids and db is not None and organization_id is not None:
        try:
            result = assess_persisted_batch(PersistedBatchRequest(candidates=[
                PersistedCandidateSelection(canonical_claim_id=claim_id) for claim_id in claim_ids
            ]), organization_id, db)
        except (ValueError, LookupError) as exc:
            reason = str(exc)
        else:
            return {
                "current_step": "a07_batching_intelligence",
                "batching_assessment_id": result.assessment_id,
                "batching_status": (
                    "UNRESOLVED" if not result.proposed_batches
                    else result.proposed_batches[0].status.value
                ),
                "proposed_batches_count": len(result.proposed_batches),
                "batched_groups": [item.model_dump(mode="json") for item in result.proposed_batches],
                "incompatible_batch_claims": [item.model_dump(mode="json") for item in result.incompatible_claims],
                "unresolved_batch_claims": [item.model_dump(mode="json") for item in result.unresolved_claims],
            }
    return {
        "current_step": "a07_batching_intelligence",
        "batching_assessment_id": None,
        "batching_status": "UNRESOLVED" if requested else "SKIPPED",
        "proposed_batches_count": 0,
        "batched_groups": [],
        "incompatible_batch_claims": [],
        "unresolved_batch_claims": ([{
            "claim_id": str(state["claim_id"]),
            "status": "UNASSESSED",
            "reason": reason,
        }] if requested and state.get("claim_id") else []),
    }
