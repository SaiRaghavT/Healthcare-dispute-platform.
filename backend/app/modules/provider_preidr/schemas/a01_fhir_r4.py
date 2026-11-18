"""Versioned A01 source models. These do not represent payer adjudication."""
from datetime import date, datetime
from typing import Any, Literal, Annotated
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

PositiveSequence = Annotated[int, Field(strict=True, ge=1, le=2147483647)]


def validate_period(value):
    """Validate source dateTime bounds without inventing missing precision."""
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import parse_created
    if not isinstance(value, dict) or not any(key in value for key in ("start", "end")):
        raise ValueError("A supported Period requires a start or end bound")
    bounds = []
    for key in ("start", "end"):
        bound = value.get(key)
        if key in value and not isinstance(bound, str):
            raise ValueError("Period bounds must be FHIR dateTime strings")
        bounds.append(parse_created(bound))
    start, end = bounds
    if start[2] and end[2]:
        if start[2] > end[2]:
            raise ValueError("Period start is after end")
    elif start[1] and end[1] and start[1] > end[1]:
        raise ValueError("Period start is after end")
    elif value.get("start") and value.get("end"):
        # Compare only precision shared by both bounds; no day is fabricated.
        shared = min(len(value["start"].split("T")[0]), len(value["end"].split("T")[0]))
        if value["start"][:shared] > value["end"][:shared]:
            raise ValueError("Period start is after end")
    return value


class SourceModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class NormalizedIdentifier(SourceModel):
    system: str | None = None
    value: str | None = None
    use: str | None = None


class NormalizedCoding(SourceModel):
    system: str | None = None
    version: str | None = None
    code: str | None = None
    display: str | None = None
    user_selected: bool | None = Field(default=None, alias="userSelected")


class NormalizedConcept(SourceModel):
    coding: list[NormalizedCoding] = Field(default_factory=list)
    text: str | None = None
    selected: NormalizedCoding | None = None
    selection_status: Literal["SELECTED", "UNSELECTED", "AMBIGUOUS"] = "UNSELECTED"


class NormalizedReference(SourceModel):
    reference: str | None = None
    type: str | None = None
    identifier: dict[str, Any] | None = None


class NormalizedDiagnosis(SourceModel):
    sequence: PositiveSequence
    diagnosis_codeable_concept: dict[str, Any] | None = Field(default=None, alias="diagnosisCodeableConcept")
    diagnosis_reference: NormalizedReference | None = Field(default=None, alias="diagnosisReference")
    type: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def one_choice(self):
        if (self.diagnosis_codeable_concept is None) == (self.diagnosis_reference is None):
            raise ValueError("Exactly one diagnosisCodeableConcept or diagnosisReference is required")
        return self


class NormalizedInsurance(SourceModel):
    sequence: PositiveSequence
    focal: StrictBool
    coverage: NormalizedReference


class NormalizedSupportingInfo(SourceModel):
    sequence: PositiveSequence
    category: dict[str, Any]

    @model_validator(mode="after")
    def choices(self):
        supplied = self.model_extra or {}
        for prefix in ("value", "timing"):
            if sum(key.startswith(prefix) for key in supplied) > 1:
                raise ValueError(f"Only one supportingInfo {prefix} choice is permitted")
        if "timingPeriod" in supplied:
            validate_period(supplied["timingPeriod"])
        return self


class SourceProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str = "a01-r4-v1"
    mapper_version: str = "a01-r4-v1"
    policy_version: str = "a01-r4-v1"
    import_profile: str = "legacy-compatible"
    source_system: str = ""
    resource_id: str = ""
    resource_version: str | None = None
    last_updated: str | None = None
    declared_fhir_release: str | None = None
    original_request_sha256: str | None = None
    received_at: datetime | None = None


class A01R4Fields(BaseModel):
    """Additive fields shared by internal and public canonical representations."""
    identifiers: list[NormalizedIdentifier] = Field(default_factory=list)
    selected_business_identifier: NormalizedIdentifier | None = None
    identifier_selection_status: Literal["SELECTED", "UNSELECTED", "AMBIGUOUS"] = "UNSELECTED"
    identifier_selection_reason: str = "No configured identifier namespace"
    type_concept: NormalizedConcept | None = None
    claim_use: str | None = None
    priority: NormalizedConcept | None = None
    created_value: str | None = None
    created_precision: Literal["year", "month", "day", "timestamp"] | None = None
    created_at: datetime | None = None
    diagnoses: list[NormalizedDiagnosis] = Field(default_factory=list)
    insurance: list[NormalizedInsurance] = Field(default_factory=list)
    supporting_info: list[NormalizedSupportingInfo] = Field(default_factory=list)
    provenance: SourceProvenance = Field(default_factory=SourceProvenance)
    source_references: dict[str, NormalizedReference] = Field(default_factory=dict)
    normalization_issues: list[dict[str, str]] = Field(default_factory=list)
