from decimal import Decimal
import pytest

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimAdjustmentItem,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_reconciler import (
    reconcile_claim_remittance,
)


def test_remittance_reconciler_balanced():
    # Billed 1000.00, Paid 700.00 -> Reduction = 300.00
    # Adjustments: CO:45 for 200.00, PR:1 for 100.00 -> Total Adjustments = 300.00
    adjustments = [
        ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("200.00")),
        ClaimAdjustmentItem(group_code="PR", reason_code="1", adjustment_amount=Decimal("100.00")),
    ]
    result = reconcile_claim_remittance(
        claim_id="CLM-REMIT-01",
        billed_amount=Decimal("1000.00"),
        paid_amount=Decimal("700.00"),
        adjustments=adjustments,
    )

    assert result.is_reconciled is True
    assert result.status == "BALANCED"
    assert result.net_reduction == Decimal("300.00")
    assert result.total_adjustments == Decimal("300.00")
    assert result.unreconciled_delta == Decimal("0.00")
    assert len(result.carc_group_breakdown) == 2
    # CO is 200, PR is 100 -> CO first
    assert result.carc_group_breakdown[0].group_code == "CO"
    assert result.carc_group_breakdown[0].group_name == "Contractual Obligation"
    assert result.carc_group_breakdown[0].total_amount == Decimal("200.00")


def test_remittance_reconciler_rounding_variance():
    # Reduction is 300.00, Adjustments sum to 299.98 (delta: $0.02 <= $0.05)
    adjustments = [
        ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("299.98")),
    ]
    result = reconcile_claim_remittance(
        claim_id="CLM-REMIT-ROUND",
        billed_amount=Decimal("1000.00"),
        paid_amount=Decimal("700.00"),
        adjustments=adjustments,
    )

    assert result.is_reconciled is True
    assert result.status == "ROUNDING_VARIANCE"
    assert result.unreconciled_delta == Decimal("0.02")


def test_remittance_reconciler_unreconciled_gap():
    # Reduction is 500.00, Adjustments sum to 300.00 (delta: $200.00 > $0.05)
    adjustments = [
        ClaimAdjustmentItem(group_code="OA", reason_code="97", adjustment_amount=Decimal("300.00")),
    ]
    result = reconcile_claim_remittance(
        claim_id="CLM-REMIT-GAP",
        billed_amount=Decimal("1000.00"),
        paid_amount=Decimal("500.00"),
        adjustments=adjustments,
    )

    assert result.is_reconciled is False
    assert result.status == "UNRECONCILED_GAP"
    assert result.unreconciled_delta == Decimal("200.00")


def test_remittance_reconciler_missing_adjustments_when_reduction_exists():
    result = reconcile_claim_remittance(
        claim_id="CLM-REMIT-NONE",
        billed_amount=Decimal("500.00"),
        paid_amount=Decimal("200.00"),
        adjustments=[],
    )

    assert result.is_reconciled is False
    assert result.status == "MISSING_REMITTANCE"
    assert result.net_reduction == Decimal("300.00")
    assert result.total_adjustments is None
    assert result.unreconciled_delta is None


def test_claim_record_adjustment_comparison_keeps_provenance_and_is_not_cas():
    adjustment = ClaimAdjustmentItem(
        group_code="CO",
        reason_code="45",
        adjustment_amount=Decimal("63.11"),
        source_system="synthetic-test",
        source_reference="row-1",
    )
    result = reconcile_claim_remittance(
        claim_id="SYNTHETIC-CLAIM",
        billed_amount=Decimal("1659.69"),
        paid_amount=Decimal("362.54"),
        adjustments=[adjustment],
    )

    assert result.net_reduction == Decimal("1297.15")
    assert result.total_adjustments == Decimal("63.11")
    assert result.unreconciled_delta == Decimal("1234.04")
    assert result.adjustment_entries == [adjustment]
    assert "not a CAS discrepancy" in " ".join(result.notes)


def test_remittance_reconciler_paid_in_full_zero_reduction():
    result = reconcile_claim_remittance(
        claim_id="CLM-PAID-FULL",
        billed_amount=Decimal("500.00"),
        paid_amount=Decimal("500.00"),
        adjustments=[],
    )

    assert result.is_reconciled is False
    assert result.status == "MISSING_REMITTANCE"
    assert result.net_reduction == Decimal("0.00")
    assert result.total_adjustments is None


