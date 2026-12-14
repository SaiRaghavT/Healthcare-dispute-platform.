"""FastAPI router for Agent A06: Deadline Intelligence."""

from __future__ import annotations

from datetime import date
from typing import Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.models.deadline_assessment import DeadlineAssessment, DeadlineEvent

from .assessment_repository import EVENT_INPUT_FIELDS, resolve_workflow_events, save_assessment
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context, require_active_dispute_party
from backend.app.modules.provider_preidr.services.A08_document_processing.repository import DocumentRepository

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.agent import (
    DeadlineIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineOutput,
    A06DeadlineRequest,
    DisputeType,
    DeadlineEvidenceEvent,
    PriorDisputeReference,
    RegulatoryRuleVersion,
    SavedDeadlineAssessment,
    ReviewedDeadlineFact,
    ApprovedDeadlineOverride,
)

router = APIRouter(
    prefix="/deadline-intelligence",
    tags=["A06 - Deadline Intelligence"],
)


def _require_owned_claim(claim_id: UUID, organization_id: UUID, provider: ProviderContext, db: Session) -> None:
    if organization_id != provider.organization_id:
        raise HTTPException(status_code=403, detail="Provider organization does not match the request.")
    owned_claim = db.scalar(select(CanonicalClaim.canonical_claim_id).where(
        CanonicalClaim.canonical_claim_id == claim_id,
        CanonicalClaim.provider_organization_id == provider.organization_id,
    ))
    if owned_claim is None:
        raise HTTPException(status_code=404, detail="Registered claim not found for this provider organization.")


def _reviewed_context(db: Session, claim_id: UUID, dispute_id: UUID | None, provider: ProviderContext) -> dict:
    if dispute_id:
        require_active_dispute_party(dispute_id=dispute_id, organization_id=provider.organization_id)
    return resolve_workflow_events(db, claim_id, dispute_id)


def _evaluate_with_evidence(
    request: A06DeadlineRequest, provider: ProviderContext, db: Session, require_reviewed_receipt: bool = False,
):
    approved_relief = None
    prior_missing = bool(request.prior_dispute or request.additional_prior_disputes)
    resolved = _reviewed_context(db, request.claim_id, request.dispute_id, provider)
    reviewed_receipt = resolved.get("payment_receipt_evidence_ref")
    if require_reviewed_receipt and (not reviewed_receipt or str(reviewed_receipt) != request.receipt_evidence_ref):
        raise HTTPException(status_code=422, detail="Reload supporting evidence and select a reviewed receipt.")
    facts = {
        field: ReviewedDeadlineFact.model_validate(fact)
        for field, fact in resolved.get("deadline_reviewed_facts", {}).items()
    }
    if facts and facts["remittance_date"].event_date != request.remittance_date:
        raise HTTPException(status_code=422, detail="Receipt date conflicts with reviewed evidence.")
    updates = {}
    priors = resolved.get("deadline_prior_disputes", [])
    if priors:
        updates["prior_dispute"] = None
        updates["additional_prior_disputes"] = [PriorDisputeReference.model_validate(prior) for prior in priors]
        prior_missing = False
    if resolved.get("deadline_prior_dispute_incomplete"):
        prior_missing = True
    for field, fact in facts.items():
        if field.startswith("prior_") or field == "official_relief":
            continue
        entered = getattr(request, field)
        if entered is not None and entered != fact.event_date:
            raise HTTPException(status_code=422, detail=f"{field} conflicts with reviewed evidence.")
        updates[field] = fact.event_date
    if facts:
        updates["receipt_evidence_ref"] = str(facts["remittance_date"].event_id)
    if resolved.get("deadline_approved_relief"):
        approved_relief = ApprovedDeadlineOverride.model_validate(resolved["deadline_approved_relief"])
    request = request.model_copy(update=updates)
    if request.approved_deadline_override and request.approved_deadline_override != approved_relief:
        raise HTTPException(status_code=422, detail="The deadline override must match reviewed relief evidence.")
    request = request.model_copy(update={"approved_deadline_override": approved_relief})
    return request, DeadlineIntelligenceAgent().evaluate(request, evidence=facts, unresolved_prior_evidence=prior_missing)


