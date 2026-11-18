
from typing import Any
from urllib.parse import urlsplit

from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    EntityReferenceState,
    ReferenceCandidate,
    ReferenceDirectory,
    ReferenceIssue,
    ReferenceStatus,
    ResolvedClaimReferences,
)


def classify_entity_reference_state(
    issues: list[ReferenceIssue] | list[dict[str, Any]],
    field_name: str,
    resolved_id: Any,
) -> EntityReferenceState:
    """Classify per-entity reference state from validation errors and resolved UUID."""
    field_codes: list[str] = []
    for err in issues:
        err_field = err.field if isinstance(err, ReferenceIssue) else err.get("field")
        err_code = err.code if isinstance(err, ReferenceIssue) else err.get("code")
        if err_field == field_name and err_code:
            field_codes.append(str(err_code))

    if not field_codes:
        return "RESOLVED" if resolved_id is not None else "MISSING"

    code = field_codes[0]
    if code == "MISSING_REFERENCE":
        return "MISSING"
    if code in ("PATIENT_NOT_FOUND", "ORGANIZATION_NOT_FOUND"):
        return "NOT_FOUND"
    if code in ("INACTIVE_PATIENT", "INACTIVE_ORGANIZATION"):
        return "INACTIVE"
    if code in ("AMBIGUOUS_PATIENT", "AMBIGUOUS_ORGANIZATION"):
        return "AMBIGUOUS"
    return "INVALID"


def classify_reference_status(
    errors: list[ReferenceIssue] | list[dict[str, Any]],
) -> ReferenceStatus:
    """Classify overall reference resolution status without collapsing failure reasons."""
    if not errors:
        return "RESOLVED"

    categories: set[str] = set()
    for err in errors:
        code = str(err.code if isinstance(err, ReferenceIssue) else err.get("code", ""))
        if code == "MISSING_REFERENCE":
            categories.add("MISSING_REQUIRED_REFERENCES")
        elif code in ("PATIENT_NOT_FOUND", "ORGANIZATION_NOT_FOUND"):
            categories.add("REFERENCE_NOT_FOUND")
        elif code in ("INACTIVE_PATIENT", "INACTIVE_ORGANIZATION"):
            categories.add("REFERENCE_INACTIVE")
        elif code in ("AMBIGUOUS_PATIENT", "AMBIGUOUS_ORGANIZATION"):
            categories.add("REFERENCE_AMBIGUOUS")
        else:
            categories.add("INVALID_REFERENCE")

    if len(categories) == 1:
        return next(iter(categories))  # type: ignore[return-value]
    return "MIXED_REFERENCE_ISSUES"


