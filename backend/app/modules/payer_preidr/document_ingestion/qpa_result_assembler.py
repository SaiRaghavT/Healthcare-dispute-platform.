"""Deterministic Stage 6 aggregation without running or modifying upstream stages."""

from decimal import Decimal
import re
from typing import get_args

from ..qpa_schemas import PY05GraphError, QPAFinding, QPAValidationConfig, QPAValidationInput, QPAValidationOutput
from .qpa_evidence_assessment_schemas import QPAEvidenceAssessmentResult
from .qpa_extraction_schemas import QPAIdentifiedFieldName
from .qpa_result_assembly_schemas import QPAResultAssembly


_STRUCTURAL_STATUS = {
    "structurally_valid": "pass",
    "not_evaluated": "pass",  # Structural metadata status is neutral; reconcile context separately.
    "invalid": "fail",
    "unknown": "unknown",
    "not_present": "unknown",
    "conflict": "conflict",
}
_EVIDENCE_STATUS = {
    "supported": "pass",
    "partially_supported": "unknown",
    "unsupported": "fail",
    "conflicting": "conflict",
    "insufficient_evidence": "unknown",
    "unable_to_assess": "unknown",
}
_FINDING_STATUS = {"invalid": "fail", "unknown": "unknown", "conflict": "conflict"}


_METADATA_FIELDS = (
    ("currency", "require_currency", None),
    ("source", "require_source", "allowed_sources"),
    ("methodology", "require_methodology", "allowed_methodologies"),
    ("methodology_version", "require_version", "allowed_versions"),
)


