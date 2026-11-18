from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from backend.app.modules.provider_preidr.schemas.analysis import (
    CARCGroupSummary,
    ClaimAdjustmentItem,
    RemittanceReconciliationResult,
    RemittanceStatus,
)

TWO_PLACES = Decimal("0.01")
ROUNDING_TOLERANCE = Decimal("0.05")

CARC_GROUP_NAMES: dict[str, str] = {
    "CO": "Contractual Obligation",
    "PR": "Patient Responsibility",
    "OA": "Other Adjustment",
    "PI": "Payer Initiated Reduction",
    "CR": "Correction and Reversal",
}


def _quantize_currency(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def reconcile_claim_remittance(
    claim_id: str,
    billed_amount: Decimal | None,
    paid_amount: Decimal | None,
    adjustments: list[ClaimAdjustmentItem],
    billed_source: str | None = None,
) -> RemittanceReconciliationResult:
    """
    Reconcile claim-level remittance adjustments (CARC) against the claim's net reduction.

    Formula:
      net_reduction = billed_amount - paid_amount
      unreconciled_delta = net_reduction - sum(adjustment_amounts)

    Classification:
      - abs(delta) == 0.00 -> BALANCED
      - 0.00 < abs(delta) <= 0.05 -> ROUNDING_VARIANCE
      - abs(delta) > 0.05 -> UNRECONCILED_GAP
      - Missing billed or paid -> MISSING_CLAIM_TOTALS
      - Missing adjustments when reduction > 0 -> MISSING_REMITTANCE
    """
    notes: list[str] = []

    billed = _quantize_currency(billed_amount)
    paid = _quantize_currency(paid_amount)

    # -------------------------------------------------------------------------
    # 1. Aggregate Adjustments by CARC Group Code
    # -------------------------------------------------------------------------
    group_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    group_counts: dict[str, int] = defaultdict(int)
    group_reasons: dict[str, set[str]] = defaultdict(set)
    reason_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))

    total_adjustments = Decimal("0.00")

    for item in adjustments:
        adj_amt = _quantize_currency(item.adjustment_amount) or Decimal("0.00")
        total_adjustments += adj_amt

        grp = item.group_code.strip().upper()
        reason = item.reason_code.strip().upper()

        group_totals[grp] += adj_amt
        group_counts[grp] += 1
        group_reasons[grp].add(reason)
        reason_totals[reason] += adj_amt

    total_adjustments = (
        total_adjustments.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if adjustments
        else None
    )

    carc_summaries: list[CARCGroupSummary] = []
    for grp, total in sorted(group_totals.items(), key=lambda x: x[1], reverse=True):
        carc_summaries.append(
            CARCGroupSummary(
                group_code=grp,
                group_name=CARC_GROUP_NAMES.get(grp, "Other / Uncategorized"),
                total_amount=total.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                adjustment_count=group_counts[grp],
                reason_codes=sorted(list(group_reasons[grp])),
            )
        )

    top_reasons = [
        r for r, _ in sorted(reason_totals.items(), key=lambda x: x[1], reverse=True)
    ]

    # -------------------------------------------------------------------------
    # 2. Net Reduction and Delta Reconciliation
    # -------------------------------------------------------------------------
    if billed is None or paid is None:
        adj_suffix = (
            " No remittance adjustment records were available."
            if not adjustments
            else ""
        )
        if billed is not None and paid is None:
            billed_origin = (
                f"effective billed amount (${billed}) was derived from service lines"
                if billed_source == "DERIVED_FROM_LINES"
                else f"claim billed amount (${billed}) was supplied"
            )
            notes.append(
                f"Remittance reconciliation was unavailable because payment information (paid_amount) was not supplied ({billed_origin}).{adj_suffix}"
            )
        elif billed is None and paid is not None:
            notes.append(
                f"Remittance reconciliation was unavailable because effective billed amount was not supplied (paid_amount=${paid}).{adj_suffix}"
            )
        else:
            notes.append(
                f"Remittance reconciliation was unavailable because billed and paid amounts were not supplied.{adj_suffix}"
            )
        return RemittanceReconciliationResult(
            claim_id=claim_id,
            billed_amount=billed,
            paid_amount=paid,
            net_reduction=None,
            total_adjustments=total_adjustments,
            unreconciled_delta=None,
            status="MISSING_CLAIM_TOTALS",
            is_reconciled=False,
            carc_group_breakdown=carc_summaries,
            top_reason_codes=top_reasons,
            notes=notes,
            adjustment_entries=list(adjustments),
        )

    net_reduction = (billed - paid).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    unreconciled_delta = (
        (net_reduction - total_adjustments).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if total_adjustments is not None
        else None
    )
    abs_delta = abs(unreconciled_delta) if unreconciled_delta is not None else None

    status: RemittanceStatus
    is_reconciled: bool

    if not adjustments:
        status = "MISSING_REMITTANCE"
        is_reconciled = False
        unreconciled_delta = None
        notes.append(
            "Claim-record adjustment comparison is unavailable because no claim-record adjustment evidence was supplied."
        )
    elif abs_delta == Decimal("0.00"):
        status = "BALANCED"
        is_reconciled = True
        notes.append(
            f"Claim-record adjustment comparison balanced: total claim-record adjustments (${total_adjustments}) match billed-minus-paid (${net_reduction}) exactly."
        )
    elif abs_delta is not None and abs_delta <= ROUNDING_TOLERANCE:
        status = "ROUNDING_VARIANCE"
        is_reconciled = True
        notes.append(
            f"Claim-record adjustment comparison is within rounding variance of ${abs_delta} (tolerance: ${ROUNDING_TOLERANCE})."
        )
    else:
        status = "UNRECONCILED_GAP"
        is_reconciled = False
        notes.append(
            f"Claim-record comparison residual: billed-minus-paid (${net_reduction}) differs from "
            f"claim-record adjustments (${total_adjustments}) by ${unreconciled_delta}. This is not a CAS discrepancy."
        )

    return RemittanceReconciliationResult(
        claim_id=claim_id,
        billed_amount=billed,
        paid_amount=paid,
        net_reduction=net_reduction,
        total_adjustments=total_adjustments,
        unreconciled_delta=unreconciled_delta,
        status=status,
        is_reconciled=is_reconciled,
        carc_group_breakdown=carc_summaries,
        top_reason_codes=top_reasons,
        notes=notes,
        adjustment_entries=list(adjustments),
    )