def summarize_reference_validation(
    validation_result: dict[str, Any] | None,
    *,
    patient_id: Any = None,
    provider_organization_id: Any = None,
    payer_organization_id: Any = None,
) -> tuple[ReferenceStatus | None, dict[str, Any] | None]:
    """Build backward-compatible reference_status and summary from persisted JSONB."""
    if not isinstance(validation_result, dict):
        return None, None
    ref_val = validation_result.get("reference_validation")
    if not isinstance(ref_val, dict):
        return None, None

    errors = list(ref_val.get("errors") or [])
    status = classify_reference_status(errors)
    p_state = classify_entity_reference_state(errors, "patient_reference", patient_id)
    prov_state = classify_entity_reference_state(
        errors, "provider_reference", provider_organization_id
    )
    pay_state = classify_entity_reference_state(
        errors, "payer_reference", payer_organization_id
    )
    codes = sorted({str(e.get("code")) for e in errors if isinstance(e, dict) and e.get("code")})
    missing_fields = [
        str(e.get("field")).replace("_reference", "")
        for e in errors
        if isinstance(e, dict) and e.get("code") == "MISSING_REFERENCE" and e.get("field")
    ]
    if status == "MISSING_REQUIRED_REFERENCES":
        desc = (
            f"Required entity reference(s) not supplied: {', '.join(missing_fields)}."
            if missing_fields
            else "Required entity references were not supplied by the source."
        )
    elif status == "REFERENCE_NOT_FOUND":
        desc = "One or more supplied entity identifiers were not found in the directory."
    elif status == "REFERENCE_INACTIVE":
        desc = "One or more matched patient/organization records are inactive."
    elif status == "REFERENCE_AMBIGUOUS":
        desc = "Multiple active directory records matched the supplied identifier."
    elif status == "INVALID_REFERENCE":
        desc = "One or more FHIR references failed format or resource-type validation."
    elif status == "MIXED_REFERENCE_ISSUES":
        desc = "Multiple reference validation issues detected across patient/provider/payer."
    else:
        desc = "All patient, provider, and payer entity references resolved."

    summary = {
        "reference_status": status,
        "patient_status": p_state,
        "provider_status": prov_state,
        "payer_status": pay_state,
        "error_codes": codes,
        "error_count": len(errors),
        "description": desc,
    }
    return status, summary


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

    patient_id = patient.entity_id if patient else None
    provider_id = provider.entity_id if provider else None
    payer_id = payer.entity_id if payer else None

    if claim.provenance.import_profile == "R4_A01_V1":
        if not directory.trusted_scope or directory.source_system != claim.source_system or directory.provider_organization_id != provider_id:
            errors.append(ReferenceIssue(code="UNTRUSTED_REFERENCE_DIRECTORY", field="references",
                message="A source- and provider-scoped trusted directory is required"))
        def validate_related(reference, resource_type, field, coverage=False, focal=False):
            value = reference.reference if reference else None
            external_id = _parse_reference(value, resource_type, field, errors)
            if not external_id:
                return
            candidates = directory.related_resources.get(value, [])
            if len(candidates) != 1:
                errors.append(ReferenceIssue(code="RELATED_REFERENCE_UNRESOLVED", field=field,
                    message="Related reference is absent or ambiguous in the trusted directory"))
                return
            record = candidates[0]
            if not record.is_active or record.provider_organization_id != provider_id or record.patient_id != patient_id or record.source_system != claim.source_system or (focal and record.payer_organization_id != payer_id):
                errors.append(ReferenceIssue(code="RELATED_REFERENCE_SCOPE_MISMATCH", field=field,
                    message="Related reference does not match the active source, provider, patient or payer"))
                return
            if coverage:
                dates = [line.service_date for line in claim.lines if line.service_date]
                if any((record.period_start and d < record.period_start) or (record.period_end and d > record.period_end) for d in dates):
                    errors.append(ReferenceIssue(code="COVERAGE_SERVICE_PERIOD_MISMATCH", field=field,
                        message="Service date falls outside the resolved coverage period"))
                if not dates:
                    warnings.append(ReferenceIssue(code="COVERAGE_PERIOD_NOT_CHECKED", field=field,
                        message="No exact service dates available for coverage-period checking"))
        for i, insurance in enumerate(claim.insurance):
            validate_related(insurance.coverage, "Coverage", f"insurance[{i}].coverage", coverage=True, focal=insurance.focal)
        for i, diagnosis in enumerate(claim.diagnoses):
            if diagnosis.diagnosis_reference is not None:
                validate_related(diagnosis.diagnosis_reference, "Condition", f"diagnosis[{i}].diagnosisReference")
        from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import NormalizedReference
        for i, info in enumerate(claim.supporting_info):
            ref = (info.model_extra or {}).get("valueReference")
            if ref is not None:
                validate_related(NormalizedReference.model_validate(ref), "DocumentReference", f"supportingInfo[{i}].valueReference")
        # Prevent cross-server reference suffix collisions. No URL is fetched.
        all_refs = [r.reference for r in claim.source_references.values()] + [i.coverage.reference for i in claim.insurance] + [d.diagnosis_reference.reference for d in claim.diagnoses if d.diagnosis_reference]
        for ref in all_refs:
            if ref:
                parsed = urlsplit(ref)
                import re
                if parsed.query or parsed.fragment or not re.search(r"/(?:[A-Za-z]+)/(?:[A-Za-z0-9.\-]{1,64})(?:/_history/[A-Za-z0-9.\-]{1,64})?$", "/" + parsed.path.lstrip("/")):
                    errors.append(ReferenceIssue(code="INVALID_STRICT_REFERENCE", field="references",
                        message="Reference does not match the supported FHIR reference syntax"))
            if ref and urlsplit(ref).netloc and (not directory.source_base_url or not ref.startswith(directory.source_base_url.rstrip("/") + "/")):
                errors.append(ReferenceIssue(code="UNTRUSTED_REFERENCE_BASE", field="references",
                    message="Absolute reference does not match the configured source base"))

    return ResolvedClaimReferences(
        patient_id=patient_id,
        provider_organization_id=provider_id,
        payer_organization_id=payer_id,
        reference_status=classify_reference_status(errors),
        patient_status=classify_entity_reference_state(errors, "patient_reference", patient_id),
        provider_status=classify_entity_reference_state(errors, "provider_reference", provider_id),
        payer_status=classify_entity_reference_state(errors, "payer_reference", payer_id),
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )
