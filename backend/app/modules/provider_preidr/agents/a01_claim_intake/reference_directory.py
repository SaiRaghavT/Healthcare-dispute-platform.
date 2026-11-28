from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
from backend.app.modules.provider_preidr.schemas.validation import (
    ReferenceCandidate,
    ReferenceDirectory,
)

# Explicit deployment-owned adapters. With no adapter, Coverage/Condition/evidence
# references remain unresolved; no unverified table layout or network is guessed.
RELATED_REFERENCE_RESOLVERS = {}
SOURCE_BASE_URLS = {}


def _extract_external_id(
    reference: str | None,
    expected_resource_type: str,
) -> str | None:
    """Extract an external ID from a relative or absolute FHIR reference."""

    if not reference or not reference.strip():
        return None

    path = urlsplit(reference.strip()).path
    segments = [segment for segment in path.split("/") if segment]

    if "_history" in segments:
        segments = segments[:segments.index("_history")]

    if len(segments) < 2:
        return None

    resource_type, resource_id = segments[-2:]

    if resource_type != expected_resource_type or not resource_id:
        return None

    return resource_id


def build_saved_intake_reference_directory(
    db: Session, claim: NormalizedClaim, intake: ClaimIntake,
) -> ReferenceDirectory:
    """Resolve generated Metro references against the receipt's linked master IDs."""
    directory = ReferenceDirectory()

    def linked_resource_id(reference, resource_type, linked_id):
        if not linked_id or not reference or not reference.startswith(f"{resource_type}/"):
            return None
        resource_id = reference.split("/", 1)[1]
        try:
            return resource_id if UUID(resource_id) == linked_id else None
        except ValueError:
            return None

    patient_key = linked_resource_id(claim.patient_reference, "Patient", intake.patient_id)
    if patient_key:
        rows = db.execute(text("""
            SELECT patient_id, is_active FROM public.patient
            WHERE patient_id = :patient_id
              AND (organization_id IS NULL OR organization_id = :provider_id)
        """), {"patient_id": intake.patient_id, "provider_id": intake.provider_organization_id}).mappings().all()
        directory.patients[patient_key] = [
            ReferenceCandidate(entity_id=row["patient_id"], is_active=row["is_active"])
            for row in rows
        ]

    organization_ids = {
        key: linked_id
        for reference, linked_id in (
            (claim.provider_reference, intake.provider_organization_id),
            (claim.payer_reference, intake.payer_organization_id),
        )
        if (key := linked_resource_id(reference, "Organization", linked_id))
    }
    for key, linked_id in organization_ids.items():
        rows = db.execute(text("""
            SELECT organization_id, organization_type, is_active FROM public.organization
            WHERE organization_id = :organization_id
        """), {"organization_id": linked_id}).mappings().all()
        directory.organizations[key] = [
            ReferenceCandidate(
                entity_id=row["organization_id"],
                organization_type=row["organization_type"],
                is_active=row["is_active"],
            )
            for row in rows
        ]
    return directory


def build_reference_directory(
    db: Session,
    claim: NormalizedClaim,
) -> ReferenceDirectory:
    """
    Resolve every matching patient and organization record from PostgreSQL.

    All matches are retained so the reference validator can detect ambiguity.
    This function does not select an arbitrary record or mutate the database.
    """
    if claim.provenance.import_profile == "R4_A01_V1":
        from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_deployment import trusted_directory
        directory = trusted_directory(claim.source_system)
        # Strict imports never use global, suffix-only patient/org lookups.
        return directory or ReferenceDirectory()

    patients: dict[str, list[ReferenceCandidate]] = {}
    organizations: dict[str, list[ReferenceCandidate]] = {}

    patient_external_id = _extract_external_id(
        claim.patient_reference,
        "Patient",
    )

    provider_external_id = _extract_external_id(
        claim.provider_reference,
        "Organization",
    )

    payer_external_id = _extract_external_id(
        claim.payer_reference,
        "Organization",
    )

    if patient_external_id:
        patient_rows = db.execute(
            text("""
                SELECT patient_id, is_active
                FROM public.patient
                WHERE external_patient_id = :external_id
            """),
            {"external_id": patient_external_id},
        ).mappings().all()

        patients[patient_external_id] = [
            ReferenceCandidate(
                entity_id=row["patient_id"],
                is_active=row["is_active"],
            )
            for row in patient_rows
        ]

    organization_ids = {
        external_id
        for external_id in (provider_external_id, payer_external_id)
        if external_id
    }

    for external_id in organization_ids:
        organization_rows = db.execute(
            text("""
                SELECT
                    organization_id,
                    organization_type,
                    is_active
                FROM public.organization
                WHERE address->>'source_record_id' = :external_id
            """),
            {"external_id": external_id},
        ).mappings().all()

        organizations[external_id] = [
            ReferenceCandidate(
                entity_id=row["organization_id"],
                organization_type=row["organization_type"],
                is_active=row["is_active"],
            )
            for row in organization_rows
        ]

    directory = ReferenceDirectory(
        patients=patients,
        organizations=organizations,
        source_base_url=SOURCE_BASE_URLS.get(claim.source_system),
    )
    resolver = RELATED_REFERENCE_RESOLVERS.get(claim.source_system)
    if resolver is not None and claim.provenance.import_profile == "R4_A01_V1":
        directory.related_resources = resolver(db, claim, directory)
        directory = ReferenceDirectory.model_validate(directory.model_dump())
    return directory
