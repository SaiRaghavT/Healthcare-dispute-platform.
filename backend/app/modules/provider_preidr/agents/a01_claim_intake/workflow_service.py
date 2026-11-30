"""A01 Claim Intake & Validation Workflow Service.

Provides fully backend-owned automatic claim intake, validation, reference resolution,
normalization, duplicate detection, and canonical claim creation with exception-based human review.

Clean claims that pass all business validation, format checks, reference resolution,
and duplicate checks are automatically canonicalized in the same transaction.
Exceptions (validation errors, missing references, duplicate candidates) are routed
to an exception review queue where authorized reviewers can resolve them and trigger revalidation.
There is no separate manual registration stage or approval requirement for clean claims.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models import CanonicalClaim, ClaimIntake
from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult,
    DuplicateDetectionResult,
    ReferenceDirectory,
    ResolvedClaimReferences,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import (
    validate_claim_business_rules,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import (
    build_reference_directory,
    build_saved_intake_reference_directory,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
    validate_claim_references,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_intake_service import (
    determine_intake_status,
)
from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service as _canonical_service
from backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service import (
    RegistrationConflict,
    review_state,
    validation_findings,
)


def normalize_claim(
    payload: dict,
    source_system: str,
    *,
    strict_r4: bool = False,
) -> NormalizedClaim:
    """Produce normalized claim representation without modifying source payload."""
    return _canonical_service._normalize_saved_intake(
        payload,
        source_system,
        strict_r4=strict_r4,
    )


def validate_claim(
    claim: NormalizedClaim,
) -> BusinessValidationResult:
    """Run all business and source validations on a normalized claim."""
    return validate_claim_business_rules(claim)


def resolve_references(
    db: Session,
    claim: NormalizedClaim,
    intake: ClaimIntake | None = None,
    *,
    strict_r4: bool = False,
) -> tuple[ResolvedClaimReferences, ReferenceDirectory]:
    """Resolve patient, provider and payer references against the database."""
    if intake is not None and not strict_r4 and _canonical_service._is_generated_metro_export(
        intake.raw_source, intake.source_system
    ):
        directory = build_saved_intake_reference_directory(db, claim, intake)
    else:
        directory = build_reference_directory(db, claim)
    resolved = validate_claim_references(claim, directory)
    return resolved, directory


def detect_duplicates(
    db: Session,
    claim: NormalizedClaim,
    provider_id: UUID,
    exclude_intake_id: UUID | None = None,
    *,
    preview_warnings: list | None = None,
) -> DuplicateDetectionResult:
    """Find potential duplicate claims across receipts for the provider organization."""
    return _canonical_service._duplicates(
        db,
        claim,
        provider_id,
        exclude_intake_id=exclude_intake_id,
        preview_warnings=preview_warnings,
    )


def receive_and_process_claim(
    db: Session,
    *,
    provider_id: UUID,
    user_id: UUID,
    source_system: str,
    payload: dict,
    original_body: bytes | None = None,
    request: Any = None,
) -> ClaimIntake:
    """Accept original claim source untouched and execute complete A01 intake.
    
    1. Validates source structure, FHIR representation, and required fields.
    2. Resolves patient, provider organization, and payer references.
    3. Normalizes claim and service lines without mutating raw source.
    4. Executes duplicate detection.
    5. Automatic outcome determination:
       - If clean (all checks pass, references resolved, no duplicates):
         Automatically creates the CanonicalClaim in the same transaction,
         sets intake_status = APPROVED, records audit events, and commits.
       - If exception (validation errors, missing references, duplicate candidates):
         Routes intake into exception review state (VALIDATION_FAILED, REFERENCE_FAILED,
         or DUPLICATE_REVIEW), records findings, and commits without creating a canonical claim.
    """
    return _canonical_service.import_external_claim(
        db,
        provider_id=provider_id,
        user_id=user_id,
        source_system=source_system,
        payload=payload,
        original_body=original_body,
        request=request,
    )


def revalidate_exception_claim(
    db: Session,
    *,
    intake_id: UUID,
    provider_id: UUID,
    user_id: UUID,
) -> dict:
    """Revalidate an exception claim receipt.
    
    Re-evaluates business rules, references, and duplicates under a provider lock.
    If all conditions now pass, automatically creates the CanonicalClaim in the same transaction
    and transitions intake status to APPROVED.
    If issues remain, persists updated findings and remains in exception state.
    """
    result = _canonical_service.validate_and_save_intake(
        db,
        intake_id=intake_id,
        provider_id=provider_id,
        user_id=user_id,
    )
    result["findings"] = validation_findings(
        result["business_validation"],
        result.get("reference_validation"),
    )
    return result


def resolve_exception_duplicate(
    db: Session,
    *,
    intake_id: UUID,
    provider_id: UUID,
    user_id: UUID,
    decision: str,
    reason: str,
    request: Any = None,
) -> ClaimIntake:
    """Record an authorized resolution for a duplicate review exception."""
    return _canonical_service.resolve_duplicate_review(
        db,
        intake_id=intake_id,
        provider_id=provider_id,
        user_id=user_id,
        decision=decision,
        reason=reason,
        request=request,
    )


# Workflow operation aliases for backward compatibility
receive_claim = receive_and_process_claim
revalidate_claim = revalidate_exception_claim


__all__ = [
    "RegistrationConflict",
    "detect_duplicates",
    "determine_intake_status",
    "normalize_claim",
    "receive_and_process_claim",
    "receive_claim",
    "resolve_exception_duplicate",
    "resolve_references",
    "revalidate_claim",
    "revalidate_exception_claim",
    "review_state",
    "validate_claim",
    "validation_findings",
]
