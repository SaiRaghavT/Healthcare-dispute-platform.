"""Conservative, deterministic identification of QPA-related text fields."""

from __future__ import annotations

import re

from .qpa_extraction_schemas import (
    QPAExtractionResult,
    QPAFieldIdentificationResult,
    QPAIdentifiedField,
    QPAIdentifiedFieldCandidate,
)


_FIELD_PATTERNS: dict[str, re.Pattern[str]] = {
    "qpa_amount": re.compile(
        r"\b(?:qualifying[ \t]+payment[ \t]+amount|qpa(?:[ \t]+amount)?)"
        r"\s*(?<![\r\n])[:=]\s*(?<![\r\n])(?P<value>[^\r\n]+)",
        re.IGNORECASE,
    ),
    "currency": re.compile(
        r"\bcurrency\s*(?<![\r\n])[:=]\s*(?<![\r\n])(?P<value>[^\r\n]+)",
        re.IGNORECASE,
    ),
    "source": re.compile(
        r"\b(?:qpa[ \t]+)?(?:data[ \t]+)?source"
        r"\s*(?<![\r\n])[:=]\s*(?<![\r\n])(?P<value>[^\r\n]+)",
        re.IGNORECASE,
    ),
    "methodology_version": re.compile(
        r"\b(?:qpa[ \t]+)?methodology[ \t]+version"
        r"\s*(?<![\r\n])[:=]\s*(?<![\r\n])(?P<value>[^\r\n]+)",
        re.IGNORECASE,
    ),
    "methodology": re.compile(
        r"\b(?:qpa[ \t]+)?methodology"
        r"\s*(?<![\r\n])[:=]\s*(?<![\r\n])(?P<value>[^\r\n]+)",
        re.IGNORECASE,
    ),
}
_FIELD_ORDER = ("qpa_amount", "currency", "source", "methodology_version", "methodology")


def _find_candidates(extraction: QPAExtractionResult, field_name: str):
    pattern = _FIELD_PATTERNS[field_name]
    candidates: list[QPAIdentifiedFieldCandidate] = []
    for page in extraction.pages:
        for match in pattern.finditer(page.text):
            start, end = match.span("value")
            raw_value = page.text[start:end]
            if not raw_value.strip():
                continue
            candidates.append(
                QPAIdentifiedFieldCandidate(
                    field_name=field_name,
                    source_document=page.source_document,
                    page_number=page.page_number,
                    text_location={
                        "page_number": page.page_number,
                        "start_offset": start,
                        "end_offset": end,
                    },
                    raw_value=raw_value,
                    extraction_method=page.extraction_method,
                    confidence=None,
                )
            )
    return candidates


def identify_qpa_fields(
    extraction: QPAExtractionResult,
) -> QPAFieldIdentificationResult:
    """Identify explicitly labeled raw fields without interpreting their values.

    Matching uses a limited set of explicit labels. It does not parse amounts,
    normalize currencies, rank matches, or call the PY-05 validation agent.
    """
    fields: list[QPAIdentifiedField] = []
    review_required = extraction.review_status == "required"
    identification_warnings = list(extraction.warnings)

    for field_name in _FIELD_ORDER:
        candidates = _find_candidates(extraction, field_name)
        field_warnings: list[str] = []
        if not candidates:
            status = "not_found"
            requires_review = field_name == "qpa_amount"
            if requires_review:
                field_warnings.append("No explicitly labeled QPA amount was identified.")
        elif len(candidates) == 1:
            status = "identified"
            requires_review = False
        elif len({candidate.raw_value for candidate in candidates}) == 1:
            status = "ambiguous"
            requires_review = True
            field_warnings.append("Multiple occurrences were identified; none was selected.")
        else:
            status = "conflict"
            requires_review = True
            field_warnings.append("Different raw values were identified; none was selected.")

        review_required = review_required or requires_review
        identification_warnings.extend(field_warnings)
        fields.append(
            QPAIdentifiedField(
                field_name=field_name,
                status=status,
                candidates=candidates,
                review_required=requires_review,
                warnings=field_warnings,
            )
        )

    output_review_status = "required" if review_required else extraction.review_status
    return QPAFieldIdentificationResult(
        extraction=extraction,
        fields=fields,
        processing_status=extraction.processing_status,
        review_status=output_review_status,
        warnings=identification_warnings,
    )
