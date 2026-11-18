from decimal import Decimal, ROUND_HALF_UP

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimConsistencyResult,
    ClaimFinancialInput,
    ConsistencyDiscrepancy,
    ConsistencyStatus,
)

TWO_PLACES = Decimal("0.01")
ROUNDING_TOLERANCE = Decimal("0.05")


def _quantize_currency(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _evaluate_discrepancy(
    field_name: str,
    header_val: Decimal | None,
    line_values: list[Decimal | None],
) -> ConsistencyDiscrepancy:
    """Compare a header amount against the sum of line items."""
    header_quantized = _quantize_currency(header_val)

    if not line_values:
        return ConsistencyDiscrepancy(
            field=field_name,
            header_value=header_quantized,
            lines_sum=None,
            delta=None,
            status="DATA_INCOMPLETE",
            description=f"No service lines provided to reconcile header {field_name}.",
        )

    has_missing_lines = any(v is None for v in line_values)
    present_values = [v for v in line_values if v is not None]

    if header_quantized is None:
        lines_sum = (
            sum(present_values).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            if present_values
            else None
        )
        return ConsistencyDiscrepancy(
            field=field_name,
            header_value=None,
            lines_sum=lines_sum,
            delta=None,
            status="DATA_INCOMPLETE",
            description=f"Header {field_name} is missing; cannot perform consistency reconciliation.",
        )

    if has_missing_lines or not present_values:
        lines_sum = (
            sum(present_values).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            if present_values
            else None
        )
        return ConsistencyDiscrepancy(
            field=field_name,
            header_value=header_quantized,
            lines_sum=lines_sum,
            delta=None,
            status="DATA_INCOMPLETE",
            description=(
                f"One or more service lines are missing {field_name}; "
                f"full aggregation cannot be verified without silent zero assumption."
            ),
        )

    lines_sum = sum(present_values).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    delta = (header_quantized - lines_sum).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    abs_delta = abs(delta)

    status: ConsistencyStatus
    if abs_delta == Decimal("0.00"):
        status = "PERFECT_MATCH"
        desc = f"Header {field_name} matches sum of service lines exactly (${header_quantized})."
    elif abs_delta <= ROUNDING_TOLERANCE:
        status = "ROUNDING_VARIANCE"
        desc = (
            f"Header {field_name} (${header_quantized}) differs from line sum (${lines_sum}) "
            f"by ${abs_delta}, within acceptable rounding tolerance of ${ROUNDING_TOLERANCE}."
        )
    else:
        status = "MATERIAL_DISCREPANCY"
        desc = (
            f"Material discrepancy on {field_name}: header is ${header_quantized} "
            f"but sum of lines is ${lines_sum} (delta: ${delta})."
        )

    return ConsistencyDiscrepancy(
        field=field_name,
        header_value=header_quantized,
        lines_sum=lines_sum,
        delta=delta,
        status=status,
        description=desc,
    )


def check_claim_consistency(claim: ClaimFinancialInput) -> ClaimConsistencyResult:
    """
    Validate currency homogeneity and reconcile claim-level vs line-level financial amounts.

    Thresholds:
      - delta == 0.00 -> PERFECT_MATCH
      - 0.00 < delta <= 0.05 -> ROUNDING_VARIANCE
      - delta > 0.05 -> MATERIAL_DISCREPANCY
    """
    issues: list[str] = []

    # -------------------------------------------------------------------------
    # 1. Currency Consistency Check
    # -------------------------------------------------------------------------
    currencies = set()
    if claim.currency and claim.currency.strip():
        currencies.add(claim.currency.strip().upper())

    for line in claim.lines:
        if line.currency and line.currency.strip():
            currencies.add(line.currency.strip().upper())

    currencies_list = sorted(list(currencies))
    currency_consistent = len(currencies_list) <= 1

    if not currency_consistent:
        issues.append(
            f"CURRENCY_MISMATCH: Multiple currencies detected across claim and lines: {currencies_list}"
        )

    # -------------------------------------------------------------------------
    # 2. Aggregation Reconciliations
    # -------------------------------------------------------------------------
    billed_disc = _evaluate_discrepancy(
        "billed_amount",
        claim.billed_amount,
        [l.billed_amount for l in claim.lines],
    )
    if billed_disc.status in ("MATERIAL_DISCREPANCY", "DATA_INCOMPLETE"):
        issues.append(billed_disc.description)

    allowed_disc = _evaluate_discrepancy(
        "allowed_amount",
        claim.allowed_amount,
        [l.allowed_amount for l in claim.lines],
    )
    if allowed_disc.status in ("MATERIAL_DISCREPANCY", "DATA_INCOMPLETE"):
        issues.append(allowed_disc.description)

    paid_disc = _evaluate_discrepancy(
        "paid_amount",
        claim.paid_amount,
        [l.paid_amount for l in claim.lines],
    )
    if paid_disc.status in ("MATERIAL_DISCREPANCY", "DATA_INCOMPLETE"):
        issues.append(paid_disc.description)

    # -------------------------------------------------------------------------
    # 3. Overall Consistency Status
    # -------------------------------------------------------------------------
    all_statuses = [billed_disc.status, allowed_disc.status, paid_disc.status]

    overall_status: ConsistencyStatus
    if not currency_consistent:
        overall_status = "CURRENCY_MISMATCH"
    elif "MATERIAL_DISCREPANCY" in all_statuses:
        overall_status = "MATERIAL_DISCREPANCY"
    elif "DATA_INCOMPLETE" in all_statuses:
        overall_status = "DATA_INCOMPLETE"
    elif "ROUNDING_VARIANCE" in all_statuses:
        overall_status = "ROUNDING_VARIANCE"
    else:
        overall_status = "PERFECT_MATCH"

    is_consistent = (
        currency_consistent
        and overall_status in ("PERFECT_MATCH", "ROUNDING_VARIANCE")
    )

    return ClaimConsistencyResult(
        is_consistent=is_consistent,
        status=overall_status,
        currency_consistent=currency_consistent,
        currencies_found=currencies_list,
        billed_consistency=billed_disc,
        allowed_consistency=allowed_disc,
        paid_consistency=paid_disc,
        issues=issues,
    )

