"""FastAPI routers for the Provider Pre-IDR Engine module."""

from fastapi import FastAPI

from backend.app.modules.provider_preidr.api.a01_claim_intake import (
    router as provider_preidr_router,
)
from backend.app.modules.provider_preidr.api.auth import router as auth_router
from backend.app.modules.provider_preidr.api.canonical_claims import router as canonical_claim_router

app = FastAPI(
    title="Provider Pre-IDR Engine API",
    description="API layer for the Provider Pre-IDR Engine.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.include_router(provider_preidr_router)
app.include_router(auth_router)
app.include_router(canonical_claim_router)

# Optional routers if present
try:
    from backend.app.modules.provider_preidr.api.a02_claim_analysis import router as a02_claim_analysis_router
    app.include_router(a02_claim_analysis_router)
except ImportError:
    pass

try:
    from backend.app.modules.provider_preidr.api.remittance import router as remittance_router
    app.include_router(remittance_router)
except ImportError:
    pass

try:
    from backend.app.modules.provider_preidr.api.a03_underpayment import router as a03_underpayment_router
    app.include_router(a03_underpayment_router)
except ImportError:
    pass


@app.get("/health", tags=["System"], summary="Health check")
def health_check():
    return {"status": "healthy", "service": "provider-preidr-engine"}
