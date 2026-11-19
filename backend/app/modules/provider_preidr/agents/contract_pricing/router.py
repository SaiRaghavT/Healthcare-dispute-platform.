from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.contract_pricing.agent import (
    ContractPricingAgent,
)
from backend.app.modules.provider_preidr.agents.contract_pricing.schemas import (
    ContractPricingRequest,
    ContractPricingResponse,
)
from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_retrieval import (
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
        return agent.analyze_dispute(
            request=request,
            organization_id=provider.organization_id,
            db=db,
        )
    except EvidenceRetrievalError:
        raise HTTPException(status_code=500, detail="Unable to retrieve dispute contract evidence.")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception:
        raise HTTPException(status_code=500, detail="Contract pricing review failed.")
