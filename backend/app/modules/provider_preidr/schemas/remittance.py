"""Immutable normalized evidence contracts for X12 835 V5010 remittances.

Contract version 1.0. This module defines data contracts only; it does not parse
EDI, persist evidence, or integrate with A01/A02.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
ConfidenceScore = Annotated[Decimal, Field(ge=Decimal("0"), le=Decimal("1"))]


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


class FrozenModel(BaseModel):
    """Base contract: reject unknown fields and prevent model mutation."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class ProtectedArtifactRef(FrozenModel):
    artifact_id: UUID
    storage_key: str
    content_sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    access_policy_id: str
    retention_policy_id: str
    encryption_key_reference: str | None = None


class SourceSegmentRef(FrozenModel):
    artifact_id: UUID
    interchange_control_number: str | None = None
    group_control_number: str | None = None
    transaction_control_number: str
    loop_id: str | None = None
    scope: Literal["TRANSACTION", "PARTY", "CLAIM", "SERVICE_LINE", "PROVIDER"]
    segment_id: str
    segment_ordinal: int = Field(ge=1)
    element_position: int | None = Field(default=None, ge=1)
    component_position: int | None = Field(default=None, ge=1)
    repetition_position: int | None = Field(default=None, ge=1)
    raw_value: str | None = None


class SourceProvenance(FrozenModel):
    source_format: Literal["X12_835_5010"]
    source_file_id: UUID
    artifact: ProtectedArtifactRef
    source_received_at: datetime
    ingested_at: datetime
    parser_name: str
    parser_version: str
    implementation_guide: str
    ruleset_name: str
    ruleset_version: str
    interchange_control_number: str | None = None
    group_control_number: str | None = None

    @field_validator("source_received_at", "ingested_at")
    @classmethod
    def timestamps_are_aware(cls, value: datetime) -> datetime:
        return _aware_utc(value)


class IdempotencyIdentity(FrozenModel):
    idempotency_key: str
    identity_algorithm: str
    source_file_hash: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    source_transaction_control_number: str | None = None


class IngestionOutcome(FrozenModel):
    disposition: Literal["ACCEPTED", "DUPLICATE", "REJECTED"]
    idempotency: IdempotencyIdentity
    recorded_at: datetime
    prior_batch_id: UUID | None = None

    @field_validator("recorded_at")
    @classmethod
    def recorded_at_is_aware(cls, value: datetime) -> datetime:
        return _aware_utc(value)

    @model_validator(mode="after")
    def duplicate_requires_prior_batch(self) -> IngestionOutcome:
        if self.disposition == "DUPLICATE" and self.prior_batch_id is None:
            raise ValueError("DUPLICATE requires prior_batch_id")
        if self.disposition != "DUPLICATE" and self.prior_batch_id is not None:
            raise ValueError("prior_batch_id is only valid for DUPLICATE")
        return self


class ValidationIssue(FrozenModel):
    code: str
    severity: Literal["ERROR", "WARNING", "INFO"]
    message: str
    source_ref: SourceSegmentRef | None = None
    normalized_field: str | None = None
    raw_value: str | None = None


class ValidationResult(FrozenModel):
    status: Literal["VALID", "VALID_WITH_WARNINGS", "INVALID", "PARTIAL"]
    ruleset_name: str
    ruleset_version: str
    issues: tuple[ValidationIssue, ...] = ()


class RemittanceBatchReview(FrozenModel):
    decision: Literal["APPROVE", "REJECT"]
    validation_fingerprint: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    reason: str = Field(min_length=1, max_length=2000)


class CurrencyEvidence(FrozenModel):
    currency: CurrencyCode
    basis: Literal["EXPLICIT_SOURCE", "VALIDATED_TRANSACTION_CONTEXT"]
    source_refs: tuple[SourceSegmentRef, ...]
    ruleset_name: str
    ruleset_version: str


