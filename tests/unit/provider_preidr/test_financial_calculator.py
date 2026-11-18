from decimal import Decimal
import pytest

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimFinancialInput,
    LineFinancialInput,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
    calculate_line_financials,
)


def test_line_financials_standard_calculation():
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("500.00"),
        allowed_amount=Decimal("350.00"),
        paid_amount=Decimal("280.00"),
        currency="USD",
    )
    result = calculate_line_financials(line)

    assert result.line_number == 1
    assert result.disallowed_amount == Decimal("150.00")  # 500 - 350
    assert result.disputed_amount == Decimal("220.00")    # 500 - 280
    assert result.payment_ratio_billed == Decimal("0.5600")  # 280 / 500 = 0.56
    assert result.payment_ratio_allowed == Decimal("0.8000") # 280 / 350 = 0.80
    assert result.warnings == []


def test_line_financials_never_converts_missing_to_zero():
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("400.00"),
        allowed_amount=None,
        paid_amount=None,
    )
    result = calculate_line_financials(line)

    assert result.disallowed_amount is None
    assert result.disputed_amount is None
    assert result.payment_ratio_billed is None
    assert result.payment_ratio_allowed is None


def test_line_financials_negative_disallowed_warning():
    # Allowed exceeds billed
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("200.00"),
        allowed_amount=Decimal("250.00"),
        paid_amount=Decimal("200.00"),
    )
    result = calculate_line_financials(line)

    assert result.disallowed_amount == Decimal("-50.00")
    assert any("NEGATIVE_DISALLOWED" in w for w in result.warnings)


def test_line_financials_overpayment_disputed_zero():
    # Paid exceeds billed
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("100.00"),
        allowed_amount=Decimal("100.00"),
        paid_amount=Decimal("150.00"),
    )
    result = calculate_line_financials(line)

    assert result.disputed_amount == Decimal("0.00")
    assert any("OVERPAYMENT" in w for w in result.warnings)


def test_line_financials_zero_denominator_ratio():
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("0.00"),
        allowed_amount=Decimal("0.00"),
        paid_amount=Decimal("0.00"),
    )
    result = calculate_line_financials(line)

    assert result.payment_ratio_billed is None
    assert result.payment_ratio_allowed is None
    assert any("Cannot calculate payment ratio on zero billed amount" in w for w in result.warnings)
    assert any("Cannot calculate payment ratio on zero allowed amount" in w for w in result.warnings)


def test_line_financials_round_half_up_precision():
    # 100 / 3 = 33.333333... -> ratio should round to 0.3333
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("3.00"),
        allowed_amount=Decimal("3.00"),
        paid_amount=Decimal("1.00"),
    )
    result = calculate_line_financials(line)
    assert result.payment_ratio_billed == Decimal("0.3333")


def test_claim_financials_exposes_three_independent_decimal_differences():
    result = calculate_claim_financials(
        ClaimFinancialInput(
            claim_id="synthetic",
            billed_amount=Decimal("1659.69"),
            allowed_amount=Decimal("425.65"),
            paid_amount=Decimal("362.54"),
            lines=[LineFinancialInput(line_number=1)],
        )
    )
    assert result.billed_minus_allowed == Decimal("1234.04")
    assert result.allowed_minus_paid == Decimal("63.11")
    assert result.billed_minus_paid == Decimal("1297.15")


def test_claim_financials_multi_line_aggregation():
    claim = ClaimFinancialInput(
        claim_id="CLM-001",
        billed_amount=Decimal("1000.00"),
        allowed_amount=Decimal("700.00"),
        paid_amount=Decimal("500.00"),
        currency="USD",
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("600.00"),
                allowed_amount=Decimal("400.00"),
                paid_amount=Decimal("300.00"),
            ),
            LineFinancialInput(
                line_number=2,
                billed_amount=Decimal("400.00"),
                allowed_amount=Decimal("300.00"),
                paid_amount=Decimal("200.00"),
            ),
        ],
    )
    result = calculate_claim_financials(claim)

    assert result.total_billed_header == Decimal("1000.00")
    assert result.total_billed_lines == Decimal("1000.00")
    assert result.total_allowed_lines == Decimal("700.00")
    assert result.total_paid_lines == Decimal("500.00")
    assert result.total_disallowed_calculated == Decimal("300.00")
    assert result.total_disputed_calculated == Decimal("500.00")
    assert result.payment_ratio_billed == Decimal("0.5000")
    assert result.data_completeness == "COMPLETE"
    assert result.billed_amount_source == "HEADER"
    assert result.line_billed_aggregate.status == "COMPLETE"
    assert result.line_billed_aggregate.lines_with_values == 2
    assert len(result.lines) == 2


