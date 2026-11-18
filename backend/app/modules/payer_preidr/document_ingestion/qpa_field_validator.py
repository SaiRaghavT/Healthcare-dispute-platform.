"""Structural validation for Stage 4 QPA fields, separate from PY-05 policy checks."""

from __future__ import annotations

from decimal import Decimal

from .qpa_normalization_schemas import QPAFieldNormalizationResult
from .qpa_field_validation_schemas import (
    QPAFieldCandidateValidationStatus,
    QPAFieldValidationFinding,
    QPAFieldValidationResult,
    ValidatedQPAField,
    ValidatedQPAFieldCandidate,
)


def _finding(
    *,
    code: str,
    message: str,
    field_name: str,
    candidate_index: int | None = None,
    status: str = "invalid",
    candidate=None,
) -> QPAFieldValidationFinding:
    return QPAFieldValidationFinding(
        code=code,
        message=message,
        field_name=field_name,
        candidate_index=candidate_index,
        status=status,
        source_document=getattr(candidate, "source_document", None),
        page_number=getattr(candidate, "page_number", None),
        extraction_method=getattr(candidate, "extraction_method", None),
        text_location=getattr(candidate, "text_location", None),
    )


def _candidate_validation(
    candidate,
    parent_field_name: str,
    expected_index: int,
    parent_field_status: str,
    source_pages,
):
    field_name = getattr(candidate, "field_name", parent_field_name)
    candidate_index = getattr(candidate, "candidate_index", None)
    raw_value = getattr(candidate, "raw_value", None)
    normalized_value = getattr(candidate, "normalized_value", None)
    normalization_status = getattr(candidate, "normalization_status", "unsupported")
    findings: list[QPAFieldValidationFinding] = []

    def invalid(code: str, message: str):
        findings.append(_finding(
            code=code,
            message=message,
            field_name=parent_field_name,
            candidate_index=candidate_index,
            status="invalid",
            candidate=candidate,
        ))

    if candidate_index != expected_index:
        invalid("candidate_index_mismatch", "Candidate index does not match its input position.")
    if field_name != parent_field_name:
        invalid("candidate_field_name_mismatch", "Candidate field name does not match its containing field.")
    if not isinstance(raw_value, str) or not raw_value.strip():
        invalid("raw_value_invalid", "Candidate raw value must be non-empty text.")

    source_document = getattr(candidate, "source_document", None)
    if source_document is None or not getattr(source_document, "document_id", None):
        invalid("source_document_missing", "Candidate source document provenance is missing or invalid.")
    page_number = getattr(candidate, "page_number", None)
    if not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1:
        invalid("page_number_invalid", "Candidate page number must be a positive integer.")
    extraction_method = getattr(candidate, "extraction_method", None)
    if extraction_method not in {"pdf_text", "ocr"}:
        invalid("extraction_method_invalid", "Candidate extraction method is missing or unsupported.")

    location = getattr(candidate, "text_location", None)
    if location is None:
        invalid("text_location_missing", "Candidate text location is missing.")
    else:
        if location.page_number != page_number:
            invalid("location_page_mismatch", "Text location page does not match candidate page.")
        start = location.start_offset
        end = location.end_offset
        if start is None or end is None:
            invalid("text_offsets_missing", "Candidate text location requires start and end offsets.")
        elif start < 0 or end < start:
            invalid("text_offsets_invalid", "Candidate text offsets are invalid.")
        elif isinstance(raw_value, str) and end - start != len(raw_value):
            invalid("raw_text_offset_length_mismatch", "Text offsets do not span the exact raw value length.")
        elif start >= 0 and end >= start and isinstance(raw_value, str) and source_document is not None:
            source_page_matches = [
                page
                for page in source_pages
                if page.page_number == page_number
                and page.source_document.document_id == source_document.document_id
            ]
            if not source_page_matches:
                invalid("source_page_missing", "No extracted page matches candidate document and page provenance.")
            elif not any(page.text[start:end] == raw_value for page in source_page_matches):
                invalid("raw_text_offset_mismatch", "Text offsets do not point to the exact raw value in the source page.")

    if normalization_status == "normalized":
        if parent_field_name == "qpa_amount":
            if not isinstance(normalized_value, Decimal):
                invalid("normalized_amount_type_invalid", "A normalized QPA amount must be a Decimal.")
            elif not normalized_value.is_finite():
                invalid("normalized_amount_non_finite", "A normalized QPA amount must be finite.")
            elif not getattr(candidate, "normalization_rule_version", None):
                invalid("normalization_rule_version_missing", "A normalized QPA amount requires its rule version.")
        elif parent_field_name == "currency":
            if not isinstance(normalized_value, str):
                invalid("normalized_value_type_invalid", "A normalized currency value must be text.")
            elif not isinstance(raw_value, str) or normalized_value != raw_value.strip().upper():
                invalid("normalized_currency_value_mismatch", "Normalized currency text does not match the Stage 4 format rule.")
        else:
            invalid("metadata_canonicalization_not_configured", "Source and methodology values must remain unchanged without an approved canonicalization rule.")
    elif normalization_status == "unchanged":
        if parent_field_name == "qpa_amount":
            invalid("amount_status_invalid", "A QPA amount cannot be marked unchanged instead of normalized.")
        elif not isinstance(normalized_value, str) or normalized_value != raw_value:
            invalid("unchanged_value_mismatch", "An unchanged metadata value must equal its raw text.")
    elif normalization_status in {"ambiguous", "unsupported"}:
        if normalized_value is not None:
            invalid("inconclusive_value_present", "Ambiguous or unsupported candidates cannot contain a normalized value.")
    else:
        invalid("candidate_normalization_status_invalid", "Candidate has an unsupported normalization status.")

    structural_invalid = any(finding.status == "invalid" for finding in findings)
    if parent_field_status == "conflict":
        status = "conflict"
        findings.append(_finding(
            code="candidate_in_conflicting_field",
            message="Candidate is retained as part of an unresolved field conflict.",
            field_name=parent_field_name,
            candidate_index=candidate_index,
            status="conflict",
            candidate=candidate,
        ))
    elif parent_field_status == "ambiguous":
        status = "unknown"
        findings.append(_finding(
            code="candidate_in_ambiguous_field",
            message="Candidate is retained in an ambiguous field; no candidate was selected.",
            field_name=parent_field_name,
            candidate_index=candidate_index,
            status="unknown",
            candidate=candidate,
        ))
    elif parent_field_status == "missing":
        status = "invalid"
        findings.append(_finding(
            code="candidate_in_missing_field",
            message="Candidate is retained even though its field is marked missing.",
            field_name=parent_field_name,
            candidate_index=candidate_index,
            status="invalid",
            candidate=candidate,
        ))
    elif structural_invalid:
        status = "invalid"
    elif normalization_status in {"ambiguous", "unsupported"}:
        status = "unknown"
        findings.append(_finding(
            code=f"normalization_{normalization_status}",
            message=f"Stage 4 candidate normalization is {normalization_status}.",
            field_name=parent_field_name,
            candidate_index=candidate_index,
            status="unknown",
            candidate=candidate,
        ))
    else:
        status = "structurally_valid"

    return ValidatedQPAFieldCandidate(
        field_name=field_name,
        candidate_index=candidate_index,
        raw_value=raw_value,
        normalized_value=normalized_value,
        normalization_status=normalization_status,
        normalization_rule_version=getattr(candidate, "normalization_rule_version", None),
        validation_status=status,
        source_document=source_document,
        page_number=page_number,
        extraction_method=extraction_method,
        text_location=location,
        review_required=(
            bool(getattr(candidate, "review_required", False))
            or status in {"invalid", "unknown", "conflict"}
        ),
        warnings=list(getattr(candidate, "warnings", []) or []),
        findings=findings,
    )