class MoneyEvidence(FrozenModel):
    amount: Decimal
    currency: CurrencyCode
    currency_evidence: CurrencyEvidence
    basis: Literal["REPORTED", "DERIVED"]
    source_ref: SourceSegmentRef
    raw_value: str
    formula: str | None = None
    input_evidence_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_financial_provenance(self) -> MoneyEvidence:
        if self.currency != self.currency_evidence.currency:
            raise ValueError("Money currency must match currency evidence")
        if self.basis == "DERIVED":
            if not self.formula or not self.input_evidence_ids:
                raise ValueError("DERIVED money requires formula and input_evidence_ids")
        elif self.formula is not None or self.input_evidence_ids:
            raise ValueError("REPORTED money cannot carry derivation metadata")
        return self


class QualifiedCode(FrozenModel):
    qualifier: str | None
    code: str
    scope: Literal["CLAIM", "SERVICE_LINE", "PROVIDER"]
    raw_value: str
    source_ref: SourceSegmentRef


class QualifiedDate(FrozenModel):
    qualifier: str
    value: date | None
    raw_value: str
    source_ref: SourceSegmentRef


class QualifiedReference(FrozenModel):
    qualifier: str
    value: str
    scope: Literal["TRANSACTION", "PARTY", "CLAIM", "SERVICE_LINE", "PROVIDER"]
    raw_value: str
    source_ref: SourceSegmentRef


class PaymentTrace(FrozenModel):
    qualifier: str
    trace_number: str
    originating_company_identifier: str | None
    raw_value: str
    source_ref: SourceSegmentRef


class RemittanceParty(FrozenModel):
    entity_type_qualifier: str | None = None
    identifier_qualifier: str | None = None
    identifier: str | None = None
    name: str | None = None
    source_ref: SourceSegmentRef
    resolved_organization_id: UUID | None = None


class AdjustmentEvidence(FrozenModel):
    adjustment_id: str
    scope: Literal["CLAIM", "SERVICE_LINE"]
    group_code: str
    carc: str
    amount: MoneyEvidence
    quantity: Decimal | None = None
    source_refs: tuple[SourceSegmentRef, ...]


class ServiceIdentifier(FrozenModel):
    procedure_qualifier: str | None = None
    procedure_code: str | None = None
    modifiers: tuple[str, ...] = ()
    revenue_code: str | None = None
    raw_value: str


class ServiceLineAdjudication(FrozenModel):
    service_line_adjudication_id: str
    service_identifier: ServiceIdentifier
    line_charge_amount: MoneyEvidence | None = None
    payer_paid_amount: MoneyEvidence | None = None
    payer_reported_allowed_amount: MoneyEvidence | None = None
    service_units: Decimal | None = None
    unit_measure_code: str | None = None
    adjustments: tuple[AdjustmentEvidence, ...] = ()
    rarcs: tuple[QualifiedCode, ...] = ()
    dates: tuple[QualifiedDate, ...] = ()
    references: tuple[QualifiedReference, ...] = ()
    source_refs: tuple[SourceSegmentRef, ...]


