"""Normalize explicitly supported QPA field formats without validating QPA."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .qpa_extraction_schemas import QPAFieldIdentificationResult, QPAIdentifiedField
from .qpa_normalization_schemas import (
    FieldNormalizationStatus,
    NormalizedFieldCandidate,
    NormalizedFieldResult,
    QPAAmountNormalizationRules,
    QPAFieldNormalizationResult,
)


_DIGITS_ONLY = re.compile(r"^[+-]?\d+$")
_PUNCTUATED_NUMBER = re.compile(r"^[+-]?[0-9][0-9.,]*$")
_CURRENCY_CODE = re.compile(r"^[A-Za-z]{3}$")


def _amount_value(raw_value: str, rules: QPAAmountNormalizationRules):
    """Return status/value/warning; parsing whitespace never changes stored raw text."""
    value = raw_value.strip()
    if _DIGITS_ONLY.fullmatch(value):
        try:
            return "normalized", Decimal(value), None
        except InvalidOperation:
            return "unsupported", None, "Digit-only amount could not be represented as Decimal."

    if not _PUNCTUATED_NUMBER.fullmatch(value):
        return "unsupported", None, "Amount contains characters outside supported numeric formats."

    if rules.decimal_separator is None and rules.grouping_separator is None:
        return "ambiguous", None, "Amount separators have no configured interpretation."

    decimal = re.escape(rules.decimal_separator) if rules.decimal_separator else None
    grouping = re.escape(rules.grouping_separator) if rules.grouping_separator else None
    integer = r"\d+"
    if grouping:
        integer = rf"(?:\d+|\d{{1,3}}(?:{grouping}\d{{3}})+)"
    fraction = rf"(?:{decimal}\d+)?" if decimal else ""
    if not re.fullmatch(rf"[+-]?{integer}{fraction}", value):
        return "unsupported", None, "Amount does not match the configured separator rules."

    canonical = value
    if rules.grouping_separator:
        canonical = canonical.replace(rules.grouping_separator, "")
    if rules.decimal_separator and rules.decimal_separator != ".":
        canonical = canonical.replace(rules.decimal_separator, ".")
    try:
        return "normalized", Decimal(canonical), None
    except InvalidOperation:
        return "unsupported", None, "Amount could not be represented as Decimal."


def _normalize_candidate(candidate, index: int, rules: QPAAmountNormalizationRules):
    warning = None
    rule_version = None
    normalized_value: str | None = None

    if candidate.field_name == "qpa_amount":
        status, decimal_value, warning = _amount_value(candidate.raw_value, rules)
        if decimal_value is not None:
            normalized_value = decimal_value
            rule_version = rules.rule_version
    elif candidate.field_name == "currency":
        code_match = _CURRENCY_CODE.fullmatch(candidate.raw_value.strip())
        if code_match:
            normalized_value = candidate.raw_value.strip().upper()
            status = "unchanged" if normalized_value == candidate.raw_value else "normalized"
            warning = "Three-letter code format only; currency identity is not verified."
        else:
            status = "unsupported"
            warning = "Currency symbols or unsupported text are not mapped to currency codes."
    else:
        status = "unchanged"
        normalized_value = candidate.raw_value
        warning = "No canonicalization rule is configured; raw text is preserved unchanged."

    requires_review = status in {"ambiguous", "unsupported"}
    warnings = list(candidate.warnings)
    if warning:
        warnings.append(warning)
    return NormalizedFieldCandidate(
        field_name=candidate.field_name,
        candidate_index=index,
        raw_value=candidate.raw_value,
        normalized_value=normalized_value,
        normalization_status=status,
        normalization_rule_version=rule_version,
        source_document=candidate.source_document,
        page_number=candidate.page_number,
        extraction_method=candidate.extraction_method,
        text_location=candidate.text_location,
        review_required=requires_review,
        warnings=warnings,
    )


def _field_status(field: QPAIdentifiedField, candidates: list[NormalizedFieldCandidate]) -> FieldNormalizationStatus:
    if field.status == "not_found":
        return "missing"
    if field.status == "conflict":
        return "conflict"
    if field.status == "ambiguous":
        return "ambiguous"
    statuses = {candidate.normalization_status for candidate in candidates}
    if "ambiguous" in statuses:
        return "ambiguous"
    if statuses == {"unsupported"}:
        return "unsupported"
    if "unsupported" in statuses:
        return "partial"
    if statuses == {"unchanged"}:
        return "unchanged"
    return "normalized"


def normalize_qpa_fields(
    identification: QPAFieldIdentificationResult,
    amount_rules: QPAAmountNormalizationRules | None = None,
) -> QPAFieldNormalizationResult:
    """Normalize candidate formats under explicit rules; never invoke PY-05."""
    rules = amount_rules or QPAAmountNormalizationRules()
    fields: list[NormalizedFieldResult] = []
    review_required = identification.review_status == "required"
    warnings = list(identification.warnings)

    for field in identification.fields:
        normalized_candidates = [
            _normalize_candidate(candidate, index, rules)
            for index, candidate in enumerate(field.candidates)
        ]
        status = _field_status(field, normalized_candidates)
        field_warnings = list(field.warnings)
        for candidate in normalized_candidates:
            field_warnings.extend(candidate.warnings)
        field_review = (
            field.review_required
            or field.status in {"ambiguous", "conflict"}
            or any(candidate.review_required for candidate in normalized_candidates)
        )
        review_required = review_required or field_review
        warnings.extend(field_warnings)
        fields.append(
            NormalizedFieldResult(
                field_name=field.field_name,
                identification_status=field.status,
                normalization_status=status,
                candidates=normalized_candidates,
                review_required=field_review,
                warnings=field_warnings,
            )
        )

    review_status = "required" if review_required else identification.review_status
    return QPAFieldNormalizationResult(
        identification=identification,
        fields=fields,
        processing_status=identification.processing_status,
        review_status=review_status,
        warnings=warnings,
    )
