"""Deterministic assessment of QPA evidence availability and traceability."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from .qpa_extraction_schemas import (
    DocumentReference,
    QPAExtractionResult,
    TextLocation,
)
from .qpa_field_validation_schemas import (
    QPAFieldValidationFinding,
    QPAFieldValidationResult,
    ValidatedQPAFieldCandidate,
    ValidatedQPAField,
)
from .qpa_evidence_assessment_schemas import (
    QPAEvidenceAssessmentResult,
    QPAFieldEvidenceAssessment,
)


_INCOMPLETE_REFERENCE_FINDINGS = {
    "source_document_missing",
    "page_number_invalid",
    "text_location_missing",
    "location_page_mismatch",
    "text_offsets_missing",
    "text_offsets_invalid",
    "raw_text_offset_length_mismatch",
    "source_page_missing",
    "extraction_method_invalid",
    "candidate_field_name_mismatch",
    "raw_value_invalid",
}

_CONFLICTING_REFERENCE_FINDINGS = {"source_document_metadata_conflict", "source_page_conflict"}


def _finding(
    field: ValidatedQPAField,
    code: str,
    message: str,
    status: Literal["invalid", "unknown", "conflict"],
    candidate: ValidatedQPAFieldCandidate | None = None,
) -> QPAFieldValidationFinding:
    return QPAFieldValidationFinding(
        code=code,
        message=message,
        field_name=field.field_name,
        candidate_index=candidate.candidate_index if candidate else None,
        status=status,
        source_document=candidate.source_document if candidate else None,
        page_number=candidate.page_number if candidate else None,
        extraction_method=candidate.extraction_method if candidate else None,
        text_location=candidate.text_location if candidate else None,
    )


def _reference_issues(
    candidate: ValidatedQPAFieldCandidate,
    extraction: QPAExtractionResult,
) -> set[str]:
    issues = {
        finding.code
        for finding in candidate.findings
        if finding.code in _INCOMPLETE_REFERENCE_FINDINGS
        or finding.code == "raw_text_offset_mismatch"
    }

    document: DocumentReference | None = candidate.source_document
    location: TextLocation | None = candidate.text_location
    if document is None or not document.document_id or not document.document_id.strip():
        issues.add("source_document_missing")
    else:
        documents = [
            item for item in extraction.source_documents
            if item.document_id == document.document_id
        ]
        if not documents:
            issues.add("source_document_unlisted")
        pages = [
            page for page in extraction.pages
            if page.source_document.document_id == document.document_id
            and page.page_number == candidate.page_number
        ]
        if not pages:
            issues.add("source_page_missing")
        references = [document, *documents, *(page.source_document for page in pages)]
        for attribute in ("filename", "media_type"):
            values = {getattr(item, attribute) for item in references if getattr(item, attribute)}
            if len(values) > 1:
                issues.add("source_document_metadata_conflict")
        # One document/page/method identity cannot silently select competing text.
        for method in {page.extraction_method for page in pages}:
            if len({page.text for page in pages if page.extraction_method == method}) > 1:
                issues.add("source_page_conflict")
        matching_pages = [page for page in pages if page.extraction_method == candidate.extraction_method]
        if candidate.extraction_method not in {"pdf_text", "ocr"}:
            issues.add("extraction_method_invalid")
        elif pages and not matching_pages:
            issues.add("extraction_method_mismatch")
        if (
            location is not None
            and location.start_offset is not None
            and location.end_offset is not None
            and isinstance(candidate.raw_value, str)
            and matching_pages
            and not any(
                page.text[location.start_offset:location.end_offset] == candidate.raw_value
                for page in matching_pages
            )
        ):
            issues.add("raw_text_offset_mismatch")
    if not isinstance(candidate.raw_value, str) or not candidate.raw_value.strip():
        issues.add("raw_value_invalid")
    if (
        not isinstance(candidate.page_number, int)
        or isinstance(candidate.page_number, bool)
        or candidate.page_number < 1
    ):
        issues.add("page_number_invalid")
    if location is None:
        issues.add("text_location_missing")
    else:
        if location.page_number != candidate.page_number:
            issues.add("location_page_mismatch")
        start = location.start_offset
        end = location.end_offset
        if start is None or end is None:
            issues.add("text_offsets_missing")
        elif start < 0 or end < start:
            issues.add("text_offsets_invalid")
        elif isinstance(candidate.raw_value, str) and end - start != len(candidate.raw_value):
            issues.add("raw_text_offset_length_mismatch")

    return issues


def _values_conflict(candidates: list[ValidatedQPAFieldCandidate]) -> bool:
    if len(candidates) < 2:
        return False

    values = [candidate.normalized_value for candidate in candidates]
    if any(value is None for value in values):
        values = [candidate.raw_value for candidate in candidates]
    if any(value is None for value in values):
        return False
    if any(isinstance(value, Decimal) and not value.is_finite() for value in values):
        values = [candidate.raw_value for candidate in candidates]
    if any(value is None for value in values):
        return False

    first_value = values[0]
    return any(value != first_value for value in values[1:])


def _has_upstream_conflict(field: ValidatedQPAField) -> bool:
    return (
        field.identification_status == "conflict"
        or field.normalization_status == "conflict"
        or field.validation_status == "conflict"
        or any(candidate.validation_status == "conflict" for candidate in field.candidates)
        or _values_conflict(field.candidates)
    )


def _assess_field(
    field: ValidatedQPAField,
    extraction: QPAExtractionResult,
) -> QPAFieldEvidenceAssessment:
    candidates = field.candidates
    findings: list[QPAFieldValidationFinding] = []
    candidate_states: list[str] = []
    for candidate in candidates:
        issues = _reference_issues(candidate, extraction)
        if candidate.field_name != field.field_name:
            issues.add("candidate_field_name_mismatch")
        details = ", ".join(sorted(issues))
        reference_conflicts = issues & _CONFLICTING_REFERENCE_FINDINGS
        if reference_conflicts:
            candidate_states.append("conflicting")
            findings.append(_finding(
                field,
                "conflicting_evidence_reference",
                f"The source lineage contains conflicting references: {details}.",
                "conflict",
                candidate,
            ))
        elif "raw_text_offset_mismatch" in issues:
            candidate_states.append("unsupported")
        elif issues:
            candidate_states.append("unable")
        else:
            candidate_states.append("supported")

        if "raw_text_offset_mismatch" in issues:
            findings.append(_finding(
                field,
                "evidence_source_mismatch",
                "The referenced source text does not match the candidate value.",
                "invalid",
                candidate,
            ))
        incomplete = issues - _CONFLICTING_REFERENCE_FINDINGS - {"raw_text_offset_mismatch"}
        if incomplete:
            findings.append(_finding(
                field,
                "evidence_reference_incomplete",
                "The source reference cannot be fully traced: " + ", ".join(sorted(incomplete)) + ".",
                "unknown",
                candidate,
            ))

    if _has_upstream_conflict(field) or "conflicting" in candidate_states:
        outcome = "conflicting"
        findings.append(_finding(
            field,
            "conflicting_evidence",
            "The field or its evidence contains conflicting values; none was selected.",
            "conflict",
        ))
    elif not candidates:
        if extraction.processing_status != "completed":
            outcome = "unable_to_assess"
            findings.append(_finding(
                field,
                "evidence_assessment_unavailable",
                "Evidence could not be fully assessed because extraction is incomplete.",
                "unknown",
            ))
        else:
            outcome = "insufficient_evidence"
            findings.append(_finding(
                field,
                "evidence_reference_missing",
                "No evidence candidate or source reference is available for this field.",
                "unknown",
            ))
    else:
        if all(state == "supported" for state in candidate_states):
            outcome = "supported"
        elif any(state == "supported" for state in candidate_states):
            outcome = "partially_supported"
        elif any(state == "unable" for state in candidate_states):
            outcome = "unable_to_assess"
        else:
            outcome = "unsupported"

    if candidates and extraction.processing_status != "completed":
        findings.append(_finding(
            field,
            "evidence_assessment_incomplete",
            "Extraction is incomplete; available references cannot establish complete evidence support.",
            "unknown",
        ))
        if outcome != "conflicting":
            if extraction.processing_status in {"pending", "failed"}:
                outcome = "unable_to_assess"
            elif outcome == "supported":
                outcome = "partially_supported"

    review_required = (
        field.review_required
        or any(candidate.review_required for candidate in candidates)
        or extraction.review_status == "required"
        or outcome != "supported"
    )
    return QPAFieldEvidenceAssessment(
        field_name=field.field_name,
        outcome=outcome,
        findings=findings,
        review_required=review_required,
    )


def assess_qpa_evidence(
    validation: QPAFieldValidationResult,
) -> QPAEvidenceAssessmentResult:
    """Assess evidence quality and traceability without making policy decisions."""
    if not isinstance(validation, QPAFieldValidationResult):
        raise TypeError("validation must be a QPAFieldValidationResult")

    warnings: list[str] = []
    if not validation.fields:
        warnings.append("No validated QPA fields were available for evidence assessment.")

    assessments = [
        _assess_field(field, validation.normalization.identification.extraction)
        for field in validation.fields
    ]
    review_required = (
        not validation.fields
        or validation.review_status == "required"
        or any(assessment.review_required for assessment in assessments)
    )
    return QPAEvidenceAssessmentResult(
        validation=validation,
        fields=assessments,
        review_required=review_required,
        warnings=warnings,
    )