class CorrectionLineage(FrozenModel):
    event_type: Literal["ORIGINAL", "REVERSAL", "REPLACEMENT", "ADJUSTMENT", "UNKNOWN"]
    chain_state: Literal["ACTIVE", "REVERSED", "SUPERSEDED", "REVIEW_REQUIRED"]
    raw_clp_status_code: str
    source_refs: tuple[SourceSegmentRef, ...]
    predecessor_event_ids: tuple[str, ...] = ()
    reverses_adjudication_id: str | None = None
    replaces_adjudication_id: str | None = None
    link_ruleset_version: str | None = None
    link_evidence_refs: tuple[SourceSegmentRef, ...] = ()

    @model_validator(mode="after")
    def validate_link_shape(self) -> CorrectionLineage:
        if self.event_type == "REVERSAL":
            if not self.reverses_adjudication_id:
                raise ValueError("REVERSAL requires reverses_adjudication_id")
            if self.reverses_adjudication_id not in self.predecessor_event_ids:
                raise ValueError("Reversed event must be a predecessor")
            if not self.link_ruleset_version or not self.link_evidence_refs:
                raise ValueError("REVERSAL link requires evidence and ruleset")

        if self.event_type == "REPLACEMENT":
            if not self.replaces_adjudication_id:
                raise ValueError("REPLACEMENT requires replaces_adjudication_id")
            if self.replaces_adjudication_id not in self.predecessor_event_ids:
                raise ValueError("Replaced event must be a predecessor")
            if not self.link_ruleset_version or not self.link_evidence_refs:
                raise ValueError("REPLACEMENT link requires evidence and ruleset")

        if self.event_type == "UNKNOWN" and self.chain_state != "REVIEW_REQUIRED":
            raise ValueError("UNKNOWN must be REVIEW_REQUIRED")

        if self.chain_state in ("REVERSED", "SUPERSEDED"):
            if not self.link_ruleset_version or not self.link_evidence_refs:
                raise ValueError("REVERSED/SUPERSEDED require validated link evidence")

        if self.predecessor_event_ids and (
            not self.link_ruleset_version or not self.link_evidence_refs
        ):
            raise ValueError("Linked event requires link evidence and ruleset")
        return self


class RemittanceClaimAdjudication(FrozenModel):
    adjudication_id: str
    transaction_id: UUID
    payer_claim_control_number: str | None = None
    provider_claim_identifier: str | None = None
    patient_control_number: str | None = None
    claim_status_code: str
    claim_filing_indicator_code: str | None = None
    payer_reported_submitted_charge: MoneyEvidence | None = None
    payer_paid_amount: MoneyEvidence | None = None
    patient_responsibility_amount: MoneyEvidence | None = None
    payer_reported_allowed_amount: MoneyEvidence | None = None
    rarcs: tuple[QualifiedCode, ...] = ()
    adjustments: tuple[AdjustmentEvidence, ...] = ()
    service_lines: tuple[ServiceLineAdjudication, ...] = ()
    dates: tuple[QualifiedDate, ...] = ()
    references: tuple[QualifiedReference, ...] = ()
    payer_identifier: RemittanceParty | None = None
    provider_identifier: RemittanceParty | None = None
    lineage: CorrectionLineage
    source_refs: tuple[SourceSegmentRef, ...]


class ProviderLevelAdjustment(FrozenModel):
    provider_adjustment_id: str
    reason_code: str
    reference_id: str | None
    amount: MoneyEvidence
    effective_date: date | None = None
    source_refs: tuple[SourceSegmentRef, ...]


class PaymentTransaction(FrozenModel):
    transaction_id: UUID
    transaction_control_number: str
    payment_amount: MoneyEvidence | None
    payment_method_code: str | None = None
    payment_format_code: str | None = None
    payment_date: date | None = None
    trace: PaymentTrace | None = None
    payer: RemittanceParty | None = None
    payee: RemittanceParty | None = None
    claims: tuple[RemittanceClaimAdjudication, ...] = ()
    provider_adjustments: tuple[ProviderLevelAdjustment, ...] = ()
    source_refs: tuple[SourceSegmentRef, ...]


class RemittanceBatch(FrozenModel):
    batch_id: UUID
    contract_version: Literal["1.0"]
    provenance: SourceProvenance
    ingestion: IngestionOutcome
    validation: ValidationResult
    transactions: tuple[PaymentTransaction, ...]


class StagedClaimTarget(FrozenModel):
    source_type: Literal["STAGED"]
    claim_intake_id: UUID


class CanonicalClaimTarget(FrozenModel):
    source_type: Literal["CANONICAL"]
    dispute_claim_id: UUID


class IndependentCanonicalClaimTarget(FrozenModel):
    source_type: Literal["CANONICAL_CLAIM"]
    canonical_claim_id: UUID