def _metadata_value(field_name, value):
    """Comparison formatting only; never alter retained raw/normalized values."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if field_name == "currency":
        return value.upper() if re.fullmatch(r"[A-Za-z]{3}", value) else None
    return value  # No source/methodology aliases, case folding or version inference.


def _reconcile_metadata(evidence, qpa_input, qpa_config):
    """Compare corresponding claim-level QPA metadata without choosing a source."""
    if qpa_input is None and qpa_config is None:
        return []  # Preserve the standalone assembly contract when context is absent.
    findings = []

    def finding(field_name, suffix, status, message, refs=()):
        findings.append(QPAFinding(
            code=f"qpa_{field_name}_metadata_{suffix}", status=status, message=message,
            evidence_refs=list(dict.fromkeys(refs)),
        ))

    for field_name, require_flag, allowlist in _METADATA_FIELDS:
        required = qpa_config is not None and getattr(qpa_config, require_flag)
        allowed = getattr(qpa_config, allowlist) if qpa_config is not None and allowlist else set()
        contexts = []
        if qpa_input is not None:
            if field_name == "currency":
                contexts.append(("claim.currency", qpa_input.claim.currency, []))
            contexts.extend(
                (f"observation[{index}].{field_name}", getattr(item, field_name), item.evidence_refs)
                for index, item in enumerate(qpa_input.observations)
            )
        comparable = []
        for label, raw, refs in contexts:
            value = _metadata_value(field_name, raw)
            if value is not None:
                comparable.append((label, raw, value, refs))
            elif raw is not None or required:
                finding(field_name, "incomplete", "unknown",
                        f"{label} is missing or has no supported metadata interpretation; no contradiction was inferred.", refs)
        if qpa_input is not None and not qpa_input.observations and required:
            finding(field_name, "incomplete", "unknown", f"No observation supplies required {field_name} metadata.")

        candidates = [candidate for field in evidence.validation.fields if field.field_name == field_name
                      for candidate in field.candidates]
        if not candidates and required:
            finding(field_name, "incomplete", "unknown", f"No PDF candidate supplies required {field_name} metadata.")
        # Stage 5 already evaluates candidate references. Do not promote a value
        # with incomplete/contradictory provenance to a confirmed metadata conflict.
        reference_issues = {
            item.candidate_index
            for field in evidence.fields if field.field_name == field_name
            for item in field.findings if item.candidate_index is not None
        }
        for candidate in candidates:
            value = _metadata_value(field_name, candidate.normalized_value)
            document = candidate.source_document
            refs = [document.document_id] if document is not None else []
            if (
                value is None or candidate.normalization_status not in {"normalized", "unchanged"}
                or document is None or candidate.text_location is None
                or any(item.status == "invalid" for item in candidate.findings)
                or candidate.candidate_index in reference_issues
            ):
                finding(field_name, "incomplete", "unknown",
                        f"PDF {field_name} candidate {candidate.candidate_index} cannot be reliably compared; original evidence is retained.", refs)
                continue
            location = candidate.text_location
            origin = (
                f"PDF {field_name} candidate {candidate.candidate_index} "
                f"(document {document.document_id!r}, page {candidate.page_number}, "
                f"offsets {location.start_offset}:{location.end_offset}) "
                f"has raw value {candidate.raw_value!r}, normalized value {candidate.normalized_value!r}"
            )
            if allowed and value not in allowed:
                finding(field_name, "unsupported", "fail",
                        f"{origin}, outside configured {allowlist}={sorted(allowed)!r}; this is a configured data-quality check.", refs)
            for label, raw, other_value, other_refs in comparable:
                if value != other_value:
                    finding(field_name, "conflict", "conflict",
                            f"{origin}, which contradicts {label}={raw!r}. All values are retained; none was selected.",
                            [*refs, *other_refs])
    return findings


def assemble_qpa_result(
    evidence_assessment: QPAEvidenceAssessmentResult | None,
    *,
    qpa_validation: QPAValidationOutput | None = None,
    upstream_errors: list[PY05GraphError] | None = None,
    qpa_input: QPAValidationInput | None = None,
    qpa_config: QPAValidationConfig | None = None,
) -> QPAResultAssembly:
    """Summarize typed stage results; pass means supplied data-quality checks only.

    None represents a missing evidence stage and yields UNKNOWN unless a higher
    priority failure/conflict is supplied. Malformed types are rejected explicitly,
    as at the other ingestion service boundaries. Core output is optional and must
    be associated with these documents by the caller; ingestion has no claim ID.
    Optional original input/configuration enable metadata reconciliation without
    reconstructing observations or changing the original core/evidence results.
    """
    if evidence_assessment is not None and not isinstance(evidence_assessment, QPAEvidenceAssessmentResult):
        raise TypeError("evidence_assessment must be a QPAEvidenceAssessmentResult or None")
    if qpa_validation is not None and not isinstance(qpa_validation, QPAValidationOutput):
        raise TypeError("qpa_validation must be a QPAValidationOutput or None")
    if qpa_input is not None and not isinstance(qpa_input, QPAValidationInput):
        raise TypeError("qpa_input must be a QPAValidationInput or None")
    if qpa_config is not None and not isinstance(qpa_config, QPAValidationConfig):
        raise TypeError("qpa_config must be a QPAValidationConfig or None")
    if qpa_input is not None and qpa_validation is not None and qpa_validation.claim_number and (
        qpa_input.claim.claim_number != qpa_validation.claim_number
    ):
        raise ValueError("qpa_input and qpa_validation must refer to the same claim")
    if upstream_errors is not None and (
        not isinstance(upstream_errors, list)
        or any(not isinstance(item, PY05GraphError) for item in upstream_errors)
    ):
        raise TypeError("upstream_errors must be a list of PY05GraphError values or None")

    statuses: list[str] = []
    reasons: list[str] = []
    findings: list[QPAFinding] = []

    def issue(code, status, message):
        findings.append(QPAFinding(code=code, status=status, message=message))
        statuses.append(status)
        reasons.append(f"{code}: {message}")

    def retain_findings(items):
        for item in items:
            statuses.append(_FINDING_STATUS[item.status])
            reasons.append(f"{item.field_name}: {item.code}: {item.message}")

    if evidence_assessment is None:
        issue("evidence_assessment_missing", "unknown", "Stage 5 evidence assessment was not supplied.")
    else:
        validation = evidence_assessment.validation
        normalization = validation.normalization
        identification = normalization.identification
        extraction = identification.extraction
        # Existing schemas permit empty field lists. Never turn absent stage
        # content into a vacuous PASS or silently pair mismatched field records.
        names = [field.field_name for field in validation.fields]
        if (
            len(names) != len(get_args(QPAIdentifiedFieldName))
            or set(names) != set(get_args(QPAIdentifiedFieldName))
            or names != [field.field_name for field in evidence_assessment.fields]
            or names != [field.field_name for field in normalization.fields]
            or names != [field.field_name for field in identification.fields]
        ):
            issue("stage_fields_inconsistent", "unknown", "Stage field records are missing, duplicated, or misaligned.")

        processing = [stage.processing_status for stage in (validation, normalization, identification, extraction)]
        if any(status != "completed" for status in processing):
            issue("extraction_incomplete", "unknown", "Extraction or an upstream stage is not completed.")
        if len(set(processing)) != 1:
            issue("stage_processing_inconsistent", "unknown", "Upstream processing statuses disagree.")
        for name, stage in (
            ("extraction", extraction), ("identification", identification),
            ("normalization", normalization), ("structural validation", validation),
        ):
            if stage.review_status == "required":
                reasons.append(f"Upstream {name} requires human review.")
        if evidence_assessment.review_required:
            reasons.append("Stage 5 evidence assessment requires human review.")
        retain_findings(validation.findings)
        for field in validation.fields:
            statuses.append(_STRUCTURAL_STATUS[field.validation_status])
            if field.field_name == "qpa_amount" and field.validation_status == "not_evaluated":
                issue("qpa_validation_not_evaluated", "unknown", "QPA amount structural validation was not evaluated.")
            if field.identification_status == "conflict" or field.normalization_status == "conflict":
                statuses.append("conflict")
            if field.review_required:
                reasons.append(f"{field.field_name}: upstream field requires human review.")
            retain_findings(field.findings)
            if field.field_name == "qpa_amount" and not field.candidates:
                issue("qpa_value_missing", "unknown", "No extracted QPA amount candidate was supplied.")
            for candidate in field.candidates:
                statuses.append(_STRUCTURAL_STATUS[candidate.validation_status])
                retain_findings(candidate.findings)
                if candidate.review_required:
                    reasons.append(f"{field.field_name}: candidate {candidate.candidate_index} requires human review.")
                if field.field_name == "qpa_amount" and candidate.normalization_status == "normalized":
                    value = candidate.normalized_value
                    if not isinstance(value, Decimal) or not value.is_finite():
                        issue("normalized_qpa_invalid", "fail", "Normalized QPA amount must be a finite Decimal.")

        for field in evidence_assessment.fields:
            statuses.append(_EVIDENCE_STATUS[field.outcome])
            retain_findings(field.findings)
            if field.review_required or field.outcome != "supported":
                reasons.append(f"{field.field_name}: evidence outcome is {field.outcome}.")

        # Compare finite amounts without arithmetic, rounding, or selecting one.
        amounts = [
            candidate.normalized_value
            for field in validation.fields if field.field_name == "qpa_amount"
            for candidate in field.candidates
            if isinstance(candidate.normalized_value, Decimal) and candidate.normalized_value.is_finite()
        ]
        if qpa_validation is not None and qpa_validation.validated_qpa is not None:
            amounts.append(qpa_validation.validated_qpa)
        if amounts and any(value != amounts[0] for value in amounts[1:]):
            issue("qpa_result_amount_conflict", "conflict", "Supplied QPA amounts disagree; no amount was selected.")

        metadata_findings = _reconcile_metadata(evidence_assessment, qpa_input, qpa_config)
        findings.extend(metadata_findings)
        statuses.extend(item.status for item in metadata_findings)
        reasons.extend(f"{item.code}: {item.message}" for item in metadata_findings)

    if qpa_validation is not None:
        statuses.append(qpa_validation.status)
        statuses.extend(item.status for item in qpa_validation.findings)
        reasons.extend(f"PY-05: {item.code}: {item.message}" for item in qpa_validation.findings)
        if qpa_validation.human_review_required:
            reasons.append("Core PY-05 result requires human review.")
        if qpa_validation.status == "pass" and qpa_validation.validated_qpa is None:
            issue("core_qpa_value_missing", "unknown", "Core PY-05 PASS result contains no QPA amount.")

    errors = list(upstream_errors or [])
    if errors:
        statuses.append("unknown")
        reasons.extend(f"Upstream {error.category}: {error.message}" for error in errors)
    status = next((value for value in ("conflict", "fail", "unknown") if value in statuses), "pass")
    if status != "pass":
        reasons.append(f"Overall data-quality assessment is {status}.")
    reasons = list(dict.fromkeys(reasons))
    return QPAResultAssembly(
        evidence_assessment=evidence_assessment,
        qpa_validation=qpa_validation,
        status=status,
        findings=findings,
        upstream_errors=errors,
        human_review_required=bool(reasons),
        review_reasons=reasons,
    )
