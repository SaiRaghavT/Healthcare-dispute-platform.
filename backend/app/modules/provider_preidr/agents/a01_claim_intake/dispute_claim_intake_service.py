
from __future__ import annotations
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import capture_source_evidence

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import (
    validate_claim_business_rules,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)
from backend.app.modules.provider_preidr.repositories.claim_repository import (
    load_existing_claims,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence import (
    persist_dispute_claim,
    validate_provider_dispute,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.duplicate_detector import (
    detect_duplicate_candidates,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
    validate_claim_references,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_persistence import (
    persist_claim_intake,
)


@dataclass
class DisputeClaimIntakeResult:
    status: str
    claim: NormalizedClaim
    business_validation: Any
    reference_validation: Any
    duplicate_result: Any
    intake_id: UUID | None = None
    dispute_claim_id: UUID | None = None
    message: str | None = None


def process_existing_dispute_claim(
    db: Session,
    dispute_id: UUID,
    payload: dict,
    source_system: str,
    reference_directory: Any,
    originating_intake_id: UUID | None = None,
    original_body: bytes | None = None,
) -> DisputeClaimIntakeResult:
    """
    Validate and persist a claim against an existing provider dispute.

    This service owns the database transaction. Use a dedicated session.
    No canonical records are inserted when validation fails or duplicates
    require review.

    A valid claim is staged for human approval; this service never creates a
    canonical dispute_claim. Canonical persistence is performed only by the
    authorized approval service.
    """
    try:
        # 1. Normalize incoming FHIR Claim.
        claim = normalize_fhir_claim(payload, source_system)

        # 2. Run deterministic business validation.
        business_result = validate_claim_business_rules(claim)

        # 3. Resolve patient, provider and payer references.
        reference_result = validate_claim_references(
            claim,
            reference_directory,
        )

        # 4. Validate target dispute and organization alignment.
        if business_result.is_valid and reference_result.is_valid:
            validate_provider_dispute(
                db,
                dispute_id,
                reference_result,
            )
        else:
            # No need to hold a database transaction for failed validation.
            db.rollback()

        # 5. Retrieve canonical and unlinked staged claims.
        existing_claims = load_existing_claims(db)

        # 6. Detect duplicates. Candidates require review; they are
        # never automatically rejected or inserted into canonical tables.
        duplicate_result = detect_duplicate_candidates(
            claim,
            existing_claims,
        )

        # 7. Determine whether canonical persistence is permitted.
        if not business_result.is_valid:
            db.rollback()
            return DisputeClaimIntakeResult(
                status="VALIDATION_FAILED",
                claim=claim,
                business_validation=business_result,
                reference_validation=reference_result,
                duplicate_result=duplicate_result,
                message="Business validation failed. No canonical records inserted.",
            )

        if not reference_result.is_valid:
            db.rollback()
            return DisputeClaimIntakeResult(
                status="REFERENCE_FAILED",
                claim=claim,
                business_validation=business_result,
                reference_validation=reference_result,
                duplicate_result=duplicate_result,
                message="Reference validation failed. No canonical records inserted.",
            )

        if duplicate_result.is_duplicate:
            db.rollback()
            return DisputeClaimIntakeResult(
                status="DUPLICATE_REVIEW",
                claim=claim,
                business_validation=business_result,
                reference_validation=reference_result,
                duplicate_result=duplicate_result,
                message="Potential duplicate found. Manual review is required.",
            )

        # 8. Persist a staged intake for explicit human review. Canonical
        # creation is deferred to the authorized approval decision endpoint.
        intake = persist_claim_intake(
            db=db,
            claim=claim,
            references=reference_result,
            validation_result={
                "business_validation": business_result.model_dump(mode="json"),
                "reference_validation": reference_result.model_dump(mode="json"),
                **({"_a01_source": capture_source_evidence(claim, original_body)} if original_body is not None else {}),
            },
            duplicate_result=duplicate_result,
            intake_status="PENDING_REVIEW",
            target_dispute_id=dispute_id,
            preserve_source=original_body is not None,
        )
        db.commit()

        return DisputeClaimIntakeResult(
            status="PENDING_REVIEW",
            claim=claim,
            business_validation=business_result,
            reference_validation=reference_result,
            duplicate_result=duplicate_result,
            intake_id=intake.intake_id,
            message="Claim passed intake checks and is pending authorized human approval.",
        )

    except ValueError as exc:
        db.rollback()
        return DisputeClaimIntakeResult(
            status="DISPUTE_INVALID",
            claim=claim if "claim" in locals() else None,
            business_validation=(
                business_result if "business_result" in locals() else None
            ),
            reference_validation=(
                reference_result if "reference_result" in locals() else None
            ),
            duplicate_result=(
                duplicate_result if "duplicate_result" in locals() else None
            ),
            message=str(exc),
        )

    except Exception:
        db.rollback()
        raise
