"""Conservative proposal matching from projected SVCs to original claim lines."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import re
from typing import Literal

from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    RawServiceCandidate,
)


@dataclass(frozen=True, slots=True)
class OriginalServiceLineCandidate:
    claim_id: str
    line_item_id: str
    line_number: int
    service_code_system: str | None
    service_code: str | None
    service_date: date | None
    units: Decimal | None
    modifiers: tuple[str, ...] = ()
    source_line_identifier: str | None = None


@dataclass(frozen=True, slots=True)
class ServiceLineMatchDecision:
    status: Literal["MATCHED", "AMBIGUOUS", "UNMATCHED", "REVIEW_REQUIRED"]
    line_item_id: str | None
    line_number: int | None
    evidence: tuple[dict[str, str], ...]
    reason: str
    mapping_status: Literal["UNVERIFIED"] = "UNVERIFIED"
    canonical_evidence_eligible: Literal[False] = False


def _normalized(value: str | None) -> str | None:
    return value.strip().casefold() if isinstance(value, str) and value.strip() else None


def _service_date(line: RawServiceCandidate) -> tuple[date | None, str | None]:
    values = [item.value_raw for item in line.date_candidates if item.qualifier == "472"]
    if len(set(values)) > 1:
        return None, "MULTIPLE_CONFLICTING_DTM_472_DATES"
    if not values or not values[0]:
        return None, None
    raw = values[0]
    if not re.fullmatch(r"\d{8}", raw):
        return None, "INVALID_DTM_472_DATE_FORMAT"
    try:
        return datetime.strptime(raw, "%Y%m%d").date(), None
    except ValueError:
        return None, "INVALID_DTM_472_DATE_VALUE"


def match_projected_service_line(
    projected_line: RawServiceCandidate,
    source_lines: list[OriginalServiceLineCandidate] | tuple[OriginalServiceLineCandidate, ...],
    *,
    claim_match_status: str,
    matched_claim_id: str | None,
) -> ServiceLineMatchDecision:
    """Return a reviewable association proposal without creating financial evidence.

    Procedure equality is only a candidate selector. A match additionally
    requires at least one exact independent attribute (date, original units,
    modifiers, or a source line identifier) and a unique surviving line.
    """
    if claim_match_status != "MATCHED" or not matched_claim_id:
        return ServiceLineMatchDecision(
            "REVIEW_REQUIRED", None, None, (), "PARENT_CLAIM_NOT_MATCHED"
        )
    scoped = [line for line in source_lines if line.claim_id == str(matched_claim_id)]
    if not scoped:
        return ServiceLineMatchDecision("UNMATCHED", None, None, (), "NO_SOURCE_LINES_FOR_MATCHED_CLAIM")
    code = _normalized(projected_line.procedure_code)
    qualifier = _normalized(projected_line.procedure_qualifier)
    if code is None:
        return ServiceLineMatchDecision("REVIEW_REQUIRED", None, None, (), "SVC_PROCEDURE_CODE_MISSING")
    code_matches = [line for line in scoped if _normalized(line.service_code) == code]
    if not code_matches:
        return ServiceLineMatchDecision("UNMATCHED", None, None, (), "NO_PROCEDURE_CODE_CANDIDATE")

    service_date, date_error = _service_date(projected_line)
    if date_error:
        return ServiceLineMatchDecision("REVIEW_REQUIRED", None, None, (), date_error)
    source_line_identifier = getattr(projected_line, "source_line_identifier", None)
    if source_line_identifier:
        identified = [
            line for line in code_matches
            if line.source_line_identifier == source_line_identifier
        ]
        if len(identified) == 1:
            selected = identified[0]
            return ServiceLineMatchDecision(
                "MATCHED", selected.line_item_id, selected.line_number,
                ({"field": "source_line_identifier", "result": "EXACT"},),
                "UNIQUE_EXACT_SOURCE_LINE_IDENTIFIER",
            )
        if len(identified) > 1:
            return ServiceLineMatchDecision("AMBIGUOUS", None, None, (), "SOURCE_LINE_IDENTIFIER_NOT_UNIQUE")

    verified_candidates: list[tuple[OriginalServiceLineCandidate, list[dict[str, str]]]] = []
    saw_conflict = False
    for source in code_matches:
        evidence = [{"field": "procedure_code", "result": "EXACT"}]
        if qualifier and source.service_code_system:
            if _normalized(source.service_code_system) != qualifier:
                saw_conflict = True
                continue
            evidence.append({"field": "procedure_qualifier", "result": "EXACT"})

        if service_date is not None:
            if source.service_date is None or source.service_date != service_date:
                saw_conflict = True
                continue
            evidence.append({"field": "service_date_472", "result": "EXACT"})

        if projected_line.original_units is not None:
            if source.units is None or source.units != projected_line.original_units:
                saw_conflict = True
                continue
            evidence.append({"field": "original_units_svc07", "result": "EXACT"})

        if projected_line.modifiers and source.modifiers:
            if tuple(map(_normalized, source.modifiers)) != tuple(map(_normalized, projected_line.modifiers)):
                saw_conflict = True
                continue
            evidence.append({"field": "modifiers", "result": "EXACT"})

        independent = any(
            item["field"] in {
                "service_date_472", "original_units_svc07", "modifiers"
            }
            for item in evidence
        )
        if independent:
            verified_candidates.append((source, evidence))

    if len(verified_candidates) == 1:
        selected, evidence = verified_candidates[0]
        return ServiceLineMatchDecision(
            "MATCHED", selected.line_item_id, selected.line_number,
            tuple(evidence), "UNIQUE_PROCEDURE_WITH_EXACT_CORROBORATION",
        )
    if len(verified_candidates) > 1:
        return ServiceLineMatchDecision("AMBIGUOUS", None, None, (), "MULTIPLE_LINES_HAVE_EXACT_CORROBORATION")
    if saw_conflict:
        return ServiceLineMatchDecision("REVIEW_REQUIRED", None, None, (), "AVAILABLE_LINE_ATTRIBUTES_CONFLICT")
    return ServiceLineMatchDecision("REVIEW_REQUIRED", None, None, (), "PROCEDURE_CODE_ONLY_IS_INSUFFICIENT")
