from decimal import Decimal
import pytest

from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationInput,
    SegmentLineInput,
)
from backend.app.modules.provider_preidr.services.claim_segmenter import (
    segment_claim,
)


def test_segment_high_dollar_surgical():
    claim = ClaimSegmentationInput(
        claim_id="CLM-SURG-01",
        billed_amount=Decimal("6500.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="29827",  # Arthroscopy rotator cuff repair
                place_of_service="22",
                billed_amount=Decimal("6500.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment == "HIGH_DOLLAR_SURGICAL"
    assert res.confidence >= 0.85
    assert any("HIGH_DOLLAR_SURGICAL" in r for r in res.matched_rules)
    assert res.primary_service_code == "29827"


def test_segment_multi_line_diagnostic():
    claim = ClaimSegmentationInput(
        claim_id="CLM-DIAG-02",
        billed_amount=Decimal("3000.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="70450",  # CT Head (Radiology)
                place_of_service="22",
                billed_amount=Decimal("1500.00"),
            ),
            SegmentLineInput(
                line_number=2,
                service_code="72148",  # MRI Lumbar Spine (Radiology)
                place_of_service="22",
                billed_amount=Decimal("1500.00"),
            ),
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment == "MULTI_LINE_DIAGNOSTIC"
    assert res.confidence == 0.95
    assert res.line_count == 2
    assert any("MULTI_LINE_DIAGNOSTIC" in r for r in res.matched_rules)


def test_segment_emergency_e_and_m_valid_cpt():
    # CPT 99285 in POS 23 -> EMERGENCY_E_AND_M
    claim = ClaimSegmentationInput(
        claim_id="CLM-EMERG-03",
        billed_amount=Decimal("2500.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="99285",  # Emergency Dept Visit Level 5
                place_of_service="23",
                billed_amount=Decimal("2500.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment == "EMERGENCY_E_AND_M"
    assert res.confidence == 0.95
    assert any("EMERGENCY_E_AND_M" in r for r in res.matched_rules)


def test_segment_non_em_in_pos_23_radiology_not_emergency_em():
    # CPT 70450 (CT Head) in POS 23 -> NOT EMERGENCY_E_AND_M (Diagnostic Outpatient)
    claim = ClaimSegmentationInput(
        claim_id="CLM-RAD-ER-01",
        billed_amount=Decimal("1200.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="70450",  # CT Head
                place_of_service="23",  # Emergency Department setting
                billed_amount=Decimal("1200.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment != "EMERGENCY_E_AND_M"
    assert res.assigned_segment == "ROUTINE_OUTPATIENT"
    assert any("DIAGNOSTIC_OUTPATIENT" in r for r in res.matched_rules)


def test_segment_non_em_in_pos_23_chest_xray_not_emergency_em():
    # CPT 71046 (Chest X-ray 2v) in POS 23 -> NOT EMERGENCY_E_AND_M
    claim = ClaimSegmentationInput(
        claim_id="CLM-RAD-ER-02",
        billed_amount=Decimal("350.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="71046",  # Chest X-ray
                place_of_service="23",
                billed_amount=Decimal("350.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment != "EMERGENCY_E_AND_M"
    assert res.assigned_segment == "ROUTINE_OUTPATIENT"


def test_segment_non_em_in_pos_23_ecg_not_emergency_em():
    # CPT 93010 (ECG interpretation) in POS 23 -> NOT EMERGENCY_E_AND_M
    claim = ClaimSegmentationInput(
        claim_id="CLM-CARDIO-ER-03",
        billed_amount=Decimal("150.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="93010",  # ECG interpretation
                place_of_service="23",
                billed_amount=Decimal("150.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment != "EMERGENCY_E_AND_M"
    assert res.assigned_segment == "ROUTINE_OUTPATIENT"


def test_segment_routine_outpatient():
    claim = ClaimSegmentationInput(
        claim_id="CLM-OUTP-04",
        billed_amount=Decimal("350.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="99213",  # Office/outpatient visit
                place_of_service="11",
                billed_amount=Decimal("350.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment == "ROUTINE_OUTPATIENT"
    assert res.confidence >= 0.80
    assert any("ROUTINE_OUTPATIENT" in r for r in res.matched_rules)


def test_segment_other_unclassified():
    claim = ClaimSegmentationInput(
        claim_id="CLM-OTHER-05",
        billed_amount=Decimal("100.00"),
        lines=[
            SegmentLineInput(
                line_number=1,
                service_code="UNKNOWN_CODE",
                place_of_service="99",
                billed_amount=Decimal("100.00"),
            )
        ],
    )
    res = segment_claim(claim)
    assert res.assigned_segment == "OTHER"
    assert res.confidence <= 0.50
    assert any("OTHER" in r for r in res.matched_rules)
