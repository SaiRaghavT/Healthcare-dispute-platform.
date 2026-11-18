from decimal import Decimal

from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationInput,
    SegmentLineInput,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.claim_segmenter import (
    segment_claim,
)


def _claim(*, amount=None, lines):
    return ClaimSegmentationInput(
        claim_id="SYNTHETIC", billed_amount=amount, lines=lines
    )


def test_cpt_code_ranges_do_not_infer_surgical_service_or_high_dollar():
    for code in ("10000", "29827", "69999", "70450", "99213"):
        result = segment_claim(_claim(
            amount=Decimal("6500"),
            lines=[SegmentLineInput(line_number=1, service_code=code, place_of_service="22")],
        ))
        assert result.service_category == "UNKNOWN"
        assert result.financial_value_category == "NOT_CLASSIFIED"
        assert result.assigned_segment == "OTHER"
        assert result.confidence_interpretation == "UNCALIBRATED_HEURISTIC_NOT_A_PROBABILITY"


def test_pos_care_setting_is_independent_of_service_and_value():
    result = segment_claim(_claim(
        amount=Decimal("100"),
        lines=[SegmentLineInput(line_number=1, service_code="99213", place_of_service="11")],
    ))
    assert result.care_setting == "Office"
    assert result.service_category == "UNKNOWN"
    assert result.financial_value_category == "NOT_CLASSIFIED"
    assert result.pos_values == ["11"]


def test_conflicting_pos_is_retained_without_selecting_primary_setting():
    result = segment_claim(_claim(lines=[
        SegmentLineInput(line_number=1, service_code="70450", place_of_service="11"),
        SegmentLineInput(line_number=2, service_code="99213", place_of_service="22"),
    ]))
    assert result.care_setting == "CONFLICT"
    assert result.primary_place_of_service is None
    assert result.pos_values == ["11", "22"]
    assert any("POS_CONFLICT" in warning for warning in result.warnings)
    assert result.service_category == "UNKNOWN"


def test_missing_header_amount_does_not_sum_partial_line_amounts():
    result = segment_claim(_claim(lines=[
        SegmentLineInput(line_number=1, service_code="29827", place_of_service="22", billed_amount=Decimal("8000")),
        SegmentLineInput(line_number=2, service_code="99213", place_of_service="22", billed_amount=Decimal("10")),
    ]))
    assert result.financial_value_category == "NOT_CLASSIFIED"
    assert any("partial line totals were not used" in note for note in result.limitations)


def test_unmapped_mixed_service_lines_keep_line_provenance():
    result = segment_claim(_claim(lines=[
        SegmentLineInput(line_number=1, service_code="29827", place_of_service="22"),
        SegmentLineInput(line_number=2, service_code="70551", place_of_service="22"),
    ]))
    assert result.line_count == 2
    assert result.service_category == "UNKNOWN"
    assert len(result.mapping_provenance) == 2
    assert all("unapproved-empty-v1" in item for item in result.mapping_provenance)
