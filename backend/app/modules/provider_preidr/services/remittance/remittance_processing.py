"""Database-free processing for normalized remittance evidence.

Raw 005010X221A1 mapping remains unverified. Contract evidence can be
reconciled using its explicit amounts and signs without interpreting raw X12.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DecimalException
import json
from typing import Iterable, Literal
from uuid import UUID

from backend.app.modules.provider_preidr.schemas.remittance import (
    PaymentTransaction,
    RemittanceClaimAdjudication,
    SourceSegmentRef,
    TransactionPaymentReconciliation,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import (
    transaction_reconciliation_identity,
)


MAPPING_REGISTRY_NAME = "x12-835-005010X221A1"
MAPPING_REGISTRY_VERSION = "1.0.0-unverified"
TRANSACTION_RECONCILIATION_RULESET_VERSION = "transaction-payment-v1"


@dataclass(frozen=True, slots=True)
class MappingDefinition:
    segment_id: str
    purpose: str
    verification_status: Literal["UNVERIFIED"] = "UNVERIFIED"


# Segment families are listed for inventory only; positions and loop semantics
# are intentionally absent until they can be verified against licensed material.
MAPPING_REGISTRY: tuple[MappingDefinition, ...] = tuple(
    MappingDefinition(segment_id=segment, purpose=purpose)
    for segment, purpose in (
        ("BPR", "payment information"),
        ("TRN", "payment trace/reassociation"),
        ("CUR", "currency context"),
        ("REF", "qualified references"),
        ("DTM", "qualified dates"),
        ("N1", "party identification"),
        ("NM1", "party identification"),
        ("CLP", "claim adjudication"),
        ("SVC", "service-line adjudication"),
        ("CAS", "adjustment evidence"),
        ("LQ", "remark codes"),
        ("PLB", "provider-level adjustments"),
    )
)


@dataclass(frozen=True, slots=True)
class MappingFinding:
    code: str
    severity: Literal["WARNING", "ERROR"]
    segment_id: str
    segment_ordinal: int
    message: str
    registry_name: str = MAPPING_REGISTRY_NAME
    registry_version: str = MAPPING_REGISTRY_VERSION


def inspect_835_mappings(segments: Iterable[object]) -> tuple[MappingFinding, ...]:
    """Report guide-dependent segments as unresolved; never guess semantics."""
    known = {item.segment_id for item in MAPPING_REGISTRY}
    findings: list[MappingFinding] = []
    for segment in segments:
        segment_id = getattr(segment, "segment_id", "")
        if segment_id not in known:
            continue
        findings.append(
            MappingFinding(
                code="MAPPING_UNVERIFIED",
                severity="WARNING",
                segment_id=segment_id,
                segment_ordinal=getattr(segment, "ordinal", 0),
                message=(
                    f"{segment_id} was preserved but not normalized: its 835 "
                    "element/loop mapping is not verified against the licensed guide."
                ),
            )
        )
    return tuple(findings)


@dataclass(frozen=True, slots=True)
class TransactionReconciliation:
    """Exact equation result over already verified, consistently signed inputs."""

    equation: str
    reported_total: Decimal | None
    contributing_total: Decimal | None
    difference: Decimal | None
    status: Literal["BALANCED", "DISCREPANCY", "INCOMPLETE"]


def reconcile_transaction(
    *,
    reported_total: Decimal | None,
    contributing_amounts: Iterable[Decimal | None] | None,
    equation: str,
) -> TransactionReconciliation:
    """Evaluate a caller-supplied, verified equation exactly, with no tolerance.

    The equation and already-normalized values are supplied by a mapping which
    the caller has verified. This generic routine contains no X12 sign rules.
    Missing values stay missing; absent contributors differ from an empty set.
    """
    contributors = None if contributing_amounts is None else tuple(contributing_amounts)
    if reported_total is None or contributors is None or any(value is None for value in contributors):
        return TransactionReconciliation(
            equation, reported_total, None, None, "INCOMPLETE"
        )
    contributing_total = sum((value for value in contributors if value is not None), Decimal("0"))
    difference = reported_total - contributing_total
    return TransactionReconciliation(
        equation,
        reported_total,
        contributing_total,
        difference,
        "BALANCED" if difference == 0 else "DISCREPANCY",
    )


def derive_unverified_transaction_reconciliation(
    *, batch_id: UUID, transaction: PaymentTransaction
) -> TransactionPaymentReconciliation:
    """Create an auditable NOT_EVALUABLE result without guessing 835 sign semantics."""
    bpr_refs = tuple(ref for ref in transaction.source_refs if ref.segment_id == "BPR")
    clp_refs = tuple(
        ref for claim in transaction.claims for ref in claim.source_refs if ref.segment_id == "CLP"
    )
    plb_refs = tuple(
        ref for adjustment in transaction.provider_adjustments for ref in adjustment.source_refs
    )
    identity, _ = transaction_reconciliation_identity(
        transaction_id=transaction.transaction_id,
        ruleset_version=TRANSACTION_RECONCILIATION_RULESET_VERSION,
        evidence={"batch_id": str(batch_id), "transaction": transaction.model_dump(mode="json"), "status": "INCOMPLETE"},
    )
    return TransactionPaymentReconciliation(
        reconciliation_id=identity,
        transaction_id=transaction.transaction_id,
        ruleset_version=MAPPING_REGISTRY_VERSION,
        bpr_amount=None,
        aggregate_clp_paid_amount=None,
        aggregate_plb_amount=None,
        currency=None,
        plb_aggregate_basis="UNAVAILABLE",
        calculated_difference=None,
        status="INCOMPLETE",
        bpr_source_refs=bpr_refs,
        clp_paid_source_refs=clp_refs,
        plb_source_refs=plb_refs,
        currency_source_refs=(),
        calculation_source_refs=(),
    )


def derive_transaction_payment_reconciliation(
    *,
    batch_id: UUID,
    transaction: PaymentTransaction,
    adjudications: Iterable[RemittanceClaimAdjudication],
    active_adjudication_ids: set[str],
    lineage_status: str,
    lineage_findings: Iterable[dict[str, str]],
    batch_validation_status: str,
    lineage_evidence: Iterable[dict],
) -> tuple[TransactionPaymentReconciliation, str, list[dict[str, str]]]:
    """Calculate the Contract v1 transaction equation from normalized evidence.

    The existing contract fixture specifies ``BPR - (CLP paid + PLB)``. Amount
    signs are consumed exactly as reported in MoneyEvidence; this routine does
    not infer or apply X12 sign conversions. CAS is not a separate contributor
    in that contract equation.
    """
    claims = tuple(adjudications)
    lineage_evidence = tuple(lineage_evidence)
    findings = list(lineage_findings)
    active_claims = tuple(
        claim for claim in claims if claim.adjudication_id in active_adjudication_ids
    )
    bpr = transaction.payment_amount
    bpr_refs = _unique_refs(
        ([bpr.source_ref] if bpr is not None else [])
        + [ref for ref in transaction.source_refs if ref.segment_id == "BPR"]
    )
    clp_amounts = [claim.payer_paid_amount for claim in active_claims]
    clp_refs = _unique_refs(
        [amount.source_ref for amount in clp_amounts if amount is not None]
    )
    plb_amounts = [adjustment.amount for adjustment in transaction.provider_adjustments]
    plb_refs = _unique_refs(
        [ref for adjustment in transaction.provider_adjustments for ref in adjustment.source_refs]
        + [amount.source_ref for amount in plb_amounts]
    )
    currency_refs = _unique_refs(
        ([ref for ref in bpr.currency_evidence.source_refs] if bpr is not None else [])
        + [
            ref
            for amount in (*clp_amounts, *plb_amounts)
            if amount is not None
            for ref in amount.currency_evidence.source_refs
        ]
    )
    calculation_refs = _unique_refs([*bpr_refs, *clp_refs, *plb_refs])
    validation_findings = findings

    def build(
        *,
        status: str,
        bpr_value: Decimal | None = None,
        clp_total: Decimal | None = None,
        plb_total: Decimal | None = None,
        currency: str | None = None,
        difference: Decimal | None = None,
        plb_basis: str = "UNAVAILABLE",
        used_refs: tuple[SourceSegmentRef, ...] = (),
    ) -> TransactionPaymentReconciliation:
        evidence_identity = {
            "batch_id": str(batch_id),
            "transaction": transaction.model_dump(mode="json"),
            "adjudications": [
                claim.model_dump(mode="json")
                for claim in sorted(claims, key=lambda item: item.adjudication_id)
            ],
            "active_adjudication_ids": sorted(active_adjudication_ids),
            "lineage_status": lineage_status,
            "lineage_findings": validation_findings,
            "lineage_evidence": sorted(
                lineage_evidence,
                key=lambda item: (
                    str(item.get("batch_id", "")),
                    str(item.get("adjudication_id", "")),
                ),
            ),
            "batch_validation_status": batch_validation_status,
        }
        evidence_identity = _order_independent(evidence_identity)
        identity, _ = transaction_reconciliation_identity(
            transaction_id=transaction.transaction_id,
            ruleset_version=TRANSACTION_RECONCILIATION_RULESET_VERSION,
            evidence=evidence_identity,
        )
        return TransactionPaymentReconciliation(
            reconciliation_id=identity,
            transaction_id=transaction.transaction_id,
            ruleset_version=TRANSACTION_RECONCILIATION_RULESET_VERSION,
            bpr_amount=bpr_value,
            aggregate_clp_paid_amount=clp_total,
            aggregate_plb_amount=plb_total,
            currency=currency,
            plb_aggregate_basis=plb_basis,
            calculated_difference=difference,
            status=status,
            bpr_source_refs=bpr_refs,
            clp_paid_source_refs=clp_refs,
            plb_source_refs=plb_refs,
            currency_source_refs=currency_refs,
            calculation_source_refs=used_refs,
        )

    def incomplete(code: str, message: str) -> tuple[TransactionPaymentReconciliation, str, list[dict[str, str]]]:
        validation_findings = sorted(
            [*findings, {"code": code, "message": message}],
            key=lambda item: (item.get("code", ""), item.get("message", "")),
        )
        return (
            build(status="INCOMPLETE"),
            _reconciliation_evidence_digest(build(status="INCOMPLETE"), evidence={
                "batch_id": str(batch_id),
                "transaction": transaction.model_dump(mode="json"),
                "adjudications": [claim.model_dump(mode="json") for claim in claims],
                "active_adjudication_ids": sorted(active_adjudication_ids),
                "lineage_status": lineage_status,
                "lineage_findings": validation_findings,
                "lineage_evidence": list(lineage_evidence),
                "batch_validation_status": batch_validation_status,
            }),
            validation_findings,
        )

    if batch_validation_status not in {"VALID", "VALID_WITH_WARNINGS"}:
        return incomplete("BATCH_NOT_VALIDATED", "Batch validation did not produce usable evidence.")
    if lineage_status != "VALIDATED":
        return incomplete("CORRECTION_LINEAGE_PENDING", "Correction lineage is incomplete or unresolved.")
    if not claims:
        return incomplete("CLAIM_EVIDENCE_MISSING", "Transaction has no persisted claim adjudication evidence.")
    if bpr is None:
        return incomplete("BPR_AMOUNT_MISSING", "Transaction payment amount is missing.")
    if any(amount is None for amount in clp_amounts):
        return incomplete("ACTIVE_CLP_PAID_AMOUNT_MISSING", "An active adjudication has no payer-paid amount.")

    monetary_values = [bpr, *(amount for amount in clp_amounts if amount is not None), *plb_amounts]
    if any(not amount.amount.is_finite() for amount in monetary_values):
        return incomplete("NON_FINITE_AMOUNT", "Non-finite monetary evidence cannot be reconciled.")

    currencies = {amount.currency for amount in monetary_values}
    if len(currencies) != 1:
        plb_basis = "REPORTED_ITEMS" if plb_amounts else "NO_PLB_SEGMENTS"
        return (
            build(status="CURRENCY_CONFLICT", bpr_value=bpr.amount, plb_basis=plb_basis),
            _reconciliation_evidence_digest(build(status="CURRENCY_CONFLICT", bpr_value=bpr.amount), evidence={
                "batch_id": str(batch_id),
                "transaction": transaction.model_dump(mode="json"),
                "adjudications": [claim.model_dump(mode="json") for claim in claims],
                "active_adjudication_ids": sorted(active_adjudication_ids),
                "lineage_status": lineage_status,
                "lineage_findings": validation_findings,
                "lineage_evidence": list(lineage_evidence),
                "batch_validation_status": batch_validation_status,
            }),
            validation_findings,
        )

    try:
        clp_total = sum(
            (amount.amount for amount in clp_amounts if amount is not None), Decimal("0")
        )
        plb_total = sum((amount.amount for amount in plb_amounts), Decimal("0"))
        calculation = reconcile_transaction(
            reported_total=bpr.amount,
            contributing_amounts=(clp_total, plb_total),
            equation="BPR - (aggregate CLP paid + aggregate PLB)",
        )
    except DecimalException:
        return incomplete("DECIMAL_CALCULATION_ERROR", "Decimal arithmetic could not be completed.")

    plb_basis = "REPORTED_ITEMS" if plb_amounts else "NO_PLB_SEGMENTS"
    used_refs = _unique_refs([*bpr_refs, *clp_refs, *plb_refs])
    result = build(
        status=calculation.status,
        bpr_value=bpr.amount,
        clp_total=clp_total,
        plb_total=plb_total,
        currency=next(iter(currencies)),
        difference=calculation.difference,
        plb_basis=plb_basis,
        used_refs=used_refs,
    )
    digest = _reconciliation_evidence_digest(
        result,
        evidence={
            "batch_id": str(batch_id),
            "transaction": transaction.model_dump(mode="json"),
            "adjudications": [claim.model_dump(mode="json") for claim in claims],
            "active_adjudication_ids": sorted(active_adjudication_ids),
            "lineage_status": lineage_status,
            "lineage_findings": validation_findings,
            "lineage_evidence": list(lineage_evidence),
            "batch_validation_status": batch_validation_status,
        },
    )
    return result, digest, validation_findings


def _reconciliation_evidence_digest(
    result: TransactionPaymentReconciliation, *, evidence: dict
) -> str:
    """Return a canonical digest of calculation inputs and outcome for storage provenance."""
    from backend.app.modules.provider_preidr.services.remittance.remittance_identity import (
        transaction_reconciliation_identity,
    )

    _, digest = transaction_reconciliation_identity(
        transaction_id=result.transaction_id,
        ruleset_version=result.ruleset_version,
        evidence=_order_independent({**evidence, "result": result.model_dump(mode="json")}),
    )
    return digest


def _order_independent(value):
    """Canonicalize evidence collections whose order has no calculation meaning."""
    if isinstance(value, dict):
        return {key: _order_independent(item) for key, item in value.items()}
    if isinstance(value, list):
        normalized = [_order_independent(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(
            item, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ))
    return value


def _unique_refs(refs: Iterable[SourceSegmentRef]) -> tuple[SourceSegmentRef, ...]:
    by_identity = {
        ref.model_dump_json(): ref
        for ref in refs
    }
    return tuple(by_identity[key] for key in sorted(by_identity))
