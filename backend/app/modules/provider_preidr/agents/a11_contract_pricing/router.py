from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.agent import (
    ContractPricingAgent,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.claim_pricing import ClaimPricingService
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import (
    BenchmarkVerificationRequest,
    BenchmarkVerificationResponse,
    ClaimBenchmarkVerificationRequest,
    ClaimPricingResponse,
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
from backend.app.modules.provider_preidr.schemas.underpayment import VerifiedContractBenchmark
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    organization_membership_allows_a03,
)


router = APIRouter(prefix="/contract-pricing", tags=["Contract Pricing Review"])


@router.get("/canonical-claims/{claim_id}/benchmark-sources")
def list_claim_benchmark_sources(
    claim_id: UUID,
    _principal: AuthPrincipal = Depends(require_permission("claim:view")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> dict[UUID, str]:
    try:
        return ClaimPricingService(db, provider.organization_id).list_benchmark_sources(claim_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/canonical-claims/{claim_id}/analyze", response_model=ClaimPricingResponse)
def analyze_claim_pricing(
    claim_id: UUID,
    _principal: AuthPrincipal = Depends(require_permission("underpayment:view")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    try:
        return ClaimPricingService(db, provider.organization_id).analyze(claim_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/canonical-claims/{claim_id}/benchmarks/verify", response_model=VerifiedContractBenchmark)
def verify_claim_pricing(
    claim_id: UUID,
    request: ClaimBenchmarkVerificationRequest,
    reviewer: AuthPrincipal = Depends(require_permission("underpayment:execute")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    if not organization_membership_allows_a03(
        db, user_id=reviewer.user_id, provider_organization_id=provider.organization_id,
        action="underpayment:execute",
    ):
        raise HTTPException(status_code=403, detail="Provider administrator access is required to verify a benchmark.")
    try:
        benchmark = ClaimPricingService(db, provider.organization_id).verify(claim_id, request, reviewer.user_id)
        db.commit()
        return benchmark
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FileNotFoundError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail="The original contract file is unavailable.") from error
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error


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
        result = agent.analyze_and_persist_candidates(
            request=request,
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