ClaimTarget = Annotated[
    StagedClaimTarget | CanonicalClaimTarget | IndependentCanonicalClaimTarget,
    Field(discriminator="source_type"),
]


class MatchEvidence(FrozenModel):
    field: str
    source_value: str | None
    candidate_value: str | None
    method: Literal["EXACT", "NORMALIZED_EXACT", "COMPOSITE"]
    result: Literal["MATCH", "NO_MATCH", "MISSING", "CONFLICT"]


class ClaimMatchCandidate(FrozenModel):
    target: ClaimTarget
    confidence: Literal["EXACT", "HIGH", "MODERATE", "LOW", "NONE"]
    score: ConfidenceScore | None = None
    evidence: tuple[MatchEvidence, ...]


class MatchResult(FrozenModel):
    match_id: UUID
    remittance_adjudication_id: str
    status: Literal["MATCHED", "NEEDS_REVIEW", "UNMATCHED", "CONFLICT"]
    target: ClaimTarget | None = None
    candidates: tuple[ClaimMatchCandidate, ...] = ()
    evidence: tuple[MatchEvidence, ...] = ()
    confidence: Literal["EXACT", "HIGH", "MODERATE", "LOW", "NONE"]
    matching_ruleset_version: str

    @model_validator(mode="after")
    def validate_target_status(self) -> MatchResult:
        if self.status == "MATCHED" and self.target is None:
            raise ValueError("MATCHED requires target")
        if self.status != "MATCHED" and self.target is not None:
            raise ValueError("Only MATCHED may have target")
        return self


class ReviewerResolution(FrozenModel):
    resolution_id: UUID
    match_id: UUID
    decision: Literal["ACCEPT", "REJECT", "SELECT_CANDIDATE"]
    selected_target: ClaimTarget | None
    reviewer_id: str = Field(min_length=1)
    resolved_at: datetime
    reason: str = Field(min_length=1)
    supersedes_resolution_id: UUID | None = None

    @field_validator("resolved_at")
    @classmethod
    def resolved_at_is_aware(cls, value: datetime) -> datetime:
        return _aware_utc(value)

    @model_validator(mode="after")
    def validate_decision_shape(self) -> ReviewerResolution:
        if self.decision in ("ACCEPT", "SELECT_CANDIDATE"):
            if self.selected_target is None:
                raise ValueError("ACCEPT/SELECT_CANDIDATE requires target")
        elif self.selected_target is not None:
            raise ValueError("REJECT cannot have selected_target")
        return self


class TransactionPaymentReconciliation(FrozenModel):
    reconciliation_id: UUID
    transaction_id: UUID
    ruleset_version: str
    bpr_amount: Decimal | None
    aggregate_clp_paid_amount: Decimal | None
    aggregate_plb_amount: Decimal | None
    currency: CurrencyCode | None
    plb_aggregate_basis: Literal["REPORTED_ITEMS", "NO_PLB_SEGMENTS", "UNAVAILABLE"]
    calculated_difference: Decimal | None
    status: Literal["BALANCED", "DISCREPANCY", "INCOMPLETE", "CURRENCY_CONFLICT"]
    bpr_source_refs: tuple[SourceSegmentRef, ...]
    clp_paid_source_refs: tuple[SourceSegmentRef, ...]
    plb_source_refs: tuple[SourceSegmentRef, ...]
    currency_source_refs: tuple[SourceSegmentRef, ...]
    calculation_source_refs: tuple[SourceSegmentRef, ...]