def test_remittance_reconciler_missing_claim_totals():
    result = reconcile_claim_remittance(
        claim_id="CLM-NO-TOTALS",
        billed_amount=None,
        paid_amount=Decimal("200.00"),
        adjustments=[
            ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("50.00"))
        ],
    )

    assert result.is_reconciled is False
    assert result.status == "MISSING_CLAIM_TOTALS"
    assert result.total_adjustments == Decimal("50.00")
    assert result.net_reduction is None
    assert result.unreconciled_delta is None


def test_remittance_reconciler_all_five_groups_contribute():
    # Billed 1500, Paid 1000 -> Net Reduction = 500
    # Adjustments:
    # CO: 200, PR: 100, OA: 100, PI: 50, CR: 50 -> Total = 500
    adjustments = [
        ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("200.00")),
        ClaimAdjustmentItem(group_code="PR", reason_code="1", adjustment_amount=Decimal("100.00")),
        ClaimAdjustmentItem(group_code="OA", reason_code="23", adjustment_amount=Decimal("100.00")),
        ClaimAdjustmentItem(group_code="PI", reason_code="B15", adjustment_amount=Decimal("50.00")),
        ClaimAdjustmentItem(group_code="CR", reason_code="94", adjustment_amount=Decimal("50.00")),
    ]
    result = reconcile_claim_remittance(
        claim_id="CLM-ALL-GROUPS",
        billed_amount=Decimal("1500.00"),
        paid_amount=Decimal("1000.00"),
        adjustments=adjustments,
    )

    assert result.is_reconciled is True
    assert result.status == "BALANCED"
    assert result.total_adjustments == Decimal("500.00")
    group_codes = {g.group_code for g in result.carc_group_breakdown}
    assert group_codes == {"CO", "PR", "OA", "PI", "CR"}


def test_remittance_reconciler_negative_adjustments_reversals():
    """
    Verify algebraic summation for signed adjustment amounts (e.g. reversal/credit adjustments).
    Billed 1000, Paid 800 -> Net reduction = 200
    Adjustments: CO:45 for 250.00, CR:reversal for -50.00 -> Total = 200.00
    """
    adjustments = [
        ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("250.00")),
        ClaimAdjustmentItem(group_code="CR", reason_code="REV", adjustment_amount=Decimal("-50.00")),
    ]
    result = reconcile_claim_remittance(
        claim_id="CLM-SIGNED-REVERSAL",
        billed_amount=Decimal("1000.00"),
        paid_amount=Decimal("800.00"),
        adjustments=adjustments,
    )

    assert result.is_reconciled is True
    assert result.status == "BALANCED"
    assert result.net_reduction == Decimal("200.00")
    assert result.total_adjustments == Decimal("200.00")
    assert result.unreconciled_delta == Decimal("0.00")


def test_remittance_reconciler_missing_paid_preserves_derived_billed_explanation():
    result = reconcile_claim_remittance(
        claim_id="CLM-DERIVED-BILLED-NO-PAID",
        billed_amount=Decimal("250.00"),
        paid_amount=None,
        adjustments=[],
        billed_source="DERIVED_FROM_LINES",
    )

    assert result.is_reconciled is False
    assert result.status == "MISSING_CLAIM_TOTALS"
    assert result.billed_amount == Decimal("250.00")
    assert result.paid_amount is None
    joined = " ".join(result.notes).lower()
    assert "payment information (paid_amount)" in joined
    assert "derived from service lines" in joined
    assert "no remittance adjustment records were available" in joined
    assert "billed or paid amount is unavailable" not in joined


def test_remittance_reconciler_missing_billed_paid_and_adjustments_warning():
    result = reconcile_claim_remittance(
        claim_id="CLM-EMPTY-REMIT",
        billed_amount=None,
        paid_amount=None,
        adjustments=[],
    )
    assert result.status == "MISSING_CLAIM_TOTALS"
    assert result.is_reconciled is False
    joined = " ".join(result.notes)
    assert "No remittance adjustment records were available." in joined
