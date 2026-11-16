import unittest
from decimal import Decimal

from backend.app.modules.payer_preidr.services.financial_amount_service import (
    FinancialAmountError,
    parse_financial_amount,
)


class FinancialAmountServiceTests(unittest.TestCase):
    def test_parses_plain_and_usd_formatted_amounts(self):
        for value in ("1234", "1,234.50", "$1,234.50", "$ 1,234.50"):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_financial_amount(value),
                    Decimal("1234.50")
                    if "." in value
                    else Decimal("1234.00"),
                )

    def test_parses_parentheses_as_negative_only_when_allowed(self):
        self.assertEqual(
            parse_financial_amount("($1,234.50)", allow_negative=True),
            Decimal("-1234.50"),
        )
        with self.assertRaises(FinancialAmountError) as raised:
            parse_financial_amount("(1,234.50)")
        self.assertEqual(raised.exception.code, "NEGATIVE")

    def test_rejects_malformed_grouping_currency_and_precision(self):
        cases = (
            ("1,2.00", "INVALID_NUMBER"),
            ("12,34,567.00", "INVALID_NUMBER"),
            ("€12.00", "INVALID_NUMBER"),
            ("1.001", "UNSUPPORTED_PRECISION"),
            ("1000000000000.00", "OUT_OF_RANGE"),
        )
        for value, code in cases:
            with self.subTest(value=value):
                with self.assertRaises(FinancialAmountError) as raised:
                    parse_financial_amount(value)
                self.assertEqual(raised.exception.code, code)

    def test_missing_values_remain_unavailable_and_zero_is_valid(self):
        self.assertIsNone(parse_financial_amount(None))
        self.assertIsNone(parse_financial_amount(""))
        self.assertEqual(parse_financial_amount("0"), Decimal("0.00"))

    def test_preserves_adjacent_cents_and_maximum_numeric_precision(self):
        self.assertEqual(parse_financial_amount("100.01"), Decimal("100.01"))
        self.assertEqual(parse_financial_amount("100.02"), Decimal("100.02"))
        self.assertEqual(
            parse_financial_amount("999,999,999,999.99"),
            Decimal("999999999999.99"),
        )

    def test_rejects_non_finite_and_boolean_values(self):
        for value in ("NaN", "Infinity", "-Infinity", float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(FinancialAmountError) as raised:
                    parse_financial_amount(value)
                self.assertEqual(raised.exception.code, "NON_FINITE")
        with self.assertRaises(FinancialAmountError):
            parse_financial_amount(True)


if __name__ == "__main__":
    unittest.main()
