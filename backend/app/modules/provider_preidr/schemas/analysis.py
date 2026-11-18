from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class LineFinancialInput(BaseModel):
    """Input representation of a claim service line for financial analysis."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    service_code: str | None = None
    service_date: date | None = None
    units: Decimal | None = None


class LineFinancialAnalysis(BaseModel):
    """Calculated financial metrics for a single service line."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    disallowed_amount: Decimal | None = None
    disputed_amount: Decimal | None = None
    payment_ratio_billed: Decimal | None = None
    payment_ratio_allowed: Decimal | None = None
    warnings: list[str] = Field(default_factory=list)


class ClaimFinancialInput(BaseModel):
    """Input representation of a claim for financial analysis."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1)
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    lines: list[LineFinancialInput] = Field(default_factory=list)


DataCompletenessStatus = Literal[
    "COMPLETE",
    "PARTIAL_DATA",
    "MISSING_PAYMENT_DATA",
    "UNBILLED",
    "NO_LINES",
]

AggregateStatus = Literal["COMPLETE", "PARTIAL", "UNAVAILABLE"]
AmountSource = Literal["HEADER", "DERIVED_FROM_LINES", "UNAVAILABLE"]


class LineAggregateSummary(BaseModel):
    """Explicit aggregate container for a line-level financial dimension."""

    model_config = ConfigDict(extra="forbid")

    amount: Decimal | None = None
    status: AggregateStatus
    lines_with_values: int = Field(ge=0)
    total_lines: int = Field(ge=0)


class ClaimFinancialAnalysis(BaseModel):
    """Aggregated financial calculations and completeness status for a claim."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    currency: str | None = None

    # Header amounts
    total_billed_header: Decimal | None = None
    total_allowed_header: Decimal | None = None
    total_paid_header: Decimal | None = None

    # Line aggregates (populated ONLY when complete across all lines; None if partial or unavailable)
    total_billed_lines: Decimal | None = None
    total_allowed_lines: Decimal | None = None
    total_paid_lines: Decimal | None = None

    # Detailed line aggregate summaries (clearly distinguishing complete, partial, and unavailable aggregates)
    line_billed_aggregate: LineAggregateSummary
    line_allowed_aggregate: LineAggregateSummary
    line_paid_aggregate: LineAggregateSummary

    # Effective amounts used for claim-level ratios and calculations, with explicit provenance
    billed_amount_effective: Decimal | None = None
    billed_amount_source: AmountSource = "UNAVAILABLE"
    allowed_amount_effective: Decimal | None = None
    allowed_amount_source: AmountSource = "UNAVAILABLE"
    paid_amount_effective: Decimal | None = None
    paid_amount_source: AmountSource = "UNAVAILABLE"

    total_disallowed_calculated: Decimal | None = None
    total_disputed_calculated: Decimal | None = None
    billed_minus_allowed: Decimal | None = None
    allowed_minus_paid: Decimal | None = None
    billed_minus_paid: Decimal | None = None
    payment_ratio_billed: Decimal | None = None
    payment_ratio_allowed: Decimal | None = None
    data_completeness: DataCompletenessStatus
    lines: list[LineFinancialAnalysis] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


ConsistencyStatus = Literal[
    "PERFECT_MATCH",
    "ROUNDING_VARIANCE",
    "MATERIAL_DISCREPANCY",
    "CURRENCY_MISMATCH",
    "DATA_INCOMPLETE",
]


class ConsistencyDiscrepancy(BaseModel):
    """Consistency audit for a specific financial dimension."""

    model_config = ConfigDict(extra="forbid")

    field: str
    header_value: Decimal | None = None
    lines_sum: Decimal | None = None
    delta: Decimal | None = None
    status: ConsistencyStatus
    description: str


class ClaimConsistencyResult(BaseModel):
    """Complete header vs service-line consistency audit outcome."""

    model_config = ConfigDict(extra="forbid")

    is_consistent: bool
    status: ConsistencyStatus
    currency_consistent: bool
    currencies_found: list[str] = Field(default_factory=list)
    billed_consistency: ConsistencyDiscrepancy | None = None
    allowed_consistency: ConsistencyDiscrepancy | None = None
    paid_consistency: ConsistencyDiscrepancy | None = None
    issues: list[str] = Field(default_factory=list)


class ClaimAdjustmentItem(BaseModel):
    """A claim-level remittance adjustment item (e.g. CARC from 835)."""

    model_config = ConfigDict(extra="forbid")

    group_code: str = Field(min_length=1, max_length=10)
    reason_code: str = Field(min_length=1, max_length=10)
    adjustment_amount: Decimal
    source_system: str | None = None
    source_reference: str | None = None


class CARCGroupSummary(BaseModel):
    """Summary of claim adjustments grouped by CARC Group Code."""

    model_config = ConfigDict(extra="forbid")

    group_code: str
    group_name: str
    total_amount: Decimal
    adjustment_count: int
    reason_codes: list[str] = Field(default_factory=list)


RemittanceStatus = Literal[
    "BALANCED",
    "ROUNDING_VARIANCE",
    "UNRECONCILED_GAP",
    "MISSING_REMITTANCE",
    "MISSING_CLAIM_TOTALS",
]


class RemittanceReconciliationResult(BaseModel):
    """Outcome of comparing claim-record adjustments against net reduction."""

    model_config = ConfigDict(extra="forbid")

    evidence_category: Literal["CLAIM_RECORD_ADJUSTMENTS"] = "CLAIM_RECORD_ADJUSTMENTS"
    claim_id: str
    billed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    net_reduction: Decimal | None = None
    total_adjustments: Decimal | None = None
    unreconciled_delta: Decimal | None = None
    status: RemittanceStatus
    is_reconciled: bool
    carc_group_breakdown: list[CARCGroupSummary] = Field(default_factory=list)
    top_reason_codes: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    adjustment_entries: list[ClaimAdjustmentItem] = Field(default_factory=list)

