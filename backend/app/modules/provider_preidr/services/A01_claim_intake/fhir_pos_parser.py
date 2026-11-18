"""Deterministic FHIR R4 Place-of-Service (POS) extraction and CMS normalization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

POSStatus = Literal["VALID", "MISSING", "UNSUPPORTED", "CONFLICT"]

# Official CMS 2-digit Place of Service Code Set
VALID_CMS_POS_CODES: dict[str, str] = {
    "01": "Pharmacy",
    "02": "Telehealth Provided Other than in Patient's Home",
    "03": "School",
    "04": "Homeless Shelter",
    "05": "Indian Health Service Free-standing Facility",
    "06": "Indian Health Service Provider-based Facility",
    "07": "Tribal 638 Free-standing Facility",
    "08": "Tribal 638 Provider-based Facility",
    "09": "Prison/Correctional Facility",
    "10": "Telehealth Provided in Patient's Home",
    "11": "Office",
    "12": "Home",
    "13": "Assisted Living Facility",
    "14": "Group Home",
    "15": "Mobile Unit",
    "16": "Temporary Lodging",
    "17": "Walk-in Retail Health Clinic",
    "18": "Place of Employment-Worksite",
    "19": "Off Campus-Outpatient Hospital",
    "20": "Urgent Care Facility",
    "21": "Inpatient Hospital",
    "22": "On Campus-Outpatient Hospital",
    "23": "Emergency Room - Hospital",
    "24": "Ambulatory Surgical Center",
    "25": "Birthing Center",
    "26": "Military Treatment Facility",
    "27": "Outreach Site / Street",
    "31": "Skilled Nursing Facility",
    "32": "Nursing Facility",
    "33": "Custodial Care Facility",
    "34": "Hospice",
    "41": "Ambulance - Land",
    "42": "Ambulance - Air or Water",
    "49": "Independent Clinic",
    "50": "Federally Qualified Health Center",
    "51": "Inpatient Psychiatric Facility",
    "52": "Psychiatric Facility-Partial Hospitalization",
    "53": "Community Mental Health Center",
    "54": "Intermediate Care Facility/Individuals with Intellectual Disabilities",
    "55": "Residential Substance Abuse Treatment Facility",
    "56": "Psychiatric Residential Treatment Center",
    "57": "Non-residential Substance Abuse Treatment Facility",
    "58": "Non-residential Opioid Treatment Facility",
    "60": "Mass Immunization Center",
    "61": "Comprehensive Inpatient Rehabilitation Facility",
    "62": "Comprehensive Outpatient Rehabilitation Facility",
    "65": "End-Stage Renal Disease Treatment Facility",
    "66": "Programs of All-Inclusive Care for the Elderly (PACE) Center",
    "71": "Public Health Clinic",
    "72": "Rural Health Clinic",
    "81": "Independent Laboratory",
    "99": "Other Place of Service",
}


@dataclass(frozen=True)
class ExtractedPOSResult:
    """Normalized Place of Service outcome without silent fabrication."""

    normalized_code: str | None
    raw_value: str | None
    status: POSStatus


def normalize_pos_code(raw_code: str | None) -> tuple[str | None, POSStatus]:
    """Normalize a single POS token against CMS 2-digit codes."""
    if raw_code is None:
        return None, "MISSING"
    cleaned = str(raw_code).strip()
    if not cleaned:
        return None, "MISSING"

    candidate = cleaned
    if candidate.isdigit():
        num = int(candidate)
        if 1 <= num <= 99:
            candidate = f"{num:02d}"

    if candidate in VALID_CMS_POS_CODES:
        return candidate, "VALID"
    return None, "UNSUPPORTED"


def _collect_item_pos_candidates(item: dict[str, Any]) -> list[str]:
    """Gather explicit POS candidates from supported FHIR R4 Claim.item structures."""
    candidates: list[str] = []

    loc = item.get("locationCodeableConcept")
    if isinstance(loc, dict):
        coding = loc.get("coding")
        if isinstance(coding, list):
            for entry in coding:
                if isinstance(entry, dict) and entry.get("code") is not None:
                    val = str(entry["code"]).strip()
                    if val:
                        candidates.append(val)
        if not candidates and loc.get("text") is not None:
            txt = str(loc["text"]).strip()
            if txt:
                candidates.append(txt)

    # Support explicit FHIR POS extensions if provided on the item
    extensions = item.get("extension")
    if isinstance(extensions, list):
        for ext in extensions:
            if not isinstance(ext, dict):
                continue
            url = str(ext.get("url") or "").lower()
            if "placeofservice" not in url and "place-of-service" not in url and not url.endswith("/pos"):
                continue
            if ext.get("valueCode") is not None:
                val = str(ext["valueCode"]).strip()
                if val:
                    candidates.append(val)
            elif ext.get("valueString") is not None:
                val = str(ext["valueString"]).strip()
                if val:
                    candidates.append(val)
            elif isinstance(ext.get("valueCoding"), dict) and ext["valueCoding"].get("code") is not None:
                val = str(ext["valueCoding"]["code"]).strip()
                if val:
                    candidates.append(val)
            elif isinstance(ext.get("valueCodeableConcept"), dict):
                vcc = ext["valueCodeableConcept"]
                if isinstance(vcc.get("coding"), list):
                    for entry in vcc["coding"]:
                        if isinstance(entry, dict) and entry.get("code") is not None:
                            val = str(entry["code"]).strip()
                            if val:
                                candidates.append(val)

    # Support explicit direct alias only if provided in raw item payload
    for key in ("placeOfService", "place_of_service"):
        if item.get(key) is not None:
            val = str(item[key]).strip()
            if val:
                candidates.append(val)

    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique.append(c)
    return unique


def extract_pos_from_item_dict(item: dict[str, Any]) -> ExtractedPOSResult:
    """
    Extract and normalize Place of Service from a FHIR Claim.item dict.

    If multiple conflicting POS values exist on the same line, does not choose one
    silently; returns normalized_code=None and status='CONFLICT'.
    """
    raw_candidates = _collect_item_pos_candidates(item)
    if not raw_candidates:
        return ExtractedPOSResult(normalized_code=None, raw_value=None, status="MISSING")

    if len(raw_candidates) == 1:
        norm, status = normalize_pos_code(raw_candidates[0])
        return ExtractedPOSResult(
            normalized_code=norm,
            raw_value=raw_candidates[0],
            status=status,
        )

    # Multiple candidate strings: check whether they normalize to different codes
    resolved: list[tuple[str | None, POSStatus, str]] = [
        (*normalize_pos_code(c), c) for c in raw_candidates
    ]
    valid_codes = {norm for norm, st, _ in resolved if st == "VALID" and norm is not None}
    has_unsupported = any(st == "UNSUPPORTED" for _, st, _ in resolved)

    if len(valid_codes) == 1 and not has_unsupported:
        # Equivalents like "11" and "011" agree cleanly
        norm_code = next(iter(valid_codes))
        return ExtractedPOSResult(
            normalized_code=norm_code,
            raw_value=raw_candidates[0],
            status="VALID",
        )

    return ExtractedPOSResult(
        normalized_code=None,
        raw_value=", ".join(raw_candidates),
        status="CONFLICT",
    )

