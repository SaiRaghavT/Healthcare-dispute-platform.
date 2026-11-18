from decimal import Decimal, ROUND_HALF_UP

from backend.app.modules.provider_preidr.schemas.analysis import (
    AmountSource,
    ClaimFinancialAnalysis,
    ClaimFinancialInput,
    DataCompletenessStatus,
    LineAggregateSummary,
    LineFinancialAnalysis,
    LineFinancialInput,
)

TWO_PLACES = Decimal("0.01")
FOUR_PLACES = Decimal("0.0001")


def _quantize_currency(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _quantize_ratio(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)


def calculate_line_financials(line: LineFinancialInput) -> LineFinancialAnalysis:
    """
    Perform deterministic financial calculations for a single claim service line.

    Formulas:
      - disallowed_amount = billed_amount - allowed_amount
      - disputed_amount = max(0, billed_amount - paid_amount)
      - payment_ratio_billed = paid_amount / billed_amount
      - payment_ratio_allowed = paid_amount / allowed_amount
    """
    warnings: list[str] = []

    billed = _quantize_currency(line.billed_amount)
    allowed = _quantize_currency(line.allowed_amount)
    paid = _quantize_currency(line.paid_amount)

    # 1. Disallowed Amount
    disallowed: Decimal | None = None
    if billed is not None and allowed is not None:
        disallowed = (billed - allowed).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if disallowed < Decimal("0.00"):
            warnings.append(
                f"NEGATIVE_DISALLOWED: Line {line.line_number}: Allowed amount ({allowed}) exceeds "
                f"billed amount ({billed}); disallowed amount is negative ({disallowed})"
            )

    # 2. Disputed Amount (Provider underpayment exposure on line)
    disputed: Decimal | None = None
    if billed is not None and paid is not None:
        raw_disputed = (billed - paid).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if raw_disputed < Decimal("0.00"):
            warnings.append(
                f"OVERPAYMENT: Line {line.line_number}: Paid amount ({paid}) exceeds "
                f"billed amount ({billed}); net exposure is zero"
            )
            disputed = Decimal("0.00")
        else:
            disputed = raw_disputed

    # 3. Payment Ratio (Billed)
    ratio_billed: Decimal | None = None
    if paid is not None and billed is not None:
        if billed == Decimal("0.00"):
            warnings.append(
                f"Line {line.line_number}: Cannot calculate payment ratio on zero billed amount"
            )
        else:
            ratio_billed = (paid / billed).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)

    # 4. Payment Ratio (Allowed)
    ratio_allowed: Decimal | None = None
    if paid is not None and allowed is not None:
        if allowed == Decimal("0.00"):
            warnings.append(
                f"Line {line.line_number}: Cannot calculate payment ratio on zero allowed amount"
            )
        else:
            ratio_allowed = (paid / allowed).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)

    return LineFinancialAnalysis(
        line_number=line.line_number,
        billed_amount=billed,
        allowed_amount=allowed,
        paid_amount=paid,
        currency=line.currency,
        disallowed_amount=disallowed,
        disputed_amount=disputed,
        payment_ratio_billed=ratio_billed,
        payment_ratio_allowed=ratio_allowed,
        warnings=warnings,
    )


