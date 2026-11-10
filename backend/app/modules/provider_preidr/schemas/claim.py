
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FHIRReference(BaseModel):
    """FHIR reference, such as Patient/MBR-000001."""

    model_config = ConfigDict(extra="allow")

    reference: str | None = None
    display: str | None = None


class FHIRCoding(BaseModel):
    """FHIR coding for a procedure or service."""

    model_config = ConfigDict(extra="allow")

    system: str | None = None
    code: str | None = None
    display: str | None = None


class FHIRCodeableConcept(BaseModel):
    """FHIR CodeableConcept."""

    model_config = ConfigDict(extra="allow")

    coding: list[FHIRCoding] = Field(default_factory=list)
    text: str | None = None


class FHIRQuantity(BaseModel):
    """FHIR Quantity."""

    model_config = ConfigDict(extra="allow")

    value: Decimal | None = None
    unit: str | None = None
    system: str | None = None
    code: str | None = None


class FHIRMoney(BaseModel):
    """FHIR Money."""

    model_config = ConfigDict(extra="allow")

    value: Decimal | None = None
    currency: str | None = None


class FHIRClaimItem(BaseModel):
    """Relevant fields from a FHIR Claim.item."""

    model_config = ConfigDict(extra="allow")

    sequence: int
    product_or_service: FHIRCodeableConcept | None = Field(
        default=None,
        alias="productOrService",
    )
    quantity: FHIRQuantity | None = None
    net: FHIRMoney | None = None
    serviced_date: date | None = Field(
        default=None,
        alias="servicedDate",
    )

    @field_validator("sequence")
    @classmethod
    def validate_sequence(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Claim item sequence must be positive")
        return value


class FHIRClaimType(BaseModel):
    """Relevant fields from FHIR Claim.type."""

    model_config = ConfigDict(extra="allow")

    text: str | None = None
    coding: list[FHIRCoding] = Field(default_factory=list)


class FHIRClaimInput(BaseModel):
    """
    Incoming FHIR Claim resource.

    Unknown FHIR fields are preserved to avoid rejecting valid
    source information that A01 does not currently normalize.
    """

    model_config = ConfigDict(
        extra="allow",
        populate_by_name=True,
    )

    resource_type: Literal["Claim"] = Field(alias="resourceType")
    id: str = Field(min_length=1, max_length=120)
    status: str | None = None
    type: FHIRClaimType | None = None
    created: date | None = None

    patient: FHIRReference | None = None
    provider: FHIRReference | None = None
    insurer: FHIRReference | None = None

    item: list[FHIRClaimItem] = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("FHIR Claim id cannot be blank")
        return value

    @field_validator("item")
    @classmethod
    def validate_unique_sequences(
        cls,
        items: list[FHIRClaimItem],
    ) -> list[FHIRClaimItem]:
        sequences = [item.sequence for item in items]

        if len(sequences) != len(set(sequences)):
            raise ValueError("Claim item sequences must be unique")

        return items


class NormalizedClaimLine(BaseModel):
    """Normalized claim line produced by A01."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    service_code_system: str | None = None
    service_code: str | None = Field(default=None, max_length=80)
    service_description: str | None = None
    service_date: date | None = None
    units: Decimal | None = Field(default=None, gt=0)
    source_net_amount: Decimal | None = Field(default=None, ge=0)
    currency: str | None = None


class NormalizedClaim(BaseModel):
    """
    Canonical claim representation used internally by A01.

    Values absent from the source remain None. In particular,
    FHIR Claim.created is not interpreted as date of service,
    and Claim.item.net is not assumed to be billed amount.
    """

    model_config = ConfigDict(extra="forbid")

    source_system: str = Field(min_length=1, max_length=80)
    source_claim_id: str = Field(min_length=1, max_length=120)

    claim_type: str | None = Field(default=None, max_length=30)
    claim_status: str | None = Field(default=None, max_length=30)
    claim_created_date: date | None = None

    patient_reference: str | None = Field(default=None, max_length=120)
    provider_reference: str | None = None
    payer_reference: str | None = None

    # These require reliable source data; they are not inferred
    # from FHIR Claim.created or Claim.item.net.
    claim_received_date: date | None = None
    date_of_service: date | None = None
    billed_amount: Decimal | None = Field(default=None, ge=0)
    allowed_amount: Decimal | None = Field(default=None, ge=0)
    paid_amount: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)

    lines: list[NormalizedClaimLine] = Field(min_length=1)

    # Original source payload retained for provenance.
    raw_source: dict[str, Any]
