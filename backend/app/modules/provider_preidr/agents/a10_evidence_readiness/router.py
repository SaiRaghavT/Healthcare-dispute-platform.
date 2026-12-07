"""FastAPI router for Agent A10: Evidence Readiness."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.agent import (
    EvidenceReadinessAgent,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    ClaimEvidenceReadinessReviewRequest,
    EvidenceReadinessRequest,
    EvidenceReadinessReviewRequest,
    EvidenceReadinessReviewHistory,
    EvidenceReadinessReviewRecord,
    EvidenceReadinessResponse,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalError,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
    require_active_dispute_party,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_service import (
    EvidenceReadinessService,
)
from backend.app.core.database import get_db
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_review_repository import (
    EvidenceReviewRepository,
)

router = APIRouter(
    prefix="/evidence-readiness",
    tags=["Evidence Readiness"],
)


@router.get("/health")
def evidence_readiness_health():
    return {
        "agent": "A10 Evidence Readiness",
        "status": "healthy",
    }


@router.post("/assess", response_model=EvidenceReadinessResponse)
def assess_evidence_readiness(
    request: EvidenceReadinessRequest,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Assess dispute evidence for an authenticated active dispute party."""
    require_active_dispute_party(
        dispute_id=request.dispute_id,
        organization_id=provider.organization_id,
    )
    agent = EvidenceReadinessAgent()
    try:
        return agent.assess_dispute(
            request=request,
            organization_id=provider.organization_id,
        )
    except EvidenceRetrievalError:
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve evidence for assessment.",
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Evidence readiness evaluation failed: {error}",
        )


@router.post("/assess/review", response_model=EvidenceReadinessResponse)
def review_evidence_readiness(
    request: EvidenceReadinessReviewRequest,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    """Apply authenticated reviewer decisions to current candidate findings."""
    require_active_dispute_party(
        dispute_id=request.assessment_request.dispute_id,
        organization_id=provider.organization_id,
    )
    agent = EvidenceReadinessAgent()
    try:
        assessment = agent.assess_dispute(
            request=request.assessment_request,
            organization_id=provider.organization_id,
        )
        reviewed = EvidenceReadinessService.apply_human_review(
            response=assessment,
            decisions=request.decisions,
            reviewer_id=provider.user_id,
        )
        EvidenceReviewRepository().add_reviewed_findings(
            db,
            response=reviewed,
            organization_id=provider.organization_id,
        )
        db.commit()
        return reviewed.model_copy(
            update={
                "limitations": [
                    *reviewed.limitations,
                    "Reviewer decisions were saved to the PostgreSQL review history.",
                ]
            }
        )
    except EvidenceRetrievalError:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve evidence for review.",
        )
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Evidence review failed: {error}",
        )


@router.get(
    "/assess/reviews/{assessment_id}",
    response_model=EvidenceReadinessReviewHistory,
)
def get_evidence_review_history(
    assessment_id: UUID,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    """Read saved reviewer decisions within the authenticated org scope."""
    repository = EvidenceReviewRepository()
    records = repository.find_by_assessment(
        db,
        assessment_id=assessment_id,
        organization_id=provider.organization_id,
    )
    if not records:
        raise HTTPException(status_code=404, detail="Review history not found.")

    require_active_dispute_party(
        dispute_id=records[0].dispute_id,
        organization_id=provider.organization_id,
    )
    return EvidenceReadinessReviewHistory(
        assessment_id=assessment_id,
        reviews=[
            EvidenceReadinessReviewRecord(
                review_id=record.review_id,
                assessment_id=record.assessment_id,
                organization_id=record.organization_id,
                dispute_id=record.dispute_id,
                reviewer_user_id=record.reviewer_user_id,
                stage=record.stage,
                checklist_version=record.checklist_version,
                requirement_code=record.requirement_code,
                automated_status=record.automated_status,
                decision=record.decision,
                source_references=record.source_references,
                review_notes=record.review_notes,
                reviewed_at=record.reviewed_at,
            )
            for record in records
        ],
    )


@router.post(
    "/assess/claim/{claim_id}",
    response_model=EvidenceReadinessResponse,
)
def assess_claim_evidence_readiness(
    claim_id: str,
    provider: ProviderContext = Depends(get_provider_context),
    stage: EvidenceStage = Query(EvidenceStage.INITIATION),
    service_type: str | None = Query(None),
    include_optional: bool = Query(True),
):
    """Assess evidence for a canonical claim within the authenticated org scope."""
    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = EvidenceReadinessAgent()
    try:
        return agent.assess_claim(
            claim_id=clean_claim_id,
            organization_id=provider.organization_id,
            stage=stage,
            service_type=service_type,
            include_optional=include_optional,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Claim evidence readiness evaluation failed: {error}",
        )


@router.post(
    "/assess/claim/{claim_id}/review",
    response_model=EvidenceReadinessResponse,
)
def review_claim_evidence_readiness(
    claim_id: str,
    request: ClaimEvidenceReadinessReviewRequest,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Apply authenticated reviewer decisions to claim-level A10 candidate findings."""
    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = EvidenceReadinessAgent()
    try:
        assessment = agent.assess_claim(
            claim_id=clean_claim_id,
            organization_id=provider.organization_id,
            stage=request.stage,
            service_type=request.service_type,
            include_optional=request.include_optional,
        )
        return EvidenceReadinessService.apply_human_review(
            response=assessment,
            decisions=request.decisions,
            reviewer_id=provider.user_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Claim evidence review failed: {error}",
        )

