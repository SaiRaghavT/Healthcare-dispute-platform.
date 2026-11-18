"""Shared engine application; both supported ASGI entry points expose one API."""
from backend.app.modules.provider_preidr.api import app, health_check

__all__ = ["app", "health_check"]
from fastapi import FastAPI

from backend.app.api.provider_preidr import (
    router as provider_preidr_router,
)
from backend.app.modules.provider_preidr.agents.document_intake.router import (
    router as document_router,
)
from backend.app.modules.provider_preidr.agents.document_intelligence.router import (
    router as document_intelligence_router,
)
from backend.app.modules.provider_preidr.agents.evidence_readiness.router import (
    router as evidence_readiness_router,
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


@app.get("/health", tags=["System"], summary="Health check")
def health_check():
    return {
        "status": "healthy",
        "service": "provider-preidr-engine",
    }
