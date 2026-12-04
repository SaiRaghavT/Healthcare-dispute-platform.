"""Typed, versioned Pre-IDR -> CRM handoff and negotiation workspace schemas."""

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


HANDOFF_SCHEMA_VERSION = "1.0.0"

ALL_PLANNED_PY_AGENTS: tuple[tuple[str, str], ...] = (
    ("PY-01", "Dispute Intake"),
    ("PY-02", "Document Intelligence"),
    ("PY-03", "Claim Reconciliation"),
    ("PY-04", "Data Validation"),
    ("PY-05", "QPA Validation"),
    ("PY-06", "Payment Validation"),
    ("PY-07", "Eligibility & Pathway"),
    ("PY-08", "Deadlines & Compliance"),
    ("PY-09", "Evidence Readiness"),
    ("PY-10", "Communication Quality"),
    ("PY-11", "Batching Intelligence"),
    ("PY-12", "Financial Exposure"),
    ("PY-13", "Dispute Prioritization"),
    ("PY-14", "Similar Dispute Patterns"),
    ("PY-15", "Negotiation Strategy"),
    ("PY-16", "IDR Readiness"),
)


class StrictCrmModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentCatalogEntry(StrictCrmModel):
    agent_id: str
    name: str
    implemented: bool
    execution_status: str
    available: bool


class HandoffProvenance(StrictCrmModel):
    source_module: Literal["payer_preidr"] = "payer_preidr"
    source_event: str
    registered_agent_ids: list[str]
    unimplemented_agent_ids: list[str]
    trace_id: str | None = None
    actor_subject: str | None = None


class HandoffAgentOutputs(StrictCrmModel):
    py01_dispute: dict[str, Any]
    duplicate_check_status: str | None = None
    duplicate_check_review_required: bool | None = None
    py02_document: dict[str, Any] | None = None
    py02_documents: list[dict[str, Any]] | None = None
    py03_reconciliation: dict[str, Any] | None = None
    py04_validation: dict[str, Any] | None = None
    py05_qpa_validation: dict[str, Any] | None = None
    py06_payment_validation: dict[str, Any] | None = None
    py07_eligibility_pathway: dict[str, Any] | None = None
    py08_deadline_compliance: dict[str, Any] | None = None
    py09_evidence_readiness: dict[str, Any] | None = None
    py10_communication_quality: dict[str, Any] | None = None
    py11_batching: dict[str, Any] | None = None
    py12_financial_exposure: dict[str, Any] | None = None
    py13_dispute_triage: dict[str, Any] | None = None
    py14_similar_disputes: dict[str, Any] | None = None
    py15_negotiation_strategy: dict[str, Any] | None = None
    py16_idr_readiness: dict[str, Any] | None = None
    review_lifecycle: dict[str, Any] | None = None


class PreIdrCrmHandoff(StrictCrmModel):
    schema_version: Literal["1.0.0"] = HANDOFF_SCHEMA_VERSION
    handoff_id: str
    dispute_id: str
    workflow_execution_id: str | None = None
    claim_record_id: str | None = None
    claim_id: str | None = None
    provider: str | None = None
    payer: str
    organization_id: str
    workflow_status: str
    business_status: str | None = None
    current_stage: str
    dispute_status: str
    agent_status: dict[str, str] = Field(default_factory=dict)
    agent_catalog: list[AgentCatalogEntry] = Field(default_factory=list)
    outputs: HandoffAgentOutputs
    errors: list[dict[str, Any]] = Field(default_factory=list)
    provenance: HandoffProvenance
    created_at: str
    updated_at: str


class OpenNegotiationRequest(StrictCrmModel):
    reason: str = Field(min_length=3, max_length=2000)


class NegotiationOfferRequest(StrictCrmModel):
    action_type: Literal[
        "PAYER_OFFER",
        "PAYER_COUNTEROFFER",
        "PROVIDER_OFFER",
        "PROVIDER_COUNTEROFFER",
        "ACCEPT",
        "REJECT",
    ]
    amount: Decimal | None = Field(default=None, gt=0, le=Decimal("9999999999.99"))
    notes: str = Field(min_length=3, max_length=2000)


class NegotiationCommunicationRequest(StrictCrmModel):
    party: Literal["PAYER", "PROVIDER", "REVIEWER"]
    channel: Literal["PORTAL", "EMAIL", "PHONE", "LETTER", "INTERNAL_NOTE"] = "PORTAL"
    message: str = Field(min_length=3, max_length=4000)


class NegotiationFailRequest(StrictCrmModel):
    reason: str = Field(min_length=3, max_length=2000)


class SettlementRequest(StrictCrmModel):
    settlement_amount: Decimal = Field(gt=0, le=Decimal("9999999999.99"))
    settlement_terms: str = Field(min_length=3, max_length=4000)
    agreed_by_both_parties: bool
    notes: str | None = Field(default=None, max_length=2000)


class SettlementFulfillmentRequest(StrictCrmModel):
    fulfillment_reference: str = Field(min_length=2, max_length=256)
    notes: str | None = Field(default=None, max_length=2000)


class IdrAuthorizeRequest(StrictCrmModel):
    human_authorized: bool
    authorization_reason: str = Field(min_length=3, max_length=2000)


class IdrSubmitRequest(StrictCrmModel):
    confirm_human_submission: bool
    idr_reference: str = Field(min_length=3, max_length=128)
    submission_notes: str = Field(min_length=3, max_length=2000)


class IdrOutcomeRequest(StrictCrmModel):
    outcome: Literal[
        "PAYER_PREVAILED",
        "PROVIDER_PREVAILED",
        "SPLIT",
        "DISMISSED",
        "SETTLED_IN_IDR",
    ]
    determination_amount: Decimal = Field(ge=0, le=Decimal("9999999999.99"))
    determination_notes: str = Field(min_length=3, max_length=4000)


class CloseCaseRequest(StrictCrmModel):
    closure_notes: str = Field(min_length=3, max_length=2000)
