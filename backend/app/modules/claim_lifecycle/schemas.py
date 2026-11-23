from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ClaimLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: str = Field(min_length=1, max_length=40)
    procedure_code: str = Field(min_length=1, max_length=16)
    units: Decimal = Field(gt=0, le=Decimal("99999"))
    billed_amount: Decimal = Field(ge=0, le=Decimal("9999999999.99"))
    diagnosis_codes: list[str] = Field(default_factory=list, max_length=20)


class ClaimSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_number: str = Field(min_length=1, max_length=64)
    provider_name: str = Field(min_length=1, max_length=256)
    provider_npi: str = Field(pattern=r"^\d{10}$")
    member_id: str = Field(min_length=1, max_length=128)
    service_date: date
    claim_type: Literal["PROFESSIONAL", "INSTITUTIONAL", "OTHER"]
    lines: list[ClaimLineInput] = Field(min_length=1, max_length=200)


class LineAdjudication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: str = Field(min_length=1, max_length=40)
    covered: bool
    allowed_amount: Decimal = Field(ge=0, le=Decimal("9999999999.99"))
    member_responsibility: Decimal = Field(ge=0, le=Decimal("9999999999.99"))
    denial_code: str | None = Field(default=None, max_length=8)


class AdjudicationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decisions: list[LineAdjudication] = Field(min_length=1, max_length=200)
    reviewer_note: str | None = Field(default=None, max_length=2000)


class ClaimLifecycleState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_id: UUID
    organization_id: UUID
    claim: dict
    agent_status: dict[str, Literal["PENDING", "COMPLETED", "FAILED"]]
    current_stage: str
    errors: list[dict] = Field(default_factory=list)
    adjudication_input: dict | None = None
    adjudication_result: dict | None = None
    payment_result: dict | None = None
    remittance_result: dict | None = None
