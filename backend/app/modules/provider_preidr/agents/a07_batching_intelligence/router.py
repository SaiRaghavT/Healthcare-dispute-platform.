"""Authenticated access to A07 batching assessments."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import require_permission
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.assessment_repository import batch_repository
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import BatchAssessmentResult
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context

router = APIRouter(
    prefix="/batching",
    tags=["A07 - Batching Intelligence"],
    dependencies=[Depends(require_permission("claim:view"))],
)


@router.post("/generate")
@router.post("/assess")
@router.post("/{assessment_id}/review")
@router.post("/{assessment_id}/regenerate")
def blocked_batch_operation(provider: ProviderContext = Depends(get_provider_context)):
    raise HTTPException(
        status_code=409,
        detail={
            "code": "AUTHORIZED_BATCH_CANDIDATES_REQUIRED",
            "message": "Batch operations require persisted claim, eligibility, and deadline evidence.",
        },
    )


@router.get("/{assessment_id}", response_model=BatchAssessmentResult)
def get_assessment(
    assessment_id: str,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> BatchAssessmentResult:
    assessment = batch_repository.get_assessment(str(provider.organization_id), assessment_id, db=db)
    if assessment is None:
        raise HTTPException(status_code=404, detail="Batch assessment not found.")
    return assessment


@router.get("", response_model=list[BatchAssessmentResult])
def list_assessments(
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> list[BatchAssessmentResult]:
    return batch_repository.list_assessments(str(provider.organization_id), db=db)
