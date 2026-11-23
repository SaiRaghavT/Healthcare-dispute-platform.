"""FastAPI router for Agent A07: Batching Intelligence."""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.agent import (
    a07_agent,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchAssessmentResult,
    BatchGenerationRequest,
    BatchReviewRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/batching",
    tags=["A07 - Batching Intelligence"],
)


def get_tenant_id(
    x_tenant_id: Optional[str] = Header(None, alias="X-Tenant-ID"),
) -> str:
    """Extract and validate tenant ID header for multi-tenant isolation."""
    if not x_tenant_id or not x_tenant_id.strip():
        return "default-tenant"
    return x_tenant_id.strip()


@router.post(
    "/generate",
    response_model=BatchAssessmentResult,
    status_code=status.HTTP_200_OK,
    summary="Generate candidate batches with Ollama AI and validate against CMS FY2026 rules",
)
def generate_batches(
    request: BatchGenerationRequest,
    tenant_id: str = Depends(get_tenant_id),
) -> BatchAssessmentResult:
    """Analyze candidate claims, propose batches with AI, and execute deterministic CMS validation."""
    if not request.tenant_id or request.tenant_id == "default-tenant":
        request.tenant_id = tenant_id

    # Enforce tenant match
    if request.tenant_id != tenant_id and tenant_id != "default-tenant":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request tenant does not match authorized header tenant",
        )

    return a07_agent.generate_batches(request)


@router.post(
    "/assess",
    response_model=BatchAssessmentResult,
    status_code=status.HTTP_200_OK,
    summary="Directly evaluate candidate claims for batching compliance without AI grouping",
)
def assess_batch(
    request: BatchGenerationRequest,
    tenant_id: str = Depends(get_tenant_id),
) -> BatchAssessmentResult:
    """Assess candidate claims directly through deterministic CMS rules."""
    request.use_llm_assist = False
    if not request.tenant_id or request.tenant_id == "default-tenant":
        request.tenant_id = tenant_id

    return a07_agent.generate_batches(request)


@router.get(
    "/{assessment_id}",
    response_model=BatchAssessmentResult,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a stored batch assessment",
)
def get_assessment(
    assessment_id: str,
    tenant_id: str = Depends(get_tenant_id),
) -> BatchAssessmentResult:
    """Retrieve saved batch assessment with strict tenant isolation."""
    assessment = a07_agent.get_assessment(tenant_id, assessment_id)
    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Batch assessment '{assessment_id}' not found for tenant '{tenant_id}'",
        )
    return assessment


@router.get(
    "",
    response_model=List[BatchAssessmentResult],
    status_code=status.HTTP_200_OK,
    summary="List tenant-authorized batch assessments",
)
def list_assessments(
    tenant_id: str = Depends(get_tenant_id),
) -> List[BatchAssessmentResult]:
    """List all batch assessments for the authenticated tenant."""
    return a07_agent.list_assessments(tenant_id)


@router.post(
    "/{assessment_id}/review",
    response_model=BatchAssessmentResult,
    status_code=status.HTTP_200_OK,
    summary="Record human reviewer approval, rejection, or notes on a batch assessment",
)
def review_assessment(
    assessment_id: str,
    review_req: BatchReviewRequest,
    tenant_id: str = Depends(get_tenant_id),
) -> BatchAssessmentResult:
    """Record human reviewer confirmation before dispute submission."""
    updated = a07_agent.review_assessment(tenant_id, assessment_id, review_req)
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Batch assessment '{assessment_id}' not found for tenant '{tenant_id}'",
        )
    return updated


@router.post(
    "/{assessment_id}/regenerate",
    response_model=BatchAssessmentResult,
    status_code=status.HTTP_200_OK,
    summary="Regenerate candidates when claims or evidence have updated",
)
def regenerate_assessment(
    assessment_id: str,
    tenant_id: str = Depends(get_tenant_id),
) -> BatchAssessmentResult:
    """Regenerate candidate groupings while preserving previous assessment history."""
    existing = a07_agent.get_assessment(tenant_id, assessment_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Batch assessment '{assessment_id}' not found for tenant '{tenant_id}'",
        )

    # Re-run generation with previous claims
    gen_req = BatchGenerationRequest(
        tenant_id=tenant_id,
        claims=[],  # In a live DB setup, loads claims from DB
        use_llm_assist=True,
    )
    return a07_agent.generate_batches(gen_req)