def test_claim_financials_missing_header_uses_lines_fallback():
    claim = ClaimFinancialInput(
        claim_id="CLM-002",
        billed_amount=None,
        allowed_amount=None,
        paid_amount=None,
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("300.00"),
                allowed_amount=Decimal("200.00"),
                paid_amount=Decimal("150.00"),
            ),
        ],
    )
    result = calculate_claim_financials(claim)

    assert result.total_billed_header is None
    assert result.total_billed_lines == Decimal("300.00")
    assert result.billed_amount_effective == Decimal("300.00")
    assert result.billed_amount_source == "DERIVED_FROM_LINES"
    assert result.total_disallowed_calculated == Decimal("100.00")
    assert result.total_disputed_calculated == Decimal("150.00")
    assert result.payment_ratio_billed == Decimal("0.5000")


def test_claim_financials_partial_lines_not_mistaken_for_complete():
    """
    Verify that if some line amounts are missing, line aggregates are marked PARTIAL,
    total_*_lines is set to None (not mistaken for a complete total), and missing header
    amounts are NOT derived from partial line data.
    """
    claim = ClaimFinancialInput(
        claim_id="CLM-PARTIAL-01",
        billed_amount=None,  # Missing header
        allowed_amount=None,
        paid_amount=Decimal("100.00"),
        lines=[
            LineFinancialInput(line_number=1, billed_amount=Decimal("200.00"), paid_amount=Decimal("50.00")),
            LineFinancialInput(line_number=2, billed_amount=None, paid_amount=Decimal("50.00")),
        ],
    )
    result = calculate_claim_financials(claim)

    # Line billed aggregate is partial (1 of 2 lines)
    assert result.line_billed_aggregate.status == "PARTIAL"
    assert result.line_billed_aggregate.amount == Decimal("200.00")
    assert result.line_billed_aggregate.lines_with_values == 1
    assert result.line_billed_aggregate.total_lines == 2

    # total_billed_lines must be None so callers cannot mistake partial sum for complete
    assert result.total_billed_lines is None

    # Missing header must NOT be derived from partial line data
    assert result.billed_amount_effective is None
    assert result.billed_amount_source == "UNAVAILABLE"

    # Line paid aggregate is complete (2 of 2 lines)
    assert result.line_paid_aggregate.status == "COMPLETE"
    assert result.total_paid_lines == Decimal("100.00")
    assert result.paid_amount_effective == Decimal("100.00")
    assert result.paid_amount_source == "HEADER"

    # Claim cannot compute total_disputed or ratio without effective billed
    assert result.total_disputed_calculated is None
    assert result.payment_ratio_billed is None
    assert any("incomplete line aggregate cannot be used as a complete total" in w for w in result.warnings)


def test_claim_financials_completeness_statuses():
    # NO_LINES
    res_empty = calculate_claim_financials(ClaimFinancialInput(claim_id="C1", lines=[]))
    assert res_empty.data_completeness == "NO_LINES"
    assert res_empty.line_billed_aggregate.status == "UNAVAILABLE"

    # UNBILLED
    res_unbilled = calculate_claim_financials(
        ClaimFinancialInput(
            claim_id="C2",
            lines=[LineFinancialInput(line_number=1, billed_amount=None)],
        )
    )
    assert res_unbilled.data_completeness == "UNBILLED"

    # MISSING_PAYMENT_DATA
    res_nopay = calculate_claim_financials(
        ClaimFinancialInput(
            claim_id="C3",
            billed_amount=Decimal("100.00"),
            lines=[LineFinancialInput(line_number=1, billed_amount=Decimal("100.00"))],
        )
    )
    assert res_nopay.data_completeness == "MISSING_PAYMENT_DATA"

    # PARTIAL_DATA
    res_partial = calculate_claim_financials(
        ClaimFinancialInput(
            claim_id="C4",
            billed_amount=Decimal("200.00"),
            paid_amount=Decimal("100.00"),
            lines=[
                LineFinancialInput(line_number=1, billed_amount=Decimal("100.00"), paid_amount=Decimal("50.00")),
                LineFinancialInput(line_number=2, billed_amount=None, paid_amount=Decimal("50.00")),
            ],
        )
    )
    assert res_partial.data_completeness == "PARTIAL_DATA"
