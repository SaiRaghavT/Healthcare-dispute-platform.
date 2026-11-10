
from urllib.parse import urlsplit

from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    ReferenceCandidate,
    ReferenceDirectory,
    ReferenceIssue,
    ResolvedClaimReferences,
)


def _parse_reference(
    reference: str | None,
    expected_resource_type: str,
    field: str,
    errors: list[ReferenceIssue],
) -> str | None:
    """Extract and validate a FHIR resource identifier."""

    if not reference or not reference.strip():
        errors.append(
            ReferenceIssue(
                code="MISSING_REFERENCE",
                field=field,
                message=f"{field} reference is required",
            )
        )
        return None

    value = reference.strip()

    if value.startswith("#"):
        errors.append(
            ReferenceIssue(
                code="UNSUPPORTED_CONTAINED_REFERENCE",
                field=field,
                message="Contained FHIR references are not supported",
            )
        )
        return None

    # Supports relative references and absolute FHIR URLs.
    path = urlsplit(value).path
    segments = [segment for segment in path.split("/") if segment]

    # Ignore an optional FHIR history suffix.
    if "_history" in segments:
        history_index = segments.index("_history")
        segments = segments[:history_index]

    if len(segments) < 2:
        errors.append(
            ReferenceIssue(
                code="INVALID_REFERENCE_FORMAT",
                field=field,
                message=f"Invalid FHIR reference: {value}",
            )
        )
        return None

    resource_type, resource_id = segments[-2:]

    if resource_type != expected_resource_type or not resource_id:
        errors.append(
            ReferenceIssue(
                code="REFERENCE_TYPE_MISMATCH",
                field=field,
                message=(
                    f"Expected {expected_resource_type} reference, "
                    f"received {resource_type}"
                ),
            )
        )
        return None

    return resource_id


def _resolve_patient(
    external_id: str,
    directory: ReferenceDirectory,
    errors: list[ReferenceIssue],
) -> ReferenceCandidate | None:
    matches = directory.patients.get(external_id, [])

    if not matches:
        errors.append(
            ReferenceIssue(
                code="PATIENT_NOT_FOUND",
                field="patient_reference",
                message=f"No patient found for external ID {external_id}",
            )
        )
        return None

    if len(matches) > 1:
        errors.append(
            ReferenceIssue(
                code="AMBIGUOUS_PATIENT",
                field="patient_reference",
                message=(
                    f"Multiple patient records match external ID "
                    f"{external_id}"
                ),
            )
        )
        return None

    patient = matches[0]

    if patient.is_active is False:
        errors.append(
            ReferenceIssue(
                code="INACTIVE_PATIENT",
                field="patient_reference",
                message=f"Patient {external_id} is inactive",
            )
        )
        return None

    return patient


def _resolve_organization(
    external_id: str,
    expected_type: str,
    directory: ReferenceDirectory,
    field: str,
    errors: list[ReferenceIssue],
) -> ReferenceCandidate | None:
    matches = directory.organizations.get(external_id, [])

    if not matches:
        errors.append(
            ReferenceIssue(
                code="ORGANIZATION_NOT_FOUND",
                field=field,
                message=f"No organization found for external ID {external_id}",
            )
        )
        return None

    # Filter by expected organization role before selecting.
    typed_matches = [
        match
        for match in matches
        if match.organization_type == expected_type
    ]

    if not typed_matches:
        errors.append(
            ReferenceIssue(
                code="ORGANIZATION_TYPE_MISMATCH",
                field=field,
                message=(
                    f"Organization {external_id} is not registered "
                    f"as {expected_type}"
                ),
            )
        )
        return None

    if len(typed_matches) > 1:
        errors.append(
            ReferenceIssue(
                code="AMBIGUOUS_ORGANIZATION",
                field=field,
                message=(
                    f"Multiple {expected_type} records match "
                    f"external ID {external_id}"
                ),
            )
        )
        return None

    organization = typed_matches[0]

    if organization.is_active is False:
        errors.append(
            ReferenceIssue(
                code="INACTIVE_ORGANIZATION",
                field=field,
                message=f"Organization {external_id} is inactive",
            )
        )
        return None

    return organization


def validate_claim_references(
    claim: NormalizedClaim,
    directory: ReferenceDirectory,
) -> ResolvedClaimReferences:
    """
    Resolve patient, provider, and payer references.

    This function performs no database access. The directory is
    populated by a separate repository layer.
    """

    errors: list[ReferenceIssue] = []
    warnings: list[ReferenceIssue] = []

    patient_external_id = _parse_reference(
        claim.patient_reference,
        "Patient",
        "patient_reference",
        errors,
    )

    provider_external_id = _parse_reference(
        claim.provider_reference,
        "Organization",
        "provider_reference",
        errors,
    )

    payer_external_id = _parse_reference(
        claim.payer_reference,
        "Organization",
        "payer_reference",
        errors,
    )

    patient = (
        _resolve_patient(patient_external_id, directory, errors)
        if patient_external_id
        else None
    )

    provider = (
        _resolve_organization(
            provider_external_id,
            "PROVIDER",
            directory,
            "provider_reference",
            errors,
        )
        if provider_external_id
        else None
    )

    payer = (
        _resolve_organization(
            payer_external_id,
            "PAYER",
            directory,
            "payer_reference",
            errors,
        )
        if payer_external_id
        else None
    )

    return ResolvedClaimReferences(
        patient_id=patient.entity_id if patient else None,
        provider_organization_id=provider.entity_id if provider else None,
        payer_organization_id=payer.entity_id if payer else None,
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )
