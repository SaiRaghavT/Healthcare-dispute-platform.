from fastapi import FastAPI

from backend.app.api.document_intelligence import (
    router as document_intelligence_router,
)
from backend.app.api.claim_reconciliation import (
    router as claim_reconciliation_router,
)
from backend.app.api.data_validation import (
    router as data_validation_router,
)


app = FastAPI(
    title="Healthcare Dispute Platform",
    description="API services for the Payer Pre-IDR CRM platform.",
    version="1.0.0",
)


# Register PY-02 Document Intelligence API
app.include_router(document_intelligence_router)

# Register PY-03 Claim Reconciliation API
app.include_router(claim_reconciliation_router)

# Register PY-04 Data Validation API
app.include_router(data_validation_router)


@app.get("/", tags=["Health"])
async def root():
    return {
        "success": True,
        "message": "Healthcare Dispute Platform API is running.",
    }


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "application": "Healthcare Dispute Platform",
    }