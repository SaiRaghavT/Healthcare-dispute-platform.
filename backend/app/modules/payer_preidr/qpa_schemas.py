"""Typed input and output contracts for PY-05 QPA validation."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DEFAULT_PY05_RULE_VERSION = "py05-qpa-v1"


class ClaimContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_number: str = Field(min_length=1)
    service_date: date | None = None
    billed_amount: Decimal | None = None
    currency: str | None = None

    @field_validator("claim_number")
    @classmethod
    def claim_number_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("claim_number must not be blank")
        return value

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value and value.strip() else None


class QPAObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal | None = Field(default=None, allow_inf_nan=True)
    currency: str | None = None
    source: str | None = None
    methodology: str | None = None
    methodology_version: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)

    @field_validator("source", "methodology", "methodology_version", "currency")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("evidence_refs")
    @classmethod
    def normalize_evidence_refs(cls, refs: list[str]) -> list[str]:
        normalized = [ref.strip() for ref in refs if ref.strip()]
        return list(dict.fromkeys(normalized))


class QPAValidationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: ClaimContext
    observations: list[QPAObservation] = Field(default_factory=list)


class QPAValidationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed_sources: set[str] = Field(default_factory=set)
    allowed_methodologies: set[str] = Field(default_factory=set)
    allowed_versions: set[str] = Field(default_factory=set)
    require_source: bool = True
    require_methodology: bool = True
    require_version: bool = True
    require_currency: bool = True
    require_evidence_reference: bool = False
    rule_version: str = Field(default=DEFAULT_PY05_RULE_VERSION, min_length=1, max_length=64)

    @field_validator("allowed_sources", "allowed_methodologies", "allowed_versions")
    @classmethod
    def normalize_allowlist(cls, values: set[str]) -> set[str]:
        return {value.strip() for value in values if value.strip()}

    @field_validator("rule_version")
    @classmethod
    def rule_version_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("rule_version must not be blank")
        return value


class QPAEvidenceVerificationStatus(BaseModel):
    """Evidence cannot be verified until a backend evidence lookup is integrated."""

    status: Literal["unavailable"] = "unavailable"
    message: str = "No evidence lookup interface is configured; references are not verified."


class QPAFinding(BaseModel):
    code: str
    status: Literal["fail", "unknown", "conflict"]
    message: str
    evidence_refs: list[str] = Field(default_factory=list)


class QPAValidationOutput(BaseModel):
    agent_id: Literal["PY-05"] = "PY-05"
    agent_name: Literal["QPA Validation"] = "QPA Validation"
    status: Literal["pass", "fail", "unknown", "conflict"]
    claim_number: str
    validated_qpa: Decimal | None = Field(default=None, ge=0)
    findings: list[QPAFinding] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    evidence_verification: QPAEvidenceVerificationStatus = Field(default_factory=QPAEvidenceVerificationStatus)
    human_review_required: bool = False
    rule_version: str = Field(default=DEFAULT_PY05_RULE_VERSION, min_length=1, max_length=64)
    validation_scope: Literal["data_quality_only"] = "data_quality_only"

    @field_validator("rule_version")
    @classmethod
    def normalize_output_rule_version(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("rule_version must not be blank")
        return value

    @model_validator(mode="after")
    def enforce_review_for_exceptions(self):
        if self.status != "pass" and self.validated_qpa is not None:
            raise ValueError("validated_qpa must be omitted unless status is pass")
        if self.status != "pass" or self.evidence_refs:
            self.human_review_required = True
        return self


class PY05GraphError(BaseModel):
    category: Literal["validation_error", "system_error"]
    message: str
