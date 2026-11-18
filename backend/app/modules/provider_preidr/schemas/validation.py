
from typing import Literal
from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ReferenceCandidate(BaseModel):
    """A database record matching an external reference identifier."""

    model_config = ConfigDict(extra="forbid")

    entity_id: UUID
    organization_type: Literal["PROVIDER", "PAYER", "ADMIN", "OTHER"] | None = None
    is_active: bool | None = None


class RelatedResourceCandidate(BaseModel):
    """Trusted resolver result, never populated from an incoming Claim."""
    model_config = ConfigDict(extra="forbid")
    entity_id: UUID
    provider_organization_id: UUID
    patient_id: UUID
    payer_organization_id: UUID | None = None
    source_system: str
    is_active: bool
    period_start: date | None = None
    period_end: date | None = None


class ReferenceDirectory(BaseModel):
    """
    Lookup results supplied by the persistence/repository layer.

    Keys are external identifiers, such as MBR-000001 or PRV-0036.
    Values contain every matching record, not just the first match.
    """

    model_config = ConfigDict(extra="forbid")

    patients: dict[str, list[ReferenceCandidate]] = Field(
        default_factory=dict
    )
    organizations: dict[str, list[ReferenceCandidate]] = Field(
        default_factory=dict
    )
    related_resources: dict[str, list[RelatedResourceCandidate]] = Field(default_factory=dict)
    # Optional trusted source base. Absolute references must match it in strict mode.
    source_base_url: str | None = None
    source_system: str | None = None
    provider_organization_id: UUID | None = None
    trusted_scope: bool = False


class ReferenceIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    field: str
    message: str


ReferenceStatus = Literal[
    "RESOLVED",
    "MISSING_REQUIRED_REFERENCES",
    "REFERENCE_NOT_FOUND",
    "REFERENCE_INACTIVE",
    "REFERENCE_AMBIGUOUS",
    "INVALID_REFERENCE",
    "MIXED_REFERENCE_ISSUES",
]

EntityReferenceState = Literal[
    "RESOLVED",
    "MISSING",
    "NOT_FOUND",
    "INACTIVE",
    "AMBIGUOUS",
    "INVALID",
]


class ResolvedClaimReferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_id: UUID | None = None
    provider_organization_id: UUID | None = None
    payer_organization_id: UUID | None = None

    reference_status: ReferenceStatus = "RESOLVED"
    patient_status: EntityReferenceState = "MISSING"
    provider_status: EntityReferenceState = "MISSING"
    payer_status: EntityReferenceState = "MISSING"

    is_valid: bool
    errors: list[ReferenceIssue] = Field(default_factory=list)
    warnings: list[ReferenceIssue] = Field(default_factory=list)


class BusinessValidationResult(BaseModel):
    """Business validation outcome for a normalized claim."""

    model_config = ConfigDict(extra="forbid")

    is_valid: bool
    errors: list[ReferenceIssue] = Field(default_factory=list)
    warnings: list[ReferenceIssue] = Field(default_factory=list)

class DuplicateCandidate(BaseModel):
    """An existing claim that may duplicate the incoming claim."""

    model_config = ConfigDict(extra="forbid")

    existing_claim_id: str
    match_type: Literal["EXACT_SOURCE_ID", "ATTRIBUTE_MATCH", "RESOURCE_REPLAY", "RESOURCE_CONFLICT", "RESOURCE_REVISION", "BUSINESS_IDENTIFIER"]
    confidence: Literal["HIGH", "MEDIUM"]
    reasons: list[str] = Field(min_length=1)


class DuplicateDetectionResult(BaseModel):
    """Duplicate detection outcome. Candidates are review flags only."""

    model_config = ConfigDict(extra="forbid")

    is_duplicate: bool
    candidates: list[DuplicateCandidate] = Field(default_factory=list)
