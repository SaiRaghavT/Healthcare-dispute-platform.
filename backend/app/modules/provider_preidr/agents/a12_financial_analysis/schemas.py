from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def reject_float(value: object) -> object:
    if isinstance(value, (float, bool)):
        raise ValueError("Use a decimal string or integer for financial inputs.")
    return value


Cost = Annotated[Decimal, BeforeValidator(reject_float), Field(ge=0, max_digits=18, decimal_places=2)]
Fraction = Annotated[Decimal, BeforeValidator(reject_float), Field(ge=0, le=1, decimal_places=8)]


class FinancialInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ClaimFinancialReference(FinancialInput):
    claim_id: UUID
    analysis_id: UUID
    analysis_version: int = Field(ge=1)
    source_snapshot_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    assessment_id: UUID
    assessment_version: int = Field(ge=1)


class FinancialConsolidationRequest(FinancialInput):
    claims: tuple[ClaimFinancialReference, ...] = Field(min_length=1, max_length=100)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    administrative_fees: Cost
    arbitration_costs: Cost
    recovery_fractions: dict[str, Fraction] = Field(min_length=1, max_length=20)


class UnderpaymentLine(FinancialInput):
    line_number: int
    finding_id: UUID
    benchmark_id: UUID
    benchmark_version: int
    potential_underpayment: Decimal


class ClaimFinancials(FinancialInput):
    reference: ClaimFinancialReference
    billed: Decimal
    allowed: Decimal
    paid: Decimal
    potential_underpayment: Decimal
    underpayment_lines: tuple[UnderpaymentLine, ...]


class RecoveryScenario(FinancialInput):
    recovery_fraction: Decimal
    gross_projected_recovery: Decimal
    net_projected_recovery: Decimal


class FinancialConsolidationResult(FinancialInput):
    organization_id: UUID
    currency: str
    claims: tuple[ClaimFinancials, ...]
    total_billed_exposure: Decimal
    total_allowed: Decimal
    total_paid: Decimal
    total_underpayment_exposure: Decimal
    administrative_fees: Decimal
    arbitration_costs: Decimal
    net_projected_recovery: Decimal
    scenario_projections: dict[str, RecoveryScenario]


class FinancialConsolidationRevisionRequest(FinancialConsolidationRequest):
    expected_version: int = Field(ge=1)


class SavedFinancialConsolidation(FinancialInput):
    schema_version: Literal["1.0"] = "1.0"
    consolidation_id: UUID
    version: int
    created_by: UUID
    created_at: datetime
    result: FinancialConsolidationResult


class FinancialFreshnessIssue(FinancialInput):
    claim_id: UUID
    code: Literal["UPSTREAM_RESULT_CHANGED", "BENCHMARK_UNAVAILABLE"]
    detail: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None


class FinancialConsolidationFreshness(FinancialInput):
    consolidation_id: UUID
    version: int
    checked_at: datetime
    status: Literal["CURRENT", "STALE"]
    issues: tuple[FinancialFreshnessIssue, ...]
