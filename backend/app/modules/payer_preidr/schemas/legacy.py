import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class DisputeCreate(BaseModel):
    claim_number: str = Field(min_length=1, max_length=50)
    provider: str = Field(min_length=1, max_length=180)
    payer: str = Field(default="Northstar Health Plan", max_length=180)
    service_date: date
    billed_amount: Decimal = Field(ge=0)
    paid_amount: Decimal = Field(ge=0)
    disputed_amount: Decimal = Field(ge=0)
    qpa: Decimal | None = Field(default=None, ge=0)
    source_system: str = "pre-idr-payer"


class DisputeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    reference: str
    claim_number: str
    provider: str
    payer: str
    service_date: date
    billed_amount: Decimal
    paid_amount: Decimal
    disputed_amount: Decimal
    qpa: Decimal | None
    status: str
    eligibility_status: str
    priority: str
    analyst: str
    deadline: date | None
    source_system: str
    external_crm_case_id: str | None
    demo_data: bool
    created_at: datetime


class Page(BaseModel):
    items: list[DisputeOut]
    total: int
    page: int
    page_size: int