def calculate_claim_financials(claim: ClaimFinancialInput) -> ClaimFinancialAnalysis:
    """
    Perform deterministic financial calculations and aggregation across all service lines.

    Never silently coerces None to zero and never aggregates amounts across differing currencies.
    Tracks data completeness explicitly.
    """
    claim_warnings: list[str] = []
    line_analyses: list[LineFinancialAnalysis] = [
        calculate_line_financials(line) for line in claim.lines
    ]

    distinct_currencies: set[str] = set()
    if claim.currency and claim.currency.strip():
        distinct_currencies.add(claim.currency.strip().upper())
    for line in claim.lines:
        if line.currency and line.currency.strip():
            distinct_currencies.add(line.currency.strip().upper())
    has_currency_conflict = len(distinct_currencies) > 1
    if has_currency_conflict:
        claim_warnings.append(
            f"CURRENCY_MISMATCH: Multiple distinct currencies detected ({', '.join(sorted(distinct_currencies))}); "
            "claim-level amounts are not aggregated across differing currencies."
        )

    header_billed = _quantize_currency(claim.billed_amount)
    header_allowed = _quantize_currency(claim.allowed_amount)
    header_paid = _quantize_currency(claim.paid_amount)

    # -------------------------------------------------------------------------
    # Line Totals Aggregation (Complete vs Partial vs Unavailable)
    # -------------------------------------------------------------------------
    def compute_line_aggregate(field_name: str) -> LineAggregateSummary:
        total_lines = len(line_analyses)
        if total_lines == 0:
            return LineAggregateSummary(
                amount=None,
                status="UNAVAILABLE",
                lines_with_values=0,
                total_lines=0,
            )
        values = [getattr(line, field_name) for line in line_analyses]
        non_null = [v for v in values if v is not None]
        lines_with_values = len(non_null)

        if has_currency_conflict or lines_with_values == 0:
            return LineAggregateSummary(
                amount=None,
                status="UNAVAILABLE",
                lines_with_values=lines_with_values,
                total_lines=total_lines,
            )
        elif lines_with_values < total_lines:
            partial_sum = sum(non_null).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            claim_warnings.append(
                f"Partial line {field_name}: {lines_with_values}/{total_lines} lines "
                f"contain values ({partial_sum}); incomplete line aggregate cannot be used as a complete total."
            )
            return LineAggregateSummary(
                amount=partial_sum,
                status="PARTIAL",
                lines_with_values=lines_with_values,
                total_lines=total_lines,
            )
        else:
            complete_sum = sum(non_null).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            return LineAggregateSummary(
                amount=complete_sum,
                status="COMPLETE",
                lines_with_values=lines_with_values,
                total_lines=total_lines,
            )

    billed_agg = compute_line_aggregate("billed_amount")
    allowed_agg = compute_line_aggregate("allowed_amount")
    paid_agg = compute_line_aggregate("paid_amount")

    # total_*_lines is strictly populated ONLY when status is COMPLETE!
    total_billed_lines = billed_agg.amount if billed_agg.status == "COMPLETE" else None
    total_allowed_lines = allowed_agg.amount if allowed_agg.status == "COMPLETE" else None
    total_paid_lines = paid_agg.amount if paid_agg.status == "COMPLETE" else None

    # -------------------------------------------------------------------------
    # Target Amounts for Claim-level Ratios & Derived Source Tracking
    # -------------------------------------------------------------------------
    # Billed Amount & Source
    if has_currency_conflict:
        effective_billed = None
        billed_source: AmountSource = "UNAVAILABLE"
    elif header_billed is not None:
        effective_billed = header_billed
        billed_source: AmountSource = "HEADER"
    elif billed_agg.status == "COMPLETE":
        effective_billed = billed_agg.amount
        billed_source = "DERIVED_FROM_LINES"
    else:
        effective_billed = None
        billed_source = "UNAVAILABLE"
        if billed_agg.status == "PARTIAL":
            claim_warnings.append(
                "Header billed_amount is missing and line billed_amount is incomplete; "
                "claim-level billed amount remains UNAVAILABLE to avoid misleading totals."
            )

    # Allowed Amount & Source
    if has_currency_conflict:
        effective_allowed = None
        allowed_source: AmountSource = "UNAVAILABLE"
    elif header_allowed is not None:
        effective_allowed = header_allowed
        allowed_source = "HEADER"
    elif allowed_agg.status == "COMPLETE":
        effective_allowed = allowed_agg.amount
        allowed_source = "DERIVED_FROM_LINES"
    else:
        effective_allowed = None
        allowed_source = "UNAVAILABLE"
        if allowed_agg.status == "PARTIAL":
            claim_warnings.append(
                "Header allowed_amount is missing and line allowed_amount is incomplete; "
                "claim-level allowed amount remains UNAVAILABLE to avoid misleading totals."
            )

    # Paid Amount & Source
    if has_currency_conflict:
        effective_paid = None
        paid_source: AmountSource = "UNAVAILABLE"
    elif header_paid is not None:
        effective_paid = header_paid
        paid_source: AmountSource = "HEADER"
    elif paid_agg.status == "COMPLETE":
        effective_paid = paid_agg.amount
        paid_source = "DERIVED_FROM_LINES"
    else:
        effective_paid = None
        paid_source = "UNAVAILABLE"
        if paid_agg.status == "PARTIAL":
            claim_warnings.append(
                "Header paid_amount is missing and line paid_amount is incomplete; "
                "claim-level paid amount remains UNAVAILABLE to avoid misleading totals."
            )

    # -------------------------------------------------------------------------
    # Total Disallowed & Disputed Calculations
    # -------------------------------------------------------------------------
    total_disallowed: Decimal | None = None
    if effective_billed is not None and effective_allowed is not None:
        total_disallowed = (effective_billed - effective_allowed).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        if total_disallowed < Decimal("0.00"):
            claim_warnings.append(
                f"Claim-level: Allowed amount ({effective_allowed}) exceeds "
                f"billed amount ({effective_billed})"
            )

    total_disputed: Decimal | None = None
    if effective_billed is not None and effective_paid is not None:
        raw_disputed = (effective_billed - effective_paid).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        if raw_disputed < Decimal("0.00"):
            claim_warnings.append(
                f"Claim-level: Paid amount ({effective_paid}) exceeds "
                f"billed amount ({effective_billed}); net exposure is zero"
            )
            total_disputed = Decimal("0.00")
        else:
            total_disputed = raw_disputed

    # -------------------------------------------------------------------------
    # Claim-level Payment Ratios
    # -------------------------------------------------------------------------
    payment_ratio_billed: Decimal | None = None
    if effective_paid is not None and effective_billed is not None:
        if effective_billed == Decimal("0.00"):
            claim_warnings.append(
                "Claim-level: Cannot calculate payment ratio on zero billed amount"
            )
        else:
            payment_ratio_billed = (effective_paid / effective_billed).quantize(
                FOUR_PLACES, rounding=ROUND_HALF_UP
            )

    payment_ratio_allowed: Decimal | None = None
    if effective_paid is not None and effective_allowed is not None:
        if effective_allowed == Decimal("0.00"):
            claim_warnings.append(
                "Claim-level: Cannot calculate payment ratio on zero allowed amount"
            )
        else:
            payment_ratio_allowed = (effective_paid / effective_allowed).quantize(
                FOUR_PLACES, rounding=ROUND_HALF_UP
            )

    # -------------------------------------------------------------------------
    # Data Completeness Determination
    # -------------------------------------------------------------------------
    completeness: DataCompletenessStatus
    if not claim.lines:
        completeness = "NO_LINES"
    elif effective_billed is None:
        completeness = "UNBILLED"
    elif effective_paid is None:
        completeness = "MISSING_PAYMENT_DATA"
    elif effective_allowed is None or any(
        line.billed_amount is None or line.paid_amount is None for line in line_analyses
    ):
        completeness = "PARTIAL_DATA"
    else:
        completeness = "COMPLETE"

    return ClaimFinancialAnalysis(
        claim_id=claim.claim_id,
        currency=None if has_currency_conflict else claim.currency,
        total_billed_header=header_billed,
        total_allowed_header=header_allowed,
        total_paid_header=header_paid,
        total_billed_lines=total_billed_lines,
        total_allowed_lines=total_allowed_lines,
        total_paid_lines=total_paid_lines,
        line_billed_aggregate=billed_agg,
        line_allowed_aggregate=allowed_agg,
        line_paid_aggregate=paid_agg,
        billed_amount_effective=effective_billed,
        billed_amount_source=billed_source,
        allowed_amount_effective=effective_allowed,
        allowed_amount_source=allowed_source,
        paid_amount_effective=effective_paid,
        paid_amount_source=paid_source,
        total_disallowed_calculated=total_disallowed,
        total_disputed_calculated=total_disputed,
        billed_minus_allowed=(
            (effective_billed - effective_allowed).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            if effective_billed is not None and effective_allowed is not None
            else None
        ),
        allowed_minus_paid=(
            (effective_allowed - effective_paid).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            if effective_allowed is not None and effective_paid is not None
            else None
        ),
        billed_minus_paid=(
            (effective_billed - effective_paid).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            if effective_billed is not None and effective_paid is not None
            else None
        ),
        payment_ratio_billed=payment_ratio_billed,
        payment_ratio_allowed=payment_ratio_allowed,
        data_completeness=completeness,
        lines=line_analyses,
        warnings=claim_warnings,
    )
