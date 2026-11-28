"""Pydantic schemas for Agent A04: CARC/RARC Intelligence."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class DenialCategory(str, Enum):
    """Authoritative categorization of claim adjustment and denial causes."""
    CONTRACTUAL_DISALLOWANCE = "CONTRACTUAL_DISALLOWANCE"
    IMPROPER_DOWNCODING = "IMPROPER_DOWNCODING"
    BILLING_DISCREPANCY = "BILLING_DISCREPANCY"
    MEDICAL_NECESSITY = "MEDICAL_NECESSITY"
    UNBUNDLING = "UNBUNDLING"
    MISSING_DOCUMENTATION = "MISSING_DOCUMENTATION"
    PRIOR_AUTH_MISSING = "PRIOR_AUTH_MISSING"
    TIMELY_FILING = "TIMELY_FILING"
    BENEFIT_EXHAUSTED = "BENEFIT_EXHAUSTED"
    NSA_VIOLATION = "NSA_VIOLATION"
    ADMINISTRATIVE = "ADMINISTRATIVE"
    OTHER = "OTHER"


class CodeType(str, Enum):
    CARC = "CARC"
    RARC = "RARC"


class A04CodeInterpretation(BaseModel):
    """Structured interpretation for an individual CARC or RARC code."""
    code: str = Field(..., description="The CARC or RARC code identifier (e.g., '45', 'N56')")
    code_type: Literal["CARC", "RARC"] = Field(..., description="Type of code: CARC or RARC")
    official_description: str = Field(..., description="Official ASC X12 / CMS standard definition")
    plain_language_meaning: str = Field(..., description="Plain-language explanation of what this means for the claim")
    denial_category: str = Field(..., description="Denial category classification")
    actionable_next_step: str = Field(..., description="Recommended procedural or legal remediation step")
    confidence: Decimal = Field(default=Decimal("1.00"), description="Confidence score of interpretation")
    is_downcoding: bool = Field(default=False, description="Whether this code specifically indicates downcoding")


class CarcRarcInterpretationRequest(BaseModel):
    """Input payload to interpret CARC/RARC codes with claim and clinical context."""
    claim_id: UUID = Field(..., description="Canonical claim UUID")
    organization_id: Optional[UUID] = Field(default=None, description="Provider Organization UUID")
    carc_codes: List[str] = Field(default_factory=list, description="List of CARC codes (e.g. ['CO-45', '16'])")
    rarc_codes: List[str] = Field(default_factory=list, description="List of RARC codes (e.g. ['N56', 'M127'])")
    billed_amount: Optional[Decimal] = Field(default=None, description="Total billed amount")
    paid_amount: Optional[Decimal] = Field(default=None, description="Total paid amount")
    allowed_amount: Optional[Decimal] = Field(default=None, description="Total allowed amount")
    procedure_code: Optional[str] = Field(default=None, description="Primary CPT/HCPCS procedure code")
    clinical_summary: Optional[str] = Field(default=None, description="Clinical/operative summary text from A09")
    line_items: Optional[List[Dict[str, Any]]] = Field(default=None, description="Optional line-level details with codes")


class A04Output(BaseModel):
    """Standardized output of Agent A04 (CARC/RARC Intelligence)."""
    assessment_id: UUID = Field(default_factory=uuid4, description="Unique assessment record UUID")
    claim_id: UUID = Field(..., description="Canonical claim UUID")
    provider_organization_id: Optional[UUID] = Field(default=None, description="Provider Organization UUID")
    claim_version: int = Field(default=1, description="Claim version number")
    agent_id: str = Field(default="A04_CARC_RARC_INTELLIGENCE", description="Agent identifier")
    run_id: UUID = Field(default_factory=uuid4, description="Unique execution run ID")
    source_artifacts: Dict[str, str] = Field(default_factory=dict, description="Artifact references and hashes")
    rule_or_model_version: str = Field(default="X12_835_CMS_2026_V1", description="Catalog or model version")
    executed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), description="Timestamp of execution")
    execution_status: Literal["COMPLETED", "FAILED", "BLOCKED", "INSUFFICIENT_EVIDENCE", "NEEDS_REVIEW", "STALE"] = Field(default="COMPLETED")
    assessment_status: Literal["EVIDENCE_GROUNDED", "LIMITED_INTERPRETATION", "INSUFFICIENT_EVIDENCE", "NEEDS_REVIEW", "STALE_UNSUPPORTED"] = Field(default="EVIDENCE_GROUNDED")
    evidence_references: List[Dict[str, Any]] = Field(default_factory=list, description="Claim-scoped evidence sources cited")
    available_evidence: List[str] = Field(default_factory=list, description="Evidence attributes available for assessment")
    missing_evidence: List[str] = Field(default_factory=list, description="Evidence attributes missing for assessment")
    limitations: List[str] = Field(default_factory=list, description="Explicit evidence limitations or conflicts")

    claim_level_codes: List[A04CodeInterpretation] = Field(default_factory=list, description="Interpreted claim-level codes")
    line_level_codes: Dict[str, List[A04CodeInterpretation]] = Field(default_factory=dict, description="Interpreted line-level codes")
    primary_disallowance_reason: str = Field(..., description="Primary reason for disallowance or reduction")
    overall_denial_category: str = Field(..., description="Overall categorization of payer action")
    is_downcoded: bool = Field(default=False, description="Flag indicating whether unilateral downcoding was detected")
    clinical_rebuttal: str = Field(..., description="Audit-ready clinical and statutory rebuttal for IDR/dispute brief")
    recommended_dispute_arguments: List[str] = Field(default_factory=list, description="Key arguments for open negotiation")
    confidence: Decimal = Field(default=Decimal("0.95"), description="Overall agent confidence score")
    llm_enhanced: bool = Field(default=False, description="Whether LLM was utilized to synthesize clinical rebuttal")


class SavedCarcRarcAssessment(BaseModel):
    """Persisted snapshot record for CARC/RARC assessment."""
    assessment_id: UUID = Field(..., description="Assessment record UUID")
    claim_id: UUID = Field(..., description="Canonical claim UUID")
    provider_organization_id: UUID = Field(..., description="Provider organization UUID")
    input_hash: str = Field(..., description="Deterministic SHA256 input hash")
    claim_version: int = Field(default=1, description="Claim version")
    created_at: datetime = Field(..., description="Creation timestamp")
    result: A04Output = Field(..., description="Full evaluation outcome")