def _field_validation(field, candidates: list[ValidatedQPAFieldCandidate]):
    findings: list[QPAFieldValidationFinding] = []
    field_name = field.field_name
    identification_status = field.identification_status
    normalization_status = field.normalization_status

    missing_status = identification_status == "not_found" or normalization_status == "missing"
    upstream_conflict = identification_status == "conflict" or normalization_status == "conflict"
    upstream_ambiguity = identification_status == "ambiguous" or normalization_status == "ambiguous"
    if upstream_conflict:
        findings.append(_finding(
            code="candidate_conflict_preserved",
            message="Stage 3 or Stage 4 reports conflicting candidates; none was resolved.",
            field_name=field_name,
            status="conflict",
        ))
    elif upstream_ambiguity:
        findings.append(_finding(
            code="field_normalization_inconclusive",
            message="Stage 3 or Stage 4 field status is ambiguous.",
            field_name=field_name,
            status="unknown",
        ))

    if missing_status and candidates:
        findings.append(_finding(
            code="missing_field_has_candidates",
            message="Field is marked not found or missing but contains candidate records.",
            field_name=field_name,
            status="invalid",
        ))

    if upstream_conflict:
        validation_status = "conflict"
    elif upstream_ambiguity:
        validation_status = "unknown"
    elif missing_status and candidates:
        validation_status = "invalid"
    elif missing_status:
        validation_status = "not_present"
    elif any(candidate.validation_status == "invalid" for candidate in candidates):
        validation_status = "invalid"
    elif any(candidate.validation_status == "unknown" for candidate in candidates):
        validation_status = "unknown"
    elif normalization_status in {"unsupported", "partial"}:
        validation_status = "unknown"
        findings.append(_finding(
            code="field_normalization_inconclusive",
            message="Stage 4 field status is unsupported or partial.",
            field_name=field_name,
            status="unknown",
        ))
    elif not candidates:
        validation_status = "invalid"
        findings.append(_finding(
            code="identified_field_without_candidates",
            message="Stage 4 field is identified but has no candidate records.",
            field_name=field_name,
            status="invalid",
        ))
    elif field_name == "qpa_amount":
        validation_status = "structurally_valid"
    else:
        # Metadata policy (requiredness, allowlists, identity) remains outside Stage 5.
        validation_status = "not_evaluated"

    review_required = (
        bool(field.review_required)
        or validation_status in {"invalid", "unknown", "conflict"}
        or any(candidate.review_required for candidate in candidates)
    )
    return ValidatedQPAField(
        field_name=field_name,
        identification_status=identification_status,
        normalization_status=normalization_status,
        validation_status=validation_status,
        candidates=candidates,
        review_required=review_required,
        warnings=list(field.warnings),
        findings=findings,
    )


