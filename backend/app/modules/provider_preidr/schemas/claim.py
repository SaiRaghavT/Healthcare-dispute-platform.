from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import (
    A01R4Fields, PositiveSequence, NormalizedIdentifier, NormalizedDiagnosis,
    NormalizedInsurance, NormalizedSupportingInfo, NormalizedConcept,
    validate_period,
)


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

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    sequence: PositiveSequence
    product_or_service: FHIRCodeableConcept | None = Field(
        default=None,
        alias="productOrService",
    )
    quantity: FHIRQuantity | None = None
    net: FHIRMoney | None = None
    unit_price: FHIRMoney | None = Field(default=None, alias="unitPrice")
    modifier: list[FHIRCodeableConcept] = Field(default_factory=list)
    diagnosis_sequence: list[PositiveSequence] = Field(default_factory=list, alias="diagnosisSequence")
    information_sequence: list[PositiveSequence] = Field(default_factory=list, alias="informationSequence")
    serviced_period: dict[str, Any] | None = Field(default=None, alias="servicedPeriod")
    serviced_date: date | None = Field(
        default=None,
        alias="servicedDate",
    )
    location_codeable_concept: FHIRCodeableConcept | None = Field(
        default=None,
        alias="locationCodeableConcept",
    )

    @field_validator("sequence")
    @classmethod
    def validate_sequence(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Claim item sequence must be positive")
        return value

    @model_validator(mode="after")
    def service_choice(self):
        if self.serviced_date is not None and self.serviced_period is not None:
            raise ValueError("Only one servicedDate or servicedPeriod is permitted")
        if self.serviced_period is not None:
            validate_period(self.serviced_period)
        return self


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
    created: str | None = None
    identifier: list[NormalizedIdentifier] = Field(default_factory=list)
    use: str | None = None
    priority: FHIRCodeableConcept | None = None
    diagnosis: list[NormalizedDiagnosis] = Field(default_factory=list)
    insurance: list[NormalizedInsurance] = Field(default_factory=list)
    supporting_info: list[NormalizedSupportingInfo] = Field(default_factory=list, alias="supportingInfo")

    @field_validator("created")
    @classmethod
    def valid_created(cls, value):
        from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import parse_created
        parse_created(value)
        return value

    @model_validator(mode="after")
    def sequence_links(self):
        meta = (self.model_extra or {}).get("meta")
        if meta is not None:
            if not isinstance(meta, dict) or any(not isinstance(meta[key], str) for key in ("versionId", "lastUpdated") if key in meta):
                raise ValueError("meta must contain typed resource-version metadata")
            if "versionId" in meta:
                import re
                if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", meta["versionId"]):
                    raise ValueError("meta.versionId must be a supported FHIR resource-version identifier")
        for entries in (self.diagnosis, self.insurance, self.supporting_info):
            if len({entry.sequence for entry in entries}) != len(entries):
                raise ValueError("Duplicate diagnosis, insurance or supportingInfo sequence")
        for item in self.item:
            if not set(item.diagnosis_sequence) <= {d.sequence for d in self.diagnosis}:
                raise ValueError("Dangling diagnosisSequence")
            if not set(item.information_sequence) <= {i.sequence for i in self.supporting_info}:
                raise ValueError("Dangling informationSequence")
        return self

    patient: FHIRReference | None = None
    provider: FHIRReference | None = None
    insurer: FHIRReference | None = None

    total: FHIRMoney | None = None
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
    units: Decimal | None = None
    source_net_amount: Decimal | None = None
    place_of_service: str | None = Field(default=None, max_length=20)
    place_of_service_raw: str | None = Field(default=None, max_length=80)
    place_of_service_status: Literal["VALID", "MISSING", "UNSUPPORTED", "CONFLICT"] = "MISSING"
    currency: str | None = None
    product_or_service: NormalizedConcept | None = None
    modifier_concepts: list[NormalizedConcept] = Field(default_factory=list)
    quantity_details: dict[str, Any] | None = None
    source_unit_price: Decimal | None = None
    unit_price_currency: str | None = None
    service_period: dict[str, Any] | None = None
    diagnosis_sequences: list[int] = Field(default_factory=list)
    information_sequences: list[int] = Field(default_factory=list)
    source_path: str | None = None


class NormalizedClaim(A01R4Fields):
    """
    Canonical claim representation used internally by A01.

    Values absent from the source remain None. In particular,
    FHIR Claim.created is not interpreted as date of service,
    and Claim.item.net is not inferred when absent from the source.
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
    # from FHIR Claim.created or fabricated from defaults.
    claim_received_date: date | None = None
    date_of_service: date | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None

    lines: list[NormalizedClaimLine] = Field(min_length=1)

    # Original source payload retained for provenance.
    raw_source: dict[str, Any]
