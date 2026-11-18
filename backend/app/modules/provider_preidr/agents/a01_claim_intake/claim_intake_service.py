
from dataclasses import dataclass, asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
)

from backend.app.modules.provider_preidr.schemas.validation import (
    ReferenceDirectory,
    ResolvedClaimReferences,
    BusinessValidationResult,
    DuplicateDetectionResult,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import (
    validate_claim_business_rules,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
    validate_claim_references,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.duplicate_detector import (
    detect_duplicate_candidates,
)

from backend.app.modules.provider_preidr.repositories.claim_repository import (
    load_existing_claims,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_persistence import (
    persist_claim_intake,
)


@dataclass
class ClaimIntakeProcessingResult:
    """Complete result of processing an incoming claim."""

    intake: Any
    normalized_claim: NormalizedClaim
    business_validation: BusinessValidationResult
    reference_validation: ResolvedClaimReferences
    duplicate_detection: DuplicateDetectionResult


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


def _make_json_compatible(value: Any) -> Any:
    """Convert validation results into JSON-compatible values."""

    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")

    if is_dataclass(value):
        return _make_json_compatible(asdict(value))

    if isinstance(value, dict):
        return {
            str(key): _make_json_compatible(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [
            _make_json_compatible(item)
            for item in value
        ]

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, (UUID, date, datetime, Decimal)):
        return str(value)

    return value


def _serialize_validation_results(
    business_validation: BusinessValidationResult,
    reference_validation: ResolvedClaimReferences,
) -> dict:
    """Serialize business and reference validation results."""

    return {
        "business_validation": _make_json_compatible(
            business_validation
        ),
        "reference_validation": _make_json_compatible(
            reference_validation
        ),
    }


def process_claim_intake(
    db: Session,
    payload: dict,
    source_system: str,
    reference_directory: ReferenceDirectory,
    original_body: bytes | None = None,
) -> ClaimIntakeProcessingResult:
    """
    Execute the A01 claim intake pipeline.

    Processing sequence:
    1. Normalize incoming FHIR Claim.
    2. Run business validation.
    3. Resolve patient, provider and payer references.
    4. Load existing canonical and staged claims.
    5. Detect potential duplicates.
    6. Determine intake status.
    7. Persist the staged claim and its validation results.

    This function handles pre-dispute staging.
    It does not create a formal dispute_case or automatically
    link a staged claim to an existing dispute.
    """

    # ---------------------------------------------------------
    # 1. Normalize incoming FHIR Claim
    # ---------------------------------------------------------

    normalized_claim = normalize_fhir_claim(
        payload=payload,
        source_system=source_system,
    )

    # ---------------------------------------------------------
    # 2. Business validation
    # ---------------------------------------------------------

    business_validation = validate_claim_business_rules(
        normalized_claim
    )

    # ---------------------------------------------------------
    # 3. Reference validation
    # ---------------------------------------------------------

    reference_validation = validate_claim_references(
        claim=normalized_claim,
        directory=reference_directory,
    )

    # ---------------------------------------------------------
    # 4. Load existing claims from PostgreSQL
    # ---------------------------------------------------------

    existing_claims = load_existing_claims(db)

    # ---------------------------------------------------------
    # 5. Duplicate candidate detection
    # ---------------------------------------------------------

    duplicate_detection = detect_duplicate_candidates(
        incoming_claim=normalized_claim,
        existing_claims=existing_claims,
    )

    # ---------------------------------------------------------
    # 6. Determine intake status
    # ---------------------------------------------------------

    intake_status = determine_intake_status(
        business_validation=business_validation,
        reference_validation=reference_validation,
        duplicate_detection=duplicate_detection,
    )

    # ---------------------------------------------------------
    # 7. Serialize validation results
    # ---------------------------------------------------------

    validation_result = _serialize_validation_results(
        business_validation=business_validation,
        reference_validation=reference_validation,
    )
    if original_body is not None:
        from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import capture_source_evidence
        validation_result["_a01_source"] = capture_source_evidence(normalized_claim, original_body)

    # ---------------------------------------------------------
    # 8. Persist staged claim
    # ---------------------------------------------------------

    intake = persist_claim_intake(
        db=db,
        claim=normalized_claim,
        references=reference_validation,
        validation_result=validation_result,
        duplicate_result=duplicate_detection,
        intake_status=intake_status,
        preserve_source=original_body is not None,
    )

    # ---------------------------------------------------------
    # 9. Return complete processing result
    # ---------------------------------------------------------

    return ClaimIntakeProcessingResult(
        intake=intake,
        normalized_claim=normalized_claim,
        business_validation=business_validation,
        reference_validation=reference_validation,
        duplicate_detection=duplicate_detection,
    )
