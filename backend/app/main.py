from fastapi import FastAPI

from backend.app.api.provider_preidr import (
    router as provider_preidr_router,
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


@app.get("/health", tags=["System"], summary="Health check")
def health_check():
    return {
        "status": "healthy",
        "service": "provider-preidr-engine",
    }