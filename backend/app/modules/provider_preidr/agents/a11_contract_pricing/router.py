from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.agent import (
    ContractPricingAgent,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import (
    BenchmarkVerificationRequest,
    BenchmarkVerificationResponse,
    ContractPricingRequest,
    ContractPricingResponse,
    PricingCandidateQueueResponse,
    PricingCandidateReviewResponse,
    PricingCandidateReviewStatus,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalError,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
    require_active_dispute_party,
)
from backend.app.core.database import get_db


router = APIRouter(prefix="/contract-pricing", tags=["Contract Pricing Review"])


@router.post("/analyze", response_model=ContractPricingResponse)
def analyze_contract_pricing(
    request: ContractPricingRequest,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    require_active_dispute_party(
        dispute_id=request.dispute_id,
        organization_id=provider.organization_id,
    )
    agent = ContractPricingAgent()
    try:
        analysis = agent.analyze_dispute(
            request=request,
            organization_id=provider.organization_id,
            db=db,
        )
        result = agent.persist_analysis_candidates(
            response=analysis,
            organization_id=provider.organization_id,
            db=db,
        )
        db.commit()
        return result
    except EvidenceRetrievalError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Unable to retrieve dispute contract evidence.")
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Contract pricing review failed.")


@router.get("/candidates", response_model=PricingCandidateQueueResponse)
def list_contract_pricing_candidates(
    dispute_id: UUID,
    review_status: PricingCandidateReviewStatus | None = Query(default=None),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    require_active_dispute_party(
        dispute_id=dispute_id,
        organization_id=provider.organization_id,
    )
    return ContractPricingAgent.list_candidates(
        dispute_id=dispute_id,
        organization_id=provider.organization_id,
        db=db,
        review_status=review_status,
    )


@router.post(
    "/benchmarks/verify",
    response_model=BenchmarkVerificationResponse,
)
def verify_contract_pricing_candidate(
    request: BenchmarkVerificationRequest,
    reviewer: AuthPrincipal = Depends(require_permission("underpayment:execute")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    """Human-verify a current A11 candidate and persist it for A03."""
    require_active_dispute_party(
        dispute_id=request.dispute_id,
        organization_id=provider.organization_id,
    )
    agent = ContractPricingAgent()
    try:
        result = agent.verify_candidate(
            request=request,
            organization_id=provider.organization_id,
            reviewer_id=reviewer.user_id,
            db=db,
        )
        db.commit()
        return result
    except EvidenceRetrievalError:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve dispute contract evidence for review.",
        )
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Contract pricing benchmark verification failed.",
        )


@router.post(
    "/candidates/{candidate_id}/reject",
    response_model=PricingCandidateReviewResponse,
)
def reject_contract_pricing_candidate(
    candidate_id: UUID,
    dispute_id: UUID,
    reviewer: AuthPrincipal = Depends(require_permission("underpayment:execute")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    require_active_dispute_party(
        dispute_id=dispute_id,
        organization_id=provider.organization_id,
    )
    try:
        result = ContractPricingAgent.reject_candidate(
            dispute_id=dispute_id,
            candidate_id=candidate_id,
            organization_id=provider.organization_id,
            reviewer_id=reviewer.user_id,
            db=db,
        )
        db.commit()
        return result
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Contract pricing candidate rejection failed.",
        )
