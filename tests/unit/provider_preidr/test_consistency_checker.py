from decimal import Decimal
import pytest

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimFinancialInput,
    LineFinancialInput,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.consistency_checker import (
    check_claim_consistency,
)


def test_consistency_checker_perfect_match():
    claim = ClaimFinancialInput(
        claim_id="CLM-PERFECT",
        billed_amount=Decimal("500.00"),
        allowed_amount=Decimal("350.00"),
        paid_amount=Decimal("200.00"),
        currency="USD",
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("300.00"),
                allowed_amount=Decimal("200.00"),
                paid_amount=Decimal("100.00"),
                currency="USD",
            ),
            LineFinancialInput(
                line_number=2,
                billed_amount=Decimal("200.00"),
                allowed_amount=Decimal("150.00"),
                paid_amount=Decimal("100.00"),
                currency="USD",
            ),
        ],
    )
    result = check_claim_consistency(claim)

    assert result.is_consistent is True
    assert result.status == "PERFECT_MATCH"
    assert result.currency_consistent is True
    assert result.billed_consistency.status == "PERFECT_MATCH"
    assert result.allowed_consistency.status == "PERFECT_MATCH"
    assert result.paid_consistency.status == "PERFECT_MATCH"
    assert result.issues == []


def test_consistency_checker_rounding_variance():
    # Header billed is 100.03, sum of lines is 100.00 (delta: $0.03 <= $0.05)
    claim = ClaimFinancialInput(
        claim_id="CLM-ROUNDING",
        billed_amount=Decimal("100.03"),
        allowed_amount=Decimal("80.00"),
        paid_amount=Decimal("50.00"),
        currency="USD",
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("50.00"),
                allowed_amount=Decimal("40.00"),
                paid_amount=Decimal("25.00"),
                currency="USD",
            ),
            LineFinancialInput(
                line_number=2,
                billed_amount=Decimal("50.00"),
                allowed_amount=Decimal("40.00"),
                paid_amount=Decimal("25.00"),
                currency="USD",
            ),
        ],
    )
    result = check_claim_consistency(claim)

    assert result.is_consistent is True
    assert result.status == "ROUNDING_VARIANCE"
    assert result.billed_consistency.status == "ROUNDING_VARIANCE"
    assert result.billed_consistency.delta == Decimal("0.03")


def test_consistency_checker_material_discrepancy():
    # Header billed is 500.00, sum of lines is 450.00 (delta: $50.00 > $0.05)
    claim = ClaimFinancialInput(
        claim_id="CLM-MATERIAL",
        billed_amount=Decimal("500.00"),
        allowed_amount=Decimal("300.00"),
        paid_amount=Decimal("200.00"),
        currency="USD",
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("450.00"),
                allowed_amount=Decimal("300.00"),
                paid_amount=Decimal("200.00"),
                currency="USD",
            ),
        ],
    )
    result = check_claim_consistency(claim)

    assert result.is_consistent is False
    assert result.status == "MATERIAL_DISCREPANCY"
    assert result.billed_consistency.status == "MATERIAL_DISCREPANCY"
    assert result.billed_consistency.delta == Decimal("50.00")
    assert len(result.issues) > 0


def test_consistency_checker_currency_mismatch():
    claim = ClaimFinancialInput(
        claim_id="CLM-CURR-MISMATCH",
        billed_amount=Decimal("100.00"),
        currency="USD",
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("50.00"),
                currency="USD",
            ),
            LineFinancialInput(
                line_number=2,
                billed_amount=Decimal("50.00"),
                currency="CAD",
            ),
        ],
    )
    result = check_claim_consistency(claim)

    assert result.is_consistent is False
    assert result.currency_consistent is False
    assert result.status == "CURRENCY_MISMATCH"
    assert sorted(result.currencies_found) == ["CAD", "USD"]
    assert any("CURRENCY_MISMATCH" in issue for issue in result.issues)


def test_consistency_checker_data_incomplete_on_missing_lines():
    claim = ClaimFinancialInput(
        claim_id="CLM-INCOMPLETE",
        billed_amount=Decimal("200.00"),
        lines=[
            LineFinancialInput(line_number=1, billed_amount=Decimal("100.00")),
            LineFinancialInput(line_number=2, billed_amount=None),
        ],
    )
    result = check_claim_consistency(claim)

    assert result.is_consistent is False
    assert result.status == "DATA_INCOMPLETE"
    assert result.billed_consistency.status == "DATA_INCOMPLETE"

