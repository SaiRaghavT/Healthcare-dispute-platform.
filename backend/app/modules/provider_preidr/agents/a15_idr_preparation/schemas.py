from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import ClaimFinancials


class PreparationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExhibitReference(PreparationModel):
    document_id: UUID
    document_version: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class VerifiedIdrExhibit(PreparationModel):
    reference: ExhibitReference
    size_bytes: int = Field(ge=0)


class PrepareIdrPackageRequest(PreparationModel):
    dispute_id: UUID | None = None
    consolidation_id: UUID
    consolidation_version: int = Field(ge=1)
    eligibility_determination_id: UUID
    deadline_assessment_id: UUID
    evidence_assessment_id: UUID | None = None
    exhibits: tuple[ExhibitReference, ...] = Field(default=(), max_length=50)

    @model_validator(mode="after")
    def require_one_version_per_document(self) -> "PrepareIdrPackageRequest":
        if len({exhibit.document_id for exhibit in self.exhibits}) != len(self.exhibits):
            raise ValueError("Select one exhibit version per document.")
        return self


class EvidenceReviewReference(PreparationModel):
    review_id: UUID
    requirement_code: str
    decision: Literal["SATISFIED", "MISSING", "INCOMPLETE", "UNREADABLE"]
    reviewed_by: UUID
    reviewed_at: datetime


class IdrPackageManifest(PreparationModel):
    schema_version: Literal["1.0"] = "1.0"
    organization_id: UUID
    claim_id: UUID
    dispute_id: UUID | None = None
    inputs: PrepareIdrPackageRequest
    currency: str
    claim_financials: ClaimFinancials
    batch_claims: tuple[ClaimFinancials, ...] = ()
    eligibility_rule_version: str
    deadline_rule_version: str
    filing_window_start: date
    filing_window_end: date
    filing_window_checked_on: date
    evidence_reviews: tuple[EvidenceReviewReference, ...]
    verified_exhibits: tuple[VerifiedIdrExhibit, ...]


class IdrPackageDraft(PreparationModel):
    status: Literal["DRAFT"] = "DRAFT"
    manifest: IdrPackageManifest
    unresolved_deficiencies: tuple[str, ...]


class ReviseIdrPackageRequest(PrepareIdrPackageRequest):
    expected_version: int = Field(ge=1)


class SignOffIdrPackage(PreparationModel):
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    complete_checklist_and_exhibits_reviewed: Literal[True]


class PackageSignOff(PreparationModel):
    reviewer_id: UUID
    reviewed_at: datetime
    manifest_sha256: str


class RecordIdrHandoff(PreparationModel):
    bundle_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class IdrPackageHandoff(PreparationModel):
    released_by: UUID
    released_at: datetime
    bundle_sha256: str


class SavedIdrPackage(PreparationModel):
    package_id: UUID
    version: int
    created_by: UUID
    created_at: datetime
    manifest_sha256: str
    status: Literal["DRAFT", "APPROVED"]
    draft: IdrPackageDraft
    sign_off: PackageSignOff | None = None
    handoff: IdrPackageHandoff | None = None