@router.post(
    "/evaluate",
    response_model=A06DeadlineOutput,
    status_code=status.HTTP_200_OK,
    summary="Evaluate statutory dispute deadlines for a claim",
)
def evaluate_deadlines(
    request: A06DeadlineRequest,
    require_reviewed_receipt: bool = Query(False),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> A06DeadlineOutput:
    """
    Agent A06: Deadline Intelligence Evaluation Endpoint.

    Calculates deterministic statutory dispute deadlines under 45 CFR § 149
    (Open Negotiation 30 business days, IDR Initiation 4 business days, Entity Selection
    3 business days, Final Offer 10 business days, Cooling-Off 90 calendar days)
    with local Ollama procedural narrative generation.
    """
    _require_owned_claim(request.claim_id, request.organization_id, provider, db)
    return _evaluate_with_evidence(request, provider, db, require_reviewed_receipt)[1]


@router.get(
    "/claims/{claim_id}",
    response_model=A06DeadlineOutput,
    status_code=status.HTTP_200_OK,
    summary="Retrieve statutory deadlines for a claim by remittance date",
)
def get_claim_deadlines(
    claim_id: UUID,
    organization_id: UUID = Query(..., description="Provider Organization ID"),
    remittance_date: date = Query(..., description="Date initial payment or denial notice was received"),
    dispute_type: DisputeType = Query(DisputeType.SINGLE, description="SINGLE or BATCHED"),
    regulatory_rule_version: RegulatoryRuleVersion = Query(RegulatoryRuleVersion.NSA_2026_OPERATIONS, description="Applicable statutory rule version"),
    statutory_regime: str = Query("FEDERAL_NSA", description="FEDERAL_NSA or SPECIFIED_STATE_LAW"),
    state_of_service: Optional[str] = Query(None, description="Two-letter state code"),
    prior_determination_date: Optional[date] = Query(None, description="Prior IDR determination date for cooling-off assessment"),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> A06DeadlineOutput:
    """Evaluate dispute deadlines for a specific claim."""
    _require_owned_claim(claim_id, organization_id, provider, db)
    prior_ref = None
    if prior_determination_date:
        prior_ref = PriorDisputeReference(
            prior_determination_date=prior_determination_date,
        )

    req = A06DeadlineRequest(
        claim_id=claim_id,
        organization_id=organization_id,
        remittance_date=remittance_date,
        dispute_type=dispute_type,
        regulatory_rule_version=regulatory_rule_version,
        statutory_regime=statutory_regime,
        state_of_service=state_of_service,
        prior_dispute=prior_ref,
    )
    agent = DeadlineIntelligenceAgent()
    return agent.evaluate(req)


@router.post("/assessments", response_model=SavedDeadlineAssessment)
def record_assessment(
    request: A06DeadlineRequest,
    require_reviewed_receipt: bool = Query(False),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> SavedDeadlineAssessment:
    """Record an assessment based on reviewer-supplied evidence references."""
    _require_owned_claim(request.claim_id, request.organization_id, provider, db)
    if not request.receipt_evidence_ref or not request.receipt_evidence_ref.strip():
        raise HTTPException(status_code=422, detail="A receipt evidence reference is required.")
    request = request.model_copy(update={"include_llm_narrative": False})
    request, result = _evaluate_with_evidence(request, provider, db, require_reviewed_receipt)
    return save_assessment(db, request, result, provider.user_id)


@router.get("/claims/{claim_id}/assessments", response_model=list[SavedDeadlineAssessment])
def list_assessments(
    claim_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> list[SavedDeadlineAssessment]:
    _require_owned_claim(claim_id, provider.organization_id, provider, db)
    rows = db.execute(select(
        DeadlineAssessment.assessment_id, DeadlineAssessment.created_at, DeadlineAssessment.result,
    ).where(
        DeadlineAssessment.canonical_claim_id == claim_id,
    ).order_by(
        DeadlineAssessment.created_at.desc(), DeadlineAssessment.assessment_id.desc(),
    ).limit(limit))
    return [SavedDeadlineAssessment.model_validate(row._mapping) for row in rows]


@router.get("/claims/{claim_id}/evidence")
def get_reviewed_evidence(
    claim_id: UUID,
    dispute_id: UUID | None = None,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
) -> dict:
    """Return reviewed facts from the ledger in the scope used for evaluation."""
    _require_owned_claim(claim_id, provider.organization_id, provider, db)
    context = _reviewed_context(db, claim_id, dispute_id, provider)
    return {
        "facts": context.get("deadline_reviewed_facts", {}),
        "prior_dispute_incomplete": context.get("deadline_prior_dispute_incomplete", False),
    }


@router.post("/claims/{claim_id}/events")
def record_evidence_event(
    claim_id: UUID,
    event: DeadlineEvidenceEvent,
    provider: ProviderContext = Depends(get_provider_context),
    principal: AuthPrincipal = Depends(require_permission("claim:import")),
    db: Session = Depends(get_db),
) -> dict[str, UUID]:
    _require_owned_claim(claim_id, provider.organization_id, provider, db)
    if event.event_type.startswith("PRIOR_") != (event.prior_dispute_facts is not None):
        raise HTTPException(status_code=422, detail="Prior dispute events require reviewed prior dispute and match facts.")
    if (event.event_type == "OFFICIAL_RELIEF_GRANTED") != (event.relief_facts is not None):
        raise HTTPException(status_code=422, detail="Official relief requires reviewed deadline override facts.")
    if event.relief_facts and (
        event.relief_facts.approval_date != event.event_date
        or event.relief_facts.due_date < event.event_date
        or event.relief_facts.evidence_ref != event.source_reference
    ):
        raise HTTPException(status_code=422, detail="Relief facts must match the approval evidence and event date.")
    if event.event_date > date.today():
        raise HTTPException(status_code=422, detail="An observed event cannot be in the future.")
    if (
        (event.event_type in EVENT_INPUT_FIELDS and event.event_type != "OPEN_NEGOTIATION_NOTICE_SENT")
        or event.event_type.startswith("PRIOR_")
        or event.relief_facts
    ) and event.dispute_id is None:
        raise HTTPException(status_code=422, detail="A dispute is required for procedural events.")
    if event.dispute_id:
        require_active_dispute_party(dispute_id=event.dispute_id, organization_id=provider.organization_id)
    document = DocumentRepository().find_evidence_version(
        event.document_id, provider.organization_id, event.document_version,
    )
    if (
        not document or str((document["metadata"] or {}).get("claim_id")) != str(claim_id)
        or document["dispute_id"] != event.dispute_id
        or document["content_sha256"] != event.document_sha256
    ):
        raise HTTPException(status_code=422, detail="Evidence version does not match the claim, dispute and hash.")

    event_id = db.scalar(insert(DeadlineEvent).values(
        event_id=uuid4(), canonical_claim_id=claim_id, scope_key=str(event.dispute_id or "claim"),
        event_type=event.event_type, event_date=event.event_date, document_id=event.document_id,
        document_version=event.document_version, document_sha256=event.document_sha256,
        source_reference=event.source_reference, recorded_by=principal.user_id,
        prior_dispute_facts=event.prior_dispute_facts.model_dump(mode="json") if event.prior_dispute_facts else None,
        prior_dispute_key=event.prior_dispute_facts.prior_dispute_id if event.prior_dispute_facts else "",
        relief_facts=event.relief_facts.model_dump(mode="json") if event.relief_facts else None,
    ).on_conflict_do_nothing(constraint="uq_a06_event_scope").returning(DeadlineEvent.event_id))
    if event_id is None:
        raise HTTPException(status_code=409, detail="An event of this type already exists in this scope.")
    db.commit()
    return {"event_id": event_id}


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
