"""Typed data preparation contracts; no legal criteria or pathway decisions."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, field_validator, model_validator

from ...document_ingestion.qpa_extraction_schemas import DocumentReference, TextLocation
from ...qpa_schemas import QPAValidationOutput
from .schemas import EligibilityAssessmentRequest, FactAvailability


NORMALIZATION_VERSION = "py07-facts-v1"
FactKind = Literal["identifier", "text", "boolean", "date", "timestamp", "decimal", "currency", "state"]
FACT_TYPES: dict[str, FactKind] = {
    "other.dispute_id": "identifier", "other.claim_number": "identifier",
    "other.line_item_id": "identifier", "other.encounter_id": "identifier",
    "service.service_date": "date", "service.service_identifier": "identifier",
    "service.service_type": "text", "service.service_code": "identifier",
    "service.code_system": "text", "service.place_of_service": "identifier",
    "service.emergency": "boolean", "provider.provider_id": "identifier",
    "provider.npi": "identifier", "provider.tax_id": "identifier", "provider.name": "text",
    "provider.participating": "boolean", "service.facility_id": "identifier",
    "service.facility_type": "text", "service.facility_participating": "boolean",
    "plan.coverage_type": "text", "plan.funding_type": "text", "plan.plan_id": "identifier",
    "plan.coverage_start": "date", "plan.coverage_end": "date",
    "payer.payer_id": "identifier", "payer.name": "text",
    "jurisdiction.state": "state", "jurisdiction.plan_state": "state",
    "negotiation.initial_payment_amount": "decimal", "negotiation.currency": "currency",
}
# Explicit event names match PY-08 input events; no deadline calculations are copied.
EVENT_PATHS = {"service_date": "service.service_date"}
for _event in (
    "initial_payment_date", "claim_denial_date", "remittance_notice_date",
    "open_negotiation_notice_sent_date", "open_negotiation_notice_received_date",
    "open_negotiation_start_date", "open_negotiation_end_date", "negotiation_resolution_date",
    "idr_initiation_date", "idr_submission_date", "idr_determination_date",
):
    EVENT_PATHS[_event] = f"negotiation.{_event}"
for _event, _path in EVENT_PATHS.items():
    FACT_TYPES[_path] = "date"
    FACT_TYPES[_path.removesuffix("_date") + "_timestamp"] = "timestamp"


class PreparationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Identifier = StrictStr


class PreparationScope(PreparationModel):
    dispute_id: Identifier = Field(min_length=1)
    claim_number: Identifier = Field(min_length=1)
    line_item_id: Identifier | None = Field(default=None, min_length=1)

    def contains(self, observation_scope: PreparationScope) -> bool:
        """Claim-wide observations may accompany a selected line, never another line."""
        return (observation_scope.dispute_id == self.dispute_id
                and observation_scope.claim_number == self.claim_number
                and observation_scope.line_item_id in (None, self.line_item_id))


class EvidenceLink(PreparationModel):
    evidence_id: Identifier = Field(min_length=1)
    document: DocumentReference | None = None
    location: TextLocation | None = None
    verification_status: Literal["unverified"] = "unverified"

    @model_validator(mode="after")
    def location_requires_document(self):
        if self.location is not None and self.document is None:
            raise ValueError("document locations require a document reference")
        return self


class FactProvenance(PreparationModel):
    source_system: Identifier = Field(min_length=1)
    source_reference: Identifier = Field(min_length=1)
    observed_at: datetime | None = None
    effective_date: date | None = None
    evidence: list[EvidenceLink] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("observed_at")
    @classmethod
    def aware_timestamp(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("observed_at must include a timezone offset")
        return value


class FactObservation(PreparationModel):
    # Raw values deliberately stay uncoerced. The path-specific normalizer validates them.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    scope: PreparationScope
    fact_path: str
    availability: FactAvailability = FactAvailability.AVAILABLE
    raw_value: Any = None
    competing_raw_values: list[Any] = Field(default_factory=list)
    provenance: FactProvenance
    reason: str | None = None

    def fits(self, scope: PreparationScope) -> bool:
        if not scope.contains(self.scope):
            return False
        # Claim-header service facts cannot establish a selected line's service.
        if scope.line_item_id is not None and self.scope.line_item_id is None:
            return not self.fact_path.startswith("service.")
        return True

    @field_validator("fact_path")
    @classmethod
    def supported_fact(cls, value):
        if value not in FACT_TYPES:
            raise ValueError("unsupported preparation fact path")
        return value

    @model_validator(mode="after")
    def explicit_availability(self):
        if self.availability == FactAvailability.AVAILABLE and self.raw_value is None:
            raise ValueError("available observations require a raw value")
        if self.availability != FactAvailability.AVAILABLE and self.raw_value is not None:
            raise ValueError("non-available observations cannot select a single value")
        if self.availability != FactAvailability.CONFLICT and self.competing_raw_values:
            raise ValueError("only conflicting observations may contain competing values")
        return self


FactScalar = StrictStr | StrictBool | Decimal | datetime | date


class NormalizedObservation(PreparationModel):
    original: FactObservation
    value: FactScalar | None = None
    competing_values: list[FactScalar] = Field(default_factory=list)
    normalization_version: Literal["py07-facts-v1"] = NORMALIZATION_VERSION

    @field_validator("value", "competing_values", mode="before")
    @classmethod
    def restore_typed_values(cls, value, info):
        from .fact_normalizer import normalize_value
        original = info.data.get("original")
        if original is None or value is None:
            return value
        if info.field_name == "competing_values":
            return [normalize_value(original.fact_path, item) for item in value]
        return normalize_value(original.fact_path, value)

    @model_validator(mode="after")
    def typed_value(self):
        kind = FACT_TYPES[self.original.fact_path]
        expected_type = {"boolean": bool, "date": date, "timestamp": datetime, "decimal": Decimal}.get(kind, str)
        if self.original.availability == "available" and self.value is None:
            raise ValueError("available normalized observations require a value")
        if self.original.availability != "available" and self.value is not None:
            raise ValueError("non-available normalized observations cannot select a value")
        for value in ([self.value] if self.value is not None else []) + self.competing_values:
            if type(value) is not expected_type:
                raise ValueError("normalized value does not match the fact type")
            if isinstance(value, Decimal) and (not value.is_finite() or value < 0):
                raise ValueError("normalized money must be finite and nonnegative")
            if isinstance(value, datetime) and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError("normalized timestamps must be timezone-aware")
        return self


class PreparationIssue(PreparationModel):
    code: str
    message: str
    fact_path: str | None = None
    source: str | None = None


class NormalizationResult(PreparationModel):
    observations: list[NormalizedObservation] = Field(default_factory=list)
    errors: list[PreparationIssue] = Field(default_factory=list)


class ReconciledFact(PreparationModel):
    fact_path: str
    availability: FactAvailability
    value: FactScalar | None = None
    competing_values: list[FactScalar] = Field(default_factory=list)
    observations: list[NormalizedObservation] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)

    @field_validator("value", "competing_values", mode="before")
    @classmethod
    def restore_typed_values(cls, value, info):
        from .fact_normalizer import normalize_value
        path = info.data.get("fact_path")
        if path not in FACT_TYPES or value is None:
            return value
        if info.field_name == "competing_values":
            return [normalize_value(path, item) for item in value]
        return normalize_value(path, value)


class ConditionalRequirement(PreparationModel):
    trigger_fact: str
    equals: FactScalar
    required_facts: list[str] = Field(min_length=1)


class CompletenessProfile(PreparationModel):
    profile_id: Identifier = Field(default="intake", min_length=1)
    version: Identifier = Field(default="py07-intake-v1", min_length=1)
    required_facts: list[str] = Field(default_factory=lambda: [
        "other.dispute_id", "other.claim_number", "service.service_date",
    ])
    conditional: list[ConditionalRequirement] = Field(default_factory=list)
    optional_facts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def known_paths(self):
        paths = self.required_facts + self.optional_facts
        paths += [p for c in self.conditional for p in [c.trigger_fact, *c.required_facts]]
        if any(path not in FACT_TYPES for path in paths):
            raise ValueError("completeness profiles require supported fact paths")
        return self


class CompletenessReport(PreparationModel):
    profile_id: str
    profile_version: str
    status: Literal["complete", "incomplete", "conflict"]
    findings: list[PreparationIssue] = Field(default_factory=list)
    required_facts: list[str] = Field(default_factory=list)
    optional_missing: list[str] = Field(default_factory=list)
    is_eligibility_determination: Literal[False] = False


class SourceAdapterResult(PreparationModel):
    source: str
    scope: PreparationScope
    status: Literal["available", "unavailable", "not_found", "access_denied", "malformed",
                    "identity_mismatch", "scope_mismatch"] = "available"
    observations: list[FactObservation] = Field(default_factory=list)
    errors: list[PreparationIssue] = Field(default_factory=list)
    qpa_context: QPAValidationOutput | None = None
    evidence_references: list[str] = Field(default_factory=list)

    @field_validator("evidence_references")
    @classmethod
    def valid_references(cls, refs):
        if any(not ref.strip() for ref in refs):
            raise ValueError("source evidence references must be nonblank identifiers")
        return list(dict.fromkeys(ref.strip() for ref in refs))


class PreparationReport(PreparationModel):
    facts: list[ReconciledFact]
    completeness: CompletenessReport
    source_results: list[SourceAdapterResult] = Field(default_factory=list)
    errors: list[PreparationIssue] = Field(default_factory=list)
    ready_for_assessment: bool
    human_review_required: bool


class EligibilityPreparationResult(PreparationModel):
    # Invalid or mismatched sources block construction rather than silently disappearing.
    request: EligibilityAssessmentRequest | None
    report: PreparationReport
