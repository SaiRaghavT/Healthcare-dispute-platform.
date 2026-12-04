"""Pydantic schemas for Agent A05: Federal IDR Eligibility Engine."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.statutory_rules import (
    FEDERAL_ADMIN_FEE_AMOUNT,
    STATUTORY_RULE_VERSION,
    calculate_federal_admin_fee,
)


class StatutoryRegime(str, Enum):
    """Statutory dispute jurisdiction under federal and state surprise billing law."""
    FEDERAL_NSA = "FEDERAL_NSA"
    STATE_SPECIFIED_PROCESS = "STATE_SPECIFIED_PROCESS"
    INELIGIBLE_EXCLUDED = "INELIGIBLE_EXCLUDED"


class ServiceType(str, Enum):
    """Covered service categories under 45 CFR § 149."""
    EMERGENCY = "EMERGENCY"
    NON_EMERGENCY_IN_FACILITY = "NON_EMERGENCY_IN_FACILITY"
    AIR_AMBULANCE = "AIR_AMBULANCE"
    OTHER = "OTHER"


class CoverageType(str, Enum):
    """Insurance plan type classification."""
    COMMERCIAL_SELF_INSURED = "COMMERCIAL_SELF_INSURED"
    COMMERCIAL_FULLY_INSURED = "COMMERCIAL_FULLY_INSURED"
    FEDERAL_EMPLOYEE = "FEDERAL_EMPLOYEE"
    MEDICARE = "MEDICARE"
    MEDICAID = "MEDICAID"
    TRICARE_VA = "TRICARE_VA"
    WORKERS_COMP = "WORKERS_COMP"
    UNINSURED = "UNINSURED"
    OTHER = "OTHER"


class NetworkStatus(str, Enum):
    """Provider contractual status on date of service."""
    OUT_OF_NETWORK = "OUT_OF_NETWORK"
    IN_NETWORK = "IN_NETWORK"


class A05EligibilityRequest(BaseModel):
    """Input payload to evaluate statutory IDR eligibility under 45 CFR § 149."""
    claim_id: UUID = Field(..., description="Canonical claim UUID")
    organization_id: Optional[UUID] = Field(default=None, description="Provider organization UUID")
    coverage_type: CoverageType | str = Field(
        ...,
        description="Coverage classification (e.g., COMMERCIAL_SELF_INSURED, MEDICARE)",
    )
    network_status: NetworkStatus | str = Field(
        ...,
        description="Provider network status with payer (OUT_OF_NETWORK or IN_NETWORK)",
    )
    place_of_service: str = Field(
        ...,
        description="CMS Place of Service code (e.g. '23' for ED, '21' for Inpatient, '42' for Air Ambulance)",
    )
    dispute_filing_date: Optional[date] = Field(
        default=None,
        description="Date dispute was filed or initiated, used for statutory fee determination ($15 on/after June 11, 2026; $115 prior)",
    )
    service_category: Optional[ServiceType | str] = Field(
        default=None,
        description="Explicit service category if already classified",
    )
    facility_network_status: Optional[str] = Field(
        default="UNKNOWN",
        description="For non-emergency care: host hospital/ASC network status (IN_NETWORK or OUT_OF_NETWORK)",
    )
    provider_specialty: Optional[str] = Field(
        default=None,
        description="Provider clinical specialty (e.g. 'EMERGENCY_MEDICINE', 'ANESTHESIOLOGY', 'RADIOLOGY')",
    )
    state_of_service: Optional[str] = Field(
        default=None,
        description="Two-letter US state code where care was rendered (e.g. 'TX', 'NY', 'CA')",
    )
    notice_and_consent_given: bool = Field(
        default=False,
        description="Whether the patient signed an NSA Notice & Consent waiver",
    )
    procedure_codes: List[str] = Field(
        default_factory=list,
        description="List of primary CPT/HCPCS codes billed on the claim",
    )
    date_of_service: Optional[str] = Field(
        default=None,
        description="Date of service in YYYY-MM-DD format",
    )
    billed_amount: Optional[Decimal] = Field(
        default=None,
        description="Total billed charges from A02",
    )
    allowed_amount: Optional[Decimal] = Field(
        default=None,
        description="Total allowed amount or QPA from A02",
    )
    paid_amount: Optional[Decimal] = Field(
        default=None,
        description="Total paid amount from A02",
    )


class ReviewedA05EligibilityRequest(A05EligibilityRequest):
    """Preserve the source and reviewer for a workspace assessment."""

    reviewed_source_reference: str
    source_document_id: UUID | None = None
    source_document_sha256: str | None = None
    reviewer_id: UUID
    notice_and_consent_given: bool | None = None


class A05Output(BaseModel):
    """Standardized output of Agent A05: Federal IDR Eligibility Engine."""
    determination_id: UUID = Field(default_factory=uuid4, description="Unique determination record UUID")
    claim_id: UUID = Field(..., description="Canonical claim UUID")
    provider_organization_id: Optional[UUID] = Field(default=None, description="Provider Organization UUID")
    claim_version: int = Field(default=1, description="Claim version number")
    agent_id: str = Field(default="A05_FEDERAL_IDR_ELIGIBILITY", description="Agent identifier")
    run_id: UUID = Field(default_factory=uuid4, description="Unique execution run ID")
    is_eligible: bool = Field(..., description="Whether the claim qualifies for independent dispute resolution")
    status: str = Field(default="ELIGIBLE", description="Determination status (ELIGIBLE, INELIGIBLE, UNRESOLVED, INSUFFICIENT_DATA)")
    statutory_regime: StatutoryRegime = Field(..., description="Applicable dispute resolution regime")
    service_type: ServiceType = Field(..., description="Statutory service category classification")
    coverage_type: CoverageType = Field(..., description="Verified coverage classification")
    federal_admin_fee: Decimal = Field(
        default=FEDERAL_ADMIN_FEE_AMOUNT,
        description="Statutory federal administrative fee per party ($15.00 effective June 11, 2026)",
    )
    estimated_entity_fee_range: Dict[str, str] = Field(
        default_factory=dict,
        description="Estimated certified IDR entity arbitration fee range",
    )
    eligibility_rationale: List[str] = Field(
        default_factory=list,
        description="Statutory citations and rationale confirming eligibility",
    )
    exclusion_reasons: List[str] = Field(
        default_factory=list,
        description="Exclusion grounds if disqualified",
    )
    missing_evidence_required: List[str] = Field(
        default_factory=list,
        description="Missing evidentiary items required prior to initiating arbitration",
    )
    state_specified_process_name: Optional[str] = Field(
        default=None,
        description="Name of state specified dispute program if state law governs",
    )
    evaluated_facts: Dict[str, Any] = Field(
        default_factory=dict,
        description="Preserved facts evaluated by the engine",
    )
    unresolved_facts: List[str] = Field(
        default_factory=list,
        description="Preserved missing or unresolved facts",
    )
    confidence: Decimal = Field(
        default=Decimal("1.00"),
        description="Deterministic assessment confidence score",
    )
    rule_version: str = Field(
        default=STATUTORY_RULE_VERSION,
        description="Statutory rule engine version (45 CFR § 149)",
    )
    executed_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Timestamp of evaluation",
    )
    execution_status: Literal["COMPLETED", "FAILED", "BLOCKED"] = Field(
        default="COMPLETED",
        description="Execution status",
    )

    @property
    def eligibility_id(self) -> UUID:
        """Alias for determination_id per agent contract specification."""
        return self.determination_id


class SavedIdrEligibilityDetermination(BaseModel):
    """Persisted snapshot record for Federal IDR Eligibility Determination."""
    determination_id: UUID = Field(..., description="Determination record UUID")
    claim_id: UUID = Field(..., description="Canonical claim UUID")
    provider_organization_id: UUID = Field(..., description="Provider organization UUID")
    input_hash: str = Field(..., description="Deterministic SHA256 input hash")
    claim_version: int = Field(default=1, description="Claim version")
    created_at: datetime = Field(..., description="Creation timestamp")
    result: A05Output = Field(..., description="Full evaluation outcome")