def validate_qpa_fields(
    normalization: QPAFieldNormalizationResult,
) -> QPAFieldValidationResult:
    """Check Stage 4 structure and provenance without making QPA policy decisions."""
    if not isinstance(normalization, QPAFieldNormalizationResult):
        raise TypeError("normalization must be a QPAFieldNormalizationResult")

    validated_fields: list[ValidatedQPAField] = []
    all_findings: list[QPAFieldValidationFinding] = []
    review_required = normalization.review_status == "required"
    warnings = list(normalization.warnings)
    source_pages = normalization.identification.extraction.pages

    for field in normalization.fields:
        candidates = [
            _candidate_validation(
                candidate,
                field.field_name,
                index,
                "conflict"
                if field.identification_status == "conflict" or field.normalization_status == "conflict"
                else "ambiguous"
                if field.identification_status == "ambiguous" or field.normalization_status == "ambiguous"
                else "missing"
                if field.identification_status == "not_found" or field.normalization_status == "missing"
                else "identified",
                    source_pages,
            )
            for index, candidate in enumerate(field.candidates)
        ]
        validated = _field_validation(field, candidates)
        validated_fields.append(validated)
        all_findings.extend(validated.findings)
        for candidate in candidates:
            all_findings.extend(candidate.findings)
        review_required = review_required or validated.review_required

    return QPAFieldValidationResult(
        normalization=normalization,
        fields=validated_fields,
        findings=all_findings,
        processing_status=normalization.processing_status,
        review_status="required" if review_required else normalization.review_status,
        warnings=warnings,
    )
