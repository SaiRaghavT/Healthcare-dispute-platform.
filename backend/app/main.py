import logging
import os
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg2 import Error as PsycopgError

from backend.app.core.database import close_db_pool, get_db_connection
from backend.app.core.authorization import oidc_configuration_is_ready
from backend.app.core.upload_limits import UploadRequestLimitMiddleware

from backend.app.api.dispute_intake import (
    router as dispute_intake_router,
)

from backend.app.api.document_intelligence import (
    router as document_intelligence_router,
)
from backend.app.api.claim_reconciliation import (
    router as claim_reconciliation_router,
)
from backend.app.api.data_validation import (
    router as data_validation_router,
)
from backend.app.api.qpa_validation import (
    router as qpa_validation_router,
)
from backend.app.api.eligibility_pathway import (
    router as eligibility_pathway_router,
)
from backend.app.api.deadline_compliance import (
    router as deadline_compliance_router,
)
from backend.app.api.batching_intelligence import (
    router as batching_intelligence_router,
)
from backend.app.api.financial_exposure import (
    router as financial_exposure_router,
)
from backend.app.api.dispute_triage import (
    router as dispute_triage_router,
)
from backend.app.api.negotiation_strategy import (
    router as negotiation_strategy_router,
)
from backend.app.api.idr_readiness import (
    router as idr_readiness_router,
)
from backend.app.api.preidr_workflow import (
    router as preidr_workflow_router,
)
from backend.app.api.tenant_admin import router as tenant_admin_router
from backend.app.api.crm import router as payer_crm_router
from backend.app.api.claims import router as claim_lifecycle_router
from backend.app.api.auth_config import router as auth_config_router
from backend.app.api.rule_configurations import router as rule_configurations_router


is_production = os.getenv("APP_ENV", "").casefold() == "production"

_DEVELOPMENT_CORS_ORIGINS = [
    "http://127.0.0.1:5180",
    "http://localhost:5180",
    "http://127.0.0.1:5174",
    "http://localhost:5174",
    "http://127.0.0.1:5175",
    "http://localhost:5175",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
]


def _resolve_cors_origins(configured_origins: str, *, production: bool) -> list[str]:
    origins = [
        origin.strip()
        for origin in configured_origins.split(",")
        if origin.strip()
    ]
    if "*" in origins:
        raise RuntimeError("CORS_ALLOWED_ORIGINS must contain explicit origins, not '*'.")
    if not origins and not production:
        return list(_DEVELOPMENT_CORS_ORIGINS)
    return origins


@asynccontextmanager
async def lifespan(_app):
    try:
        yield
    finally:
        close_db_pool()


app = FastAPI(
    title="Healthcare Dispute Platform",
    description="API services for the Payer Pre-IDR CRM platform.",
    version="1.0.0",
    docs_url=None if is_production else "/docs",
    redoc_url=None if is_production else "/redoc",
    lifespan=lifespan,
)

allowed_origins = _resolve_cors_origins(
    os.getenv("CORS_ALLOWED_ORIGINS", ""),
    production=is_production,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=[
        "Accept",
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "X-Organization-ID",
        "X-Trace-ID",
    ],
)
app.add_middleware(UploadRequestLimitMiddleware)


@app.middleware("http")
async def add_trace_id(request: Request, call_next):
    supplied = request.headers.get("X-Trace-ID", "")
    try:
        trace_id = str(uuid4()) if not supplied else str(UUID(supplied))
    except (ValueError, AttributeError):
        trace_id = str(uuid4())
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Trace-ID"] = trace_id
    return response


# Register PY-01 Dispute Intake API
app.include_router(dispute_intake_router)

# Register PY-02 Document Intelligence API
app.include_router(document_intelligence_router)

# Register PY-03 Claim Reconciliation API
app.include_router(claim_reconciliation_router)

# Register PY-04 Data Validation API
app.include_router(data_validation_router)

# Register PY-05 QPA Validation API
app.include_router(qpa_validation_router)

# Register PY-07 Eligibility & Pathway API
app.include_router(eligibility_pathway_router)

# Register PY-08 Deadline & Compliance API
app.include_router(deadline_compliance_router)

# Register PY-11 Batching, PY-12 Exposure, PY-13 Triage, PY-15 Strategy, PY-16 Readiness APIs
app.include_router(batching_intelligence_router)
app.include_router(financial_exposure_router)
app.include_router(dispute_triage_router)
app.include_router(negotiation_strategy_router)
app.include_router(idr_readiness_router)

# Coordinated PY-01 to PY-04 workflow API
app.include_router(preidr_workflow_router)
app.include_router(tenant_admin_router)
app.include_router(payer_crm_router)
app.include_router(rule_configurations_router)
app.include_router(claim_lifecycle_router)
app.include_router(auth_config_router)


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


@app.get("/ready", tags=["Health"])
async def readiness_check():
    if not oidc_configuration_is_ready():
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": "authentication is not configured"},
        )
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    to_regclass('workflow_executions'),
                    to_regclass('workflow_execution_events'),
                    EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'workflow_executions'
                          AND column_name = 'trace_id'
                    ),
                    EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'workflow_execution_events'
                          AND column_name = 'duration_ms'
                    ),
                    to_regclass('organizations'),
                    to_regclass('organization_memberships'),
                    EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'workflow_executions'
                          AND column_name = 'organization_id'
                    ),
                    EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'disputes'
                          AND column_name = 'organization_id'
                    )
                """
            )
            (
                execution_table,
                events_table,
                has_trace,
                has_duration,
                organizations_table,
                memberships_table,
                execution_tenant,
                dispute_tenant,
            ) = cursor.fetchone()
        if not all(
            (
                execution_table,
                events_table,
                has_trace,
                has_duration,
                organizations_table,
                memberships_table,
                execution_tenant,
                dispute_tenant,
            )
        ):
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "reason": "required database migrations are missing"},
            )
        return {"status": "ready", "database": "available"}
    except (PsycopgError, RuntimeError):
        logging.getLogger(__name__).error("Readiness check failed: database unavailable.")
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": "database unavailable"},
        )
    finally:
        if connection is not None:
            connection.close()
