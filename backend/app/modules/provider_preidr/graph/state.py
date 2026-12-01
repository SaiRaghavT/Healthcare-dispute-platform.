"""State definition for the Provider Pre-IDR Agent Graph."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict
from uuid import UUID


class ProviderPreIdrState(TypedDict, total=False):
    """Shared typed state schema for the Provider Pre-IDR agent workflow."""

    # -------------------------------------------------------------------------
    # Tenancy & Claim Identification
    # -------------------------------------------------------------------------
    organization_id: UUID
    claim_id: Optional[UUID]
    dispute_id: Optional[UUID]
    claim_version: int
    raw_payload: Optional[Dict[str, Any]]
    db_session: Optional[Any]
    actor_user_id: Optional[UUID]
    preparation_request: Any
    preparation_result: dict[str, Any]
    
    # -------------------------------------------------------------------------
    # A01: Claim Intake & Validation
    # -------------------------------------------------------------------------
    is_claim_registered: bool
    canonical_claim: Optional[Dict[str, Any]]
    validation_findings: List[Dict[str, Any]]
    duplicate_or_revision: Optional[str]

    # -------------------------------------------------------------------------
    # Claim Classification & Routing Attributes (Extracted & Promoted by A01)
    # -------------------------------------------------------------------------
    place_of_service: Optional[str]
    provider_specialty: Optional[str]
    state_of_service: Optional[str]
    claim_type: Optional[str]
    coverage_type: Optional[str]
    network_status: Optional[str]
    facility_network_status: Optional[str]
    service_category: Optional[str]
    notice_and_consent_given: Optional[bool]
    remittance_date: Optional[str]
    verified_payment_receipt_date: Optional[str]
    payment_receipt_evidence_ref: Optional[str]
    verified_deadline_events: Dict[str, str]
    deadline_event_ids: Dict[str, str]
    deadline_reviewed_facts: Dict[str, Dict[str, Any]]
    deadline_prior_disputes: List[Dict[str, Any]]
    deadline_prior_dispute_incomplete: bool
    deadline_approved_relief: Optional[Dict[str, Any]]

    # -------------------------------------------------------------------------
    # A08: Document Intake
    # -------------------------------------------------------------------------
    input_files: List[Dict[str, Any]]
    ingested_documents: List[Dict[str, Any]]

    # -------------------------------------------------------------------------
    # A09: Document Intelligence
    # -------------------------------------------------------------------------
    extracted_entities: List[Dict[str, Any]]
    extracted_eob: Optional[Dict[str, Any]]
    extracted_chunks: List[Dict[str, Any]]

    # -------------------------------------------------------------------------
    # A10: Evidence Readiness
    # -------------------------------------------------------------------------
    evidence_stage: str
    readiness_status: Optional[str]
    readiness_findings: List[Dict[str, Any]]
    missing_requirements: List[str]
    a10_readiness: Optional[Dict[str, Any]]

    # -------------------------------------------------------------------------
    # Payer Remittance Linkage Gate
    # -------------------------------------------------------------------------
    has_active_remittance: bool
    remittance_record_id: Optional[UUID]
    remittance_data: Optional[Dict[str, Any]]

    # -------------------------------------------------------------------------
    # A02: Claim Financial Analysis
    # -------------------------------------------------------------------------
    analysis_id: Optional[UUID]
    analysis_version: Optional[int]
    snapshot_hash: Optional[str]
    financial_analysis: Optional[Dict[str, Any]]
    run_claim_analysis: bool

    # -------------------------------------------------------------------------
    # A03: Underpayment Detection
    # -------------------------------------------------------------------------
    contractual_benchmark: Optional[Dict[str, Any]]
    underpayment_status: Optional[str]
    underpayment_assessment_id: Optional[UUID]
    underpayment_assessment_version: Optional[int]
    potential_underpayment_amount: Optional[str]
    underpayment_findings: List[Dict[str, Any]]
    run_underpayment_detection: bool

    # -------------------------------------------------------------------------
    # A04: CARC/RARC Intelligence & Clinical Rebuttal
    # -------------------------------------------------------------------------
    carc_codes: List[str]
    rarc_codes: List[str]
    carc_rarc_analysis: Optional[Dict[str, Any]]
    is_downcoded: Optional[bool]
    denial_category: Optional[str]
    clinical_rebuttal: Optional[str]
    recommended_dispute_arguments: List[str]

    # -------------------------------------------------------------------------
    # A05: Federal IDR Eligibility Engine (45 CFR § 149)
    # -------------------------------------------------------------------------
    is_idr_eligible: Optional[bool]
    idr_statutory_regime: Optional[str]
    idr_service_type: Optional[str]
    idr_coverage_type: Optional[str]
    idr_federal_admin_fee: Optional[str]
    idr_eligibility_analysis: Optional[Dict[str, Any]]

    # -------------------------------------------------------------------------
    # A06: Deadline Intelligence Engine (45 CFR § 149.510)
    # -------------------------------------------------------------------------
    next_deadline_name: Optional[str]
    next_deadline_date: Optional[str]
    business_days_to_next_deadline: Optional[int]
    overall_deadline_urgency: Optional[str]
    is_deadline_expired: Optional[bool]
    deadline_milestones: List[Dict[str, Any]]
    deadline_procedural_narrative: Optional[str]
    deadline_recommended_actions: List[str]
    deadline_analysis: Optional[Dict[str, Any]]
    run_deadline_intelligence: bool

    # -------------------------------------------------------------------------
    # A07: Batching Intelligence (45 CFR § 149.510(c)(3))
    # -------------------------------------------------------------------------
    batching_assessment_id: Optional[str]
    batching_status: Optional[str]
    proposed_batches_count: Optional[int]
    batched_groups: List[Dict[str, Any]]
    incompatible_batch_claims: List[Dict[str, Any]]
    unresolved_batch_claims: List[Dict[str, Any]]
    batching_llm_metadata: Optional[Dict[str, Any]]
    run_batching_intelligence: bool
    batching_claim_ids: list[UUID]
    use_ollama_batching: Optional[bool]

    # -------------------------------------------------------------------------
    # Execution Metadata & Control
    # -------------------------------------------------------------------------
    current_step: str
    errors: List[str]
    halt_reason: Optional[str]
