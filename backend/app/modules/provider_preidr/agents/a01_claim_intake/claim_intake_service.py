"""Shared A01 evaluation outcome rules."""

from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult, DuplicateDetectionResult, ResolvedClaimReferences,
)


def determine_intake_status(
    business_validation: BusinessValidationResult,
    reference_validation: ResolvedClaimReferences,
    duplicate_detection: DuplicateDetectionResult,
) -> str:
    """
    Determine the staging status of an incoming claim.

    Priority:
    1. Business validation failure
    2. Reference validation failure
    3. Duplicate candidate detected
    4. Pending authorized human approval
    """

    if business_validation.errors:
        return "VALIDATION_FAILED"

    if reference_validation.errors:
        return "REFERENCE_FAILED"

    if duplicate_detection.is_duplicate:
        return "DUPLICATE_REVIEW"

    return "PENDING_REVIEW"
