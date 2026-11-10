from fastapi import FastAPI

from backend.app.modules.provider_preidr.agents.document_intake.router import (
    router as document_router,
)

app = FastAPI(
    title="Provider Pre-IDR Engine",
    version="1.0.0",
    description="AI-powered provider dispute intelligence platform",
)

app.include_router(
    document_router,
    prefix="/api/v1/provider-preidr",
)


@app.get("/health")
def health_check():
    return {"status": "healthy"}