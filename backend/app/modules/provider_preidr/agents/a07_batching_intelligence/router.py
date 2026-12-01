"""Authenticated A07 operations over persisted provider evidence."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import require_permission
from backend.app.modules.provider_preidr.repositories.organization_membership_repository import find_organization_membership
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context

from .assessment_repository import batch_repository
from .persisted_batching import assess_persisted_batch
from .persisted_candidates import CandidateUnresolved, current_evaluation_date, load_owned_claim, resolve_candidate
from .schemas import (
    BatchAssessmentResult,
    BatchReviewRequest,
    BatchingEligibilityStatus,
    HumanReviewStatus,
    PersistedBatchRequest,
    PersistedCandidateSelection,
)

router = APIRouter(
    prefix="/batching",
    tags=["A07 - Batching Intelligence"],
    dependencies=[Depends(require_permission("claim:view"))],
)


def _run_batch(
    request: PersistedBatchRequest, provider: ProviderContext, db: Session, *, regenerate: bool = False,
) -> BatchAssessmentResult:
    try:
        saved = assess_persisted_batch(request, provider.organization_id, db, regenerate=regenerate)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return saved


@router.post("/generate", response_model=BatchAssessmentResult, dependencies=[Depends(require_permission("claim:import"))])
@router.post("/assess", response_model=BatchAssessmentResult, dependencies=[Depends(require_permission("claim:import"))])
def assess_persisted_claims(
    request: PersistedBatchRequest,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> BatchAssessmentResult:
    return _run_batch(request, provider, db)


@router.get("/{assessment_id}", response_model=BatchAssessmentResult)
def get_assessment(
    assessment_id: str,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> BatchAssessmentResult:
    assessment = batch_repository.get_assessment(str(provider.organization_id), assessment_id, db=db)
    if assessment is None:
        raise HTTPException(404, "Batch assessment not found.")
    return assessment


@router.get("", response_model=list[BatchAssessmentResult])
def list_assessments(
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> list[BatchAssessmentResult]:
    return batch_repository.list_assessments(str(provider.organization_id), db=db)


def validate_review_inputs(db: Session, provider: ProviderContext, assessment: BatchAssessmentResult) -> None:
    if assessment.tenant_id != str(provider.organization_id):
        raise HTTPException(404, "Batch assessment not found.")
    groups = assessment.proposed_batches
    if not groups or any(group.status != BatchingEligibilityStatus.ELIGIBLE for group in groups):
        raise HTTPException(409, "Approval requires eligible proposed groups.")
    pins = {str(pin.canonical_claim_id): pin for pin in assessment.candidate_evidence}
    current_date = current_evaluation_date()
    checked = set()
    for group in groups:
        members = [pins.get(claim_id) for claim_id in group.claim_ids]
        if any(member is None for member in members) or len(set(group.claim_ids)) < 2:
            raise HTTPException(409, "The assessment has incomplete member provenance.")
        line_owner = {str(line.intake_line_id): str(member.canonical_claim_id)
                      for member in members for line in member.member_lines}
        if (len(set(group.line_item_ids)) != len(group.line_item_ids)
            or any(line not in line_owner for line in group.line_item_ids)
            or {line_owner[line] for line in group.line_item_ids} != set(group.claim_ids)):
            raise HTTPException(409, "Proposed lines do not match the persisted group membership.")
        for pin in members:
            if pin.canonical_claim_id in checked:
                continue
            claim = load_owned_claim(db, provider.organization_id, pin.canonical_claim_id)
            if claim is None:
                raise HTTPException(409, "A group member is no longer available.")
            try:
                _, refreshed = resolve_candidate(db, claim, PersistedCandidateSelection(
                    canonical_claim_id=pin.canonical_claim_id,
                    a05_determination_id=pin.a05_determination_id,
                    a06_assessment_id=pin.a06_assessment_id,
                ), current_date)
            except CandidateUnresolved as exc:
                raise HTTPException(409, str(exc)) from exc
            if refreshed != pin:
                raise HTTPException(409, "A group member's saved evidence changed. Regenerate the assessment.")
            checked.add(pin.canonical_claim_id)


@router.post("/{assessment_id}/review", response_model=BatchAssessmentResult,
             dependencies=[Depends(require_permission("provider:approve_dispute"))])
def review_assessment(
    assessment_id: UUID, review: BatchReviewRequest,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> BatchAssessmentResult:
    membership = find_organization_membership(
        db, user_id=provider.user_id, organization_id=provider.organization_id,
    )
    if (not membership or not membership.is_active
        or membership.role_name not in {"PROVIDER_REVIEWER", "PROVIDER_MANAGER", "PROVIDER_ADMIN"}):
        raise HTTPException(403, "An authorized provider reviewer is required.")
    tenant = str(provider.organization_id)
    locked = batch_repository.get_review_record(tenant, str(assessment_id), db)
    if locked is None:
        raise HTTPException(404, "Batch assessment not found.")
    assessment = get_assessment(str(assessment_id), provider, db)
    if not assessment.candidate_selections or assessment.human_review_status != HumanReviewStatus.PENDING:
        raise HTTPException(409, "This assessment cannot be reviewed. Generate a new assessment.")
    if review.reviewer_decision == HumanReviewStatus.PENDING:
        raise HTTPException(422, "Select an explicit review decision.")
    if review.reviewer_decision == HumanReviewStatus.APPROVED:
        validate_review_inputs(db, provider, assessment)
    reviewed = batch_repository.record_human_review(
        tenant, str(assessment_id), review.reviewer_decision, review.reviewer_notes,
        reviewed_by=str(provider.user_id), db=db,
    )
    db.commit()
    return reviewed


@router.post("/{assessment_id}/regenerate", response_model=BatchAssessmentResult,
             dependencies=[Depends(require_permission("claim:import"))])
def regenerate_assessment(
    assessment_id: UUID,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> BatchAssessmentResult:
    existing = get_assessment(str(assessment_id), provider, db)
    if not existing.candidate_selections:
        raise HTTPException(409, "Original candidate references are unavailable. Start a new assessment.")
    return _run_batch(PersistedBatchRequest(candidates=[
        PersistedCandidateSelection(canonical_claim_id=selection.canonical_claim_id)
        for selection in existing.candidate_selections
    ]), provider, db, regenerate=True)
