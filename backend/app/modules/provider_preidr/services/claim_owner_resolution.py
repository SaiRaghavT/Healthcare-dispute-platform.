"""Resolve the owning provider organization for claim and A02 records."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.repositories.claim_owner_repository import (
    find_analysis_source,
    find_canonical_claim_ownership,
    find_staged_claim_ownership,
)


class ClaimOwnerNotFoundError(LookupError):
    """The requested claim or analysis does not exist."""


class ClaimOwnerValidationError(ValueError):
    """The claim's provider ownership cannot be established safely."""


def _as_uuid(value: object, field_name: str) -> UUID:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError as exc:
            raise ClaimOwnerValidationError(
                f"{field_name} is not a valid UUID."
            ) from exc
    raise ClaimOwnerValidationError(f"{field_name} is missing or invalid.")


def resolve_staged_claim_owner(db: Session, *, intake_id: UUID) -> UUID:
    """Return claim_intake.provider_organization_id after provider validation."""
    requested_intake_id = _as_uuid(intake_id, "intake_id")
    record = find_staged_claim_ownership(db, intake_id=requested_intake_id)
    if record is None:
        raise ClaimOwnerNotFoundError("Staged claim was not found.")

    stored_intake_id = _as_uuid(record.intake_id, "stored intake_id")
    if stored_intake_id != requested_intake_id:
        raise ClaimOwnerValidationError(
            "Staged claim ownership record does not match the requested intake."
        )

    provider_organization_id = _as_uuid(
        record.provider_organization_id, "provider_organization_id"
    )
    if record.provider_organization_type != "PROVIDER":
        raise ClaimOwnerValidationError(
            "Staged claim provider reference does not resolve to a PROVIDER organization."
        )
    return provider_organization_id


def resolve_canonical_claim_owner(
    db: Session,
    *,
    dispute_claim_id: UUID,
    expected_dispute_id: UUID | None = None,
) -> UUID:
    """Resolve the provider owner from a provider-side dispute_case."""
    requested_claim_id = _as_uuid(dispute_claim_id, "dispute_claim_id")
    record = find_canonical_claim_ownership(
        db, dispute_claim_id=requested_claim_id
    )
    if record is None:
        raise ClaimOwnerNotFoundError("Canonical dispute claim was not found.")

    stored_claim_id = _as_uuid(record.dispute_claim_id, "stored dispute_claim_id")
    if stored_claim_id != requested_claim_id:
        raise ClaimOwnerValidationError(
            "Canonical ownership record does not match the requested claim."
        )

    claim_dispute_id = _as_uuid(record.claim_dispute_id, "claim dispute_id")
    case_dispute_id = _as_uuid(record.case_dispute_id, "dispute case ID")
    if claim_dispute_id != case_dispute_id:
        raise ClaimOwnerValidationError(
            "Canonical claim and dispute case references are inconsistent."
        )

    if expected_dispute_id is not None:
        expected_id = _as_uuid(expected_dispute_id, "analysis dispute_id")
        if expected_id != claim_dispute_id:
            raise ClaimOwnerValidationError(
                "A02 analysis dispute reference does not match its canonical claim."
            )

    if record.workflow_side != "PROVIDER":
        raise ClaimOwnerValidationError(
            "Canonical claim does not belong to a PROVIDER-side dispute."
        )
    if record.organization_type != "PROVIDER":
        raise ClaimOwnerValidationError(
            "Canonical dispute organization_type is not PROVIDER."
        )
    if record.owner_organization_type != "PROVIDER":
        raise ClaimOwnerValidationError(
            "Canonical dispute owner is missing or is not a PROVIDER organization."
        )

    return _as_uuid(record.organization_id, "dispute_case.organization_id")


def resolve_analysis_owner(db: Session, *, analysis_id: UUID) -> UUID:
    """Resolve provider ownership through exactly one persisted A02 source."""
    requested_analysis_id = _as_uuid(analysis_id, "analysis_id")
    record = find_analysis_source(db, analysis_id=requested_analysis_id)
    if record is None:
        raise ClaimOwnerNotFoundError("A02 analysis was not found.")

    stored_analysis_id = _as_uuid(record.analysis_id, "stored analysis_id")
    if stored_analysis_id != requested_analysis_id:
        raise ClaimOwnerValidationError(
            "A02 source record does not match the requested analysis."
        )

    if record.intake_id is not None:
        if record.dispute_claim_id is not None or record.dispute_id is not None:
            raise ClaimOwnerValidationError(
                "A02 analysis has ambiguous staged and canonical source references."
            )
        return resolve_staged_claim_owner(
            db,
            intake_id=_as_uuid(record.intake_id, "analysis intake_id"),
        )

    if record.dispute_claim_id is not None and record.dispute_id is not None:
        return resolve_canonical_claim_owner(
            db,
            dispute_claim_id=_as_uuid(
                record.dispute_claim_id, "analysis dispute_claim_id"
            ),
            expected_dispute_id=_as_uuid(record.dispute_id, "analysis dispute_id"),
        )

    raise ClaimOwnerValidationError(
        "A02 analysis must reference exactly one staged or canonical claim source."
    )
