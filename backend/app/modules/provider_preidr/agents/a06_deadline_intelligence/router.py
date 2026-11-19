"""FastAPI router for Agent A06: Deadline Intelligence."""

from __future__ import annotations

from datetime import date
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.agent import (
    DeadlineIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineOutput,
    A06DeadlineRequest,
    DisputeType,
    PriorDisputeReference,
    RegulatoryRuleVersion,
)

router = APIRouter(
    prefix="/deadline-intelligence",
    tags=["A06 - Deadline Intelligence"],
)


@router.post(
    "/evaluate",
    response_model=A06DeadlineOutput,
    status_code=status.HTTP_200_OK,
    summary="Evaluate statutory dispute deadlines for a claim",
)
def evaluate_deadlines(request: A06DeadlineRequest) -> A06DeadlineOutput:
    """
    Agent A06: Deadline Intelligence Evaluation Endpoint.

    Calculates deterministic statutory dispute deadlines under 45 CFR § 149
    (Open Negotiation 30 business days, IDR Initiation 4 business days, Entity Selection
    3 business days, Final Offer 10 business days, Cooling-Off 90 calendar days)
    with local Ollama procedural narrative generation.
    """
    try:
        agent = DeadlineIntelligenceAgent()
        return agent.evaluate(request)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Deadline Intelligence evaluation failed: {exc}",
        )


@router.get(
    "/claims/{claim_id}",
    response_model=A06DeadlineOutput,
    status_code=status.HTTP_200_OK,
    summary="Retrieve statutory deadlines for a claim by remittance date",
)
def get_claim_deadlines(
    claim_id: UUID,
    organization_id: UUID = Query(..., description="Provider Organization ID"),
    remittance_date: Optional[date] = Query(None, description="Payer initial payment or denial notice date (defaults to today if omitted)"),
    dispute_type: DisputeType = Query(DisputeType.SINGLE, description="SINGLE or BATCHED"),
    regulatory_rule_version: RegulatoryRuleVersion = Query(RegulatoryRuleVersion.NSA_2026_OPERATIONS, description="Applicable statutory rule version"),
    statutory_regime: str = Query("FEDERAL_NSA", description="FEDERAL_NSA or SPECIFIED_STATE_LAW"),
    state_of_service: Optional[str] = Query(None, description="Two-letter state code"),
    prior_determination_date: Optional[date] = Query(None, description="Prior IDR determination date for cooling-off assessment"),
) -> A06DeadlineOutput:
    """Evaluate dispute deadlines for a specific claim."""
    trigger = remittance_date or date.today()
    prior_ref = None
    if prior_determination_date:
        prior_ref = PriorDisputeReference(
            prior_determination_date=prior_determination_date,
            prior_dispute_type=dispute_type,
            same_payer_party=True,
            overlapping_service_code=True,
        )

    req = A06DeadlineRequest(
        claim_id=claim_id,
        organization_id=organization_id,
        remittance_date=trigger,
        dispute_type=dispute_type,
        regulatory_rule_version=regulatory_rule_version,
        statutory_regime=statutory_regime,
        state_of_service=state_of_service,
        prior_dispute=prior_ref,
    )
    agent = DeadlineIntelligenceAgent()
    return agent.evaluate(req)


@router.get(
    "/health",
    status_code=status.HTTP_200_OK,
    summary="Health check for Agent A06 Deadline Intelligence",
)
def deadline_intelligence_health() -> dict:
    """Check health and local Ollama / statutory calendar status."""
    agent = DeadlineIntelligenceAgent()
    ollama_online = agent.llm_advisor._check_ollama()
    return {
        "agent": "A06 Deadline Intelligence",
        "status": "healthy",
        "statutory_rules": "45_CFR_149_510",
        "ollama_local_online": ollama_online,
        "ollama_model": agent.llm_advisor.ollama_model,
        "llm_available": agent.llm_advisor.is_available(),
    }
