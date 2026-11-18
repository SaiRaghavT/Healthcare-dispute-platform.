from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
    _hydrate_remittance,
)


def test_hydration_preserves_missing_claim_record_adjustment_amount_as_null():
    row = SimpleNamespace(
        remittance_status="MISSING_REMITTANCE",
        effective_billed_amount=Decimal("1659.69"),
        effective_paid_amount=Decimal("362.54"),
        remittance_total_adjustments=None,
        remittance_unreconciled_delta=None,
        is_remittance_reconciled=False,
    )

    result = _hydrate_remittance(row, uuid4(), {})

    assert result is not None
    assert result.total_adjustments is None
    assert result.unreconciled_delta is None


def test_hydration_uses_immutable_details_for_claim_record_adjustment_provenance():
    row = SimpleNamespace(remittance_status="MISSING_REMITTANCE")
    details = {
        "claim_record_adjustment_comparison": {
            "evidence_category": "CLAIM_RECORD_ADJUSTMENTS",
            "claim_id": "synthetic",
            "billed_amount": "1659.69",
            "paid_amount": "362.54",
            "net_reduction": "1297.15",
            "total_adjustments": "63.11",
            "unreconciled_delta": "1234.04",
            "status": "UNRECONCILED_GAP",
            "is_reconciled": False,
            "carc_group_breakdown": [],
            "top_reason_codes": [],
            "notes": [],
            "adjustment_entries": [
                {
                    "group_code": "CO",
                    "reason_code": "45",
                    "adjustment_amount": "63.11",
                    "source_system": "synthetic-test",
                    "source_reference": "row-1",
                }
            ],
        }
    }

    result = _hydrate_remittance(row, uuid4(), details)

    assert result is not None
    assert result.total_adjustments == Decimal("63.11")
    assert result.adjustment_entries[0].source_reference == "row-1"
