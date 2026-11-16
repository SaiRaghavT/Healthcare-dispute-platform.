"""Strict parsing for claim-level USD-like financial amounts."""

import re
from decimal import Decimal, InvalidOperation
import json
from collections.abc import Mapping
from typing import Any


MAX_FINANCIAL_AMOUNT = Decimal("999999999999.99")
CENT = Decimal("0.01")
_NUMBER_PATTERN = re.compile(
    r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.(?P<fraction>\d+))?\Z"
)
_FINANCIAL_JSON_KEYS = {
    "amount",
    "billedamount",
    "allowedamount",
    "paidamount",
    "adjustments",
    "memberresponsibility",
    "disputed_amount",
    "billed_amount",
    "allowed_amount",
    "paid_amount",
    "member_responsibility",
    "decimal_value",
    "difference",
    "dispute_value",
    "document_value",
}


class FinancialAmountError(ValueError):
    """Raised when an amount is malformed or exceeds the supported precision."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def decimal_json_default(value: Any) -> str:
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def json_dumps_with_decimals(value: Any, **kwargs: Any) -> str:
    return json.dumps(value, default=decimal_json_default, **kwargs)


def parse_json_with_decimals(value: str | bytes) -> Any:
    """Parse JSON fractional numbers as Decimal rather than binary floats."""
    return json.loads(value, parse_float=Decimal)


def decimal_safe_json_value(value: Any) -> Any:
    """Convert Decimal values to fixed-point strings recursively for JSON APIs."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Mapping):
        return {
            key: decimal_safe_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [decimal_safe_json_value(item) for item in value]
    return value


def restore_financial_json_values(value: Any, key: str | None = None) -> Any:
    """Restore canonical JSON strings to Decimal only in known financial fields."""
    if isinstance(value, dict):
        return {
            item_key: restore_financial_json_values(item, str(item_key))
            for item_key, item in value.items()
        }
    if isinstance(value, list):
        return [restore_financial_json_values(item) for item in value]
    normalized_key = (key or "").rsplit(".", 1)[-1].casefold()
    if (
        isinstance(value, str)
        and normalized_key in _FINANCIAL_JSON_KEYS
        and value.strip()
    ):
        try:
            amount = parse_financial_amount(value, allow_negative=True)
        except FinancialAmountError:
            return value
        return amount if amount is not None else value
    return value


def parse_financial_amount(
    value: Any,
    *,
    allow_negative: bool = False,
) -> Decimal | None:
    """Parse an amount with at most two fractional digits and NUMERIC(14,2) range.

    Strings may use correctly grouped commas, a leading USD dollar sign, a sign
    before the dollar sign, or parentheses to denote a negative value. Other
    currency symbols and exponent notation in strings are intentionally rejected.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise FinancialAmountError("INVALID_NUMBER", "Boolean values are not amounts.")

    if isinstance(value, str):
        raw = value.strip()
        special_value = raw.strip("()$ \t")
        try:
            special_decimal = Decimal(special_value)
        except InvalidOperation:
            special_decimal = None
        if special_decimal is not None and not special_decimal.is_finite():
            raise FinancialAmountError("NON_FINITE", "Amount must be finite.")
        parenthesized = raw.startswith("(") and raw.endswith(")")
        if parenthesized:
            raw = raw[1:-1].strip()
        elif "(" in raw or ")" in raw:
            raise FinancialAmountError("INVALID_NUMBER", "Unbalanced amount parentheses.")

        match = re.fullmatch(r"(?P<sign>[+-]?)[ \t]*(?P<currency>\$)?[ \t]*(?P<number>.+)", raw)
        if match is None:
            raise FinancialAmountError("INVALID_NUMBER", "Amount format is invalid.")
        if parenthesized and match.group("sign"):
            raise FinancialAmountError("INVALID_NUMBER", "Parenthesized amounts cannot include a sign.")

        number = match.group("number")
        number_match = _NUMBER_PATTERN.fullmatch(number)
        if number_match is None:
            raise FinancialAmountError(
                "INVALID_NUMBER",
                "Amount must use valid thousands separators and decimal notation.",
            )
        fraction = number_match.group("fraction") or ""
        if len(fraction) > 2:
            raise FinancialAmountError(
                "UNSUPPORTED_PRECISION",
                "Amounts may have no more than two decimal places.",
            )
        normalized = number.replace(",", "")
        if match.group("sign") == "-":
            normalized = f"-{normalized}"
        if parenthesized:
            normalized = f"-{normalized}"
    elif isinstance(value, (int, float, Decimal)):
        normalized = str(value)
    else:
        raise FinancialAmountError("INVALID_NUMBER", "Amount type is unsupported.")

    try:
        amount = Decimal(normalized)
    except (InvalidOperation, ValueError):
        raise FinancialAmountError("INVALID_NUMBER", "Amount is not numeric.") from None
    if not amount.is_finite():
        raise FinancialAmountError("NON_FINITE", "Amount must be finite.")

    decimal_places = max(0, -amount.as_tuple().exponent)
    if decimal_places > 2:
        raise FinancialAmountError(
            "UNSUPPORTED_PRECISION",
            "Amounts may have no more than two decimal places.",
        )
    if abs(amount) > MAX_FINANCIAL_AMOUNT:
        raise FinancialAmountError(
            "OUT_OF_RANGE",
            "Amount exceeds the supported NUMERIC(14,2) range.",
        )
    if amount < 0 and not allow_negative:
        raise FinancialAmountError("NEGATIVE", "Amount must be non-negative.")
    return amount.quantize(CENT)