class ValidatedRemittanceEvidenceSubmission(FrozenModel):
    """Internal ingestion envelope for the batch plus separately contracted reconciliation results."""

    batch: RemittanceBatch
    reconciliations: tuple[TransactionPaymentReconciliation, ...] = ()

    @model_validator(mode="after")
    def reconciliation_transactions_belong_to_batch(self) -> ValidatedRemittanceEvidenceSubmission:
        transaction_ids = {transaction.transaction_id for transaction in self.batch.transactions}
        if any(item.transaction_id not in transaction_ids for item in self.reconciliations):
            raise ValueError("Every reconciliation must reference a transaction in the submitted batch")
        if len({item.reconciliation_id for item in self.reconciliations}) != len(self.reconciliations):
            raise ValueError("Reconciliation IDs must be unique within a submission")
        for item in self.reconciliations:
            if (
                item.status != "INCOMPLETE"
                or item.bpr_amount is not None
                or item.aggregate_clp_paid_amount is not None
                or item.aggregate_plb_amount is not None
                or item.calculated_difference is not None
                or item.currency is not None
                or item.plb_aggregate_basis != "UNAVAILABLE"
            ):
                raise ValueError(
                    "Caller-submitted reconciliation cannot be accepted as derived: "
                    "unverified 835 mappings require an INCOMPLETE/NOT_EVALUABLE result with no calculated amounts"
                )
        return self


class CorrectionChain(FrozenModel):
    adjudications: tuple[RemittanceClaimAdjudication, ...]
    validated: bool
    validation_result: ValidationResult

    @model_validator(mode="after")
    def validate_chain_graph(self) -> CorrectionChain:
        by_id = {item.adjudication_id: item for item in self.adjudications}
        if len(by_id) != len(self.adjudications):
            raise ValueError("Adjudication IDs must be unique")

        successors: dict[str, set[str]] = {event_id: set() for event_id in by_id}
        for item in self.adjudications:
            event_id = item.adjudication_id
            lineage = item.lineage
            if event_id in lineage.predecessor_event_ids:
                raise ValueError("Event cannot be its own predecessor")
            for predecessor_id in lineage.predecessor_event_ids:
                if predecessor_id not in by_id:
                    raise ValueError("Predecessor event is missing")
                successors[predecessor_id].add(event_id)

            if lineage.reverses_adjudication_id:
                predecessor = by_id.get(lineage.reverses_adjudication_id)
                if predecessor is None:
                    raise ValueError("Reversed adjudication is missing")
                if predecessor.lineage.event_type not in ("ORIGINAL", "REPLACEMENT"):
                    raise ValueError("REVERSAL target must be ORIGINAL or REPLACEMENT")

            if lineage.replaces_adjudication_id not in (None, *by_id.keys()):
                raise ValueError("Replaced adjudication is missing")

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(event_id: str) -> None:
            if event_id in visiting:
                raise ValueError("Correction chain contains a cycle")
            if event_id in visited:
                return
            visiting.add(event_id)
            for successor_id in successors[event_id]:
                visit(successor_id)
            visiting.remove(event_id)
            visited.add(event_id)

        for event_id in by_id:
            visit(event_id)

        for event_id, item in by_id.items():
            children = [by_id[child] for child in successors[event_id]]
            if item.lineage.chain_state == "REVERSED" and not any(
                child.lineage.event_type == "REVERSAL"
                and child.lineage.reverses_adjudication_id == event_id
                for child in children
            ):
                raise ValueError("REVERSED event requires linked reversal")
            if item.lineage.chain_state == "SUPERSEDED" and not any(
                child.lineage.event_type == "REPLACEMENT"
                and child.lineage.replaces_adjudication_id == event_id
                for child in children
            ):
                raise ValueError("SUPERSEDED event requires replacement")

        if self.validated:
            active = [
                event_id for event_id, item in by_id.items()
                if item.lineage.chain_state == "ACTIVE"
            ]
            active_leaves = [
                event_id for event_id in active
                if not any(
                    by_id[child].lineage.chain_state == "ACTIVE"
                    for child in successors[event_id]
                )
            ]
            if len(active) > 1 or len(active_leaves) > 1:
                raise ValueError("Validated chain permits at most one active leaf")
        return self
