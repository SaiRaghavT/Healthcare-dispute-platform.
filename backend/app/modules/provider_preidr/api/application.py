"""FastAPI routers for the Provider Pre-IDR Engine module."""

from fastapi import FastAPI

from backend.app.modules.provider_preidr.api.a01_claim_intake import (
    router as provider_preidr_router,
)
from backend.app.modules.provider_preidr.api.a02_claim_analysis import (
    router as a02_claim_analysis_router,
)
from backend.app.modules.provider_preidr.api.remittance import router as remittance_router
from backend.app.modules.provider_preidr.api.auth import router as auth_router
from backend.app.modules.provider_preidr.api.a03_underpayment import router as a03_underpayment_router
from backend.app.modules.provider_preidr.api.canonical_claims import router as canonical_claim_router
from backend.app.modules.provider_preidr.api.canonical_claims import association_router
from backend.app.modules.provider_preidr.agents.a08_document_intake.router import (
    router as document_router,
)
from backend.app.modules.provider_preidr.agents.a09_document_intelligence.router import (
    router as document_intelligence_router,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.router import (
    router as evidence_readiness_router,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.router import (
    router as carc_rarc_router,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.router import (
    router as federal_idr_router,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.router import (
    router as deadline_intelligence_router,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.router import (
    router as batching_router,
)
from backend.app.modules.provider_preidr.api.workflow import (
    router as workflow_router,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.router import (
    router as contract_pricing_router,
)

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.router import (
    router as financial_analysis_router,
)
from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.router import (
    router as negotiation_strategy_router,
)
from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.router import (
    router as payer_intelligence_router,
)
from backend.app.modules.provider_preidr.agents.a15_idr_preparation.router import (
    router as idr_preparation_router,
)

app = FastAPI(
    title="Provider Pre-IDR Engine API",
    description="API layer for the Provider Pre-IDR Engine.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.include_router(provider_preidr_router)
app.include_router(a02_claim_analysis_router)
app.include_router(remittance_router)
app.include_router(auth_router)
app.include_router(a03_underpayment_router)
app.include_router(canonical_claim_router)
app.include_router(association_router)
app.include_router(
    document_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    document_intelligence_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    evidence_readiness_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    carc_rarc_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    federal_idr_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    deadline_intelligence_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    batching_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    workflow_router,
    prefix="/api/v1/provider-preidr",
)
app.include_router(
    contract_pricing_router,
    prefix="/api/v1/provider-preidr",
)

app.include_router(financial_analysis_router, prefix="/api/v1/provider-preidr")
app.include_router(negotiation_strategy_router, prefix="/api/v1/provider-preidr")
app.include_router(payer_intelligence_router, prefix="/api/v1/provider-preidr")
app.include_router(idr_preparation_router, prefix="/api/v1/provider-preidr")


@app.get("/health", tags=["System"], summary="Health check")
def health_check():
    return {"status": "healthy", "service": "provider-preidr-engine"}

