from decimal import Decimal
from typing import Any

from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegment,
    ClaimSegmentationInput,
    ClaimSegmentationResult,
    SegmentLineInput,
)

SEGMENTATION_MODEL_VERSION = "a02-segment-rule-v1.1"
HIGH_DOLLAR_THRESHOLD = Decimal("5000.00")

# Medical Coding CPT taxonomy ranges
SURGICAL_CPT_MIN = 10000
SURGICAL_CPT_MAX = 69999
RADIOLOGY_CPT_MIN = 70000
RADIOLOGY_CPT_MAX = 79999
PATHOLOGY_CPT_MIN = 80000
PATHOLOGY_CPT_MAX = 89999
CARDIOLOGY_DIAG_MIN = 93000
CARDIOLOGY_DIAG_MAX = 93399
EMERGENCY_EM_CODES = {"99281", "99282", "99283", "99284", "99285"}
ROUTINE_OUTPATIENT_CODES = {
    "99202", "99203", "99204", "99205",
    "99211", "99212", "99213", "99214", "99215",
}


def _parse_cpt_int(code: str | None) -> int | None:
    if not code:
        return None
    cleaned = code.strip().upper()
    if cleaned.isdigit():
        return int(cleaned)
    return None


def segment_claim(claim_input: ClaimSegmentationInput) -> ClaimSegmentationResult:
    """
    ML-D1-03 Explainable Rule-Based Claim Segmentation.

    Evaluates clinical coding taxonomy (CPT/HCPCS), place of service,
    line count, and financial thresholds:
      - HIGH_DOLLAR_SURGICAL
      - MULTI_LINE_DIAGNOSTIC
      - EMERGENCY_E_AND_M
      - ROUTINE_OUTPATIENT
      - OTHER

    Classification Constraints:
      - EMERGENCY_E_AND_M strictly requires a valid Emergency E&M CPT code (99281-99285).
      - POS 23 (Hospital Emergency Room) alone does NOT classify non-E&M services
        (e.g. diagnostic radiology or cardiology) as Emergency E&M.
    """
    matched_rules: list[str] = []
    lines = claim_input.lines
    line_count = len(lines)
    total_billed = claim_input.billed_amount

    # Aggregate line billed if header billed is None
    if total_billed is None and lines:
        line_billeds = [l.billed_amount for l in lines if l.billed_amount is not None]
        if line_billeds:
            total_billed = sum(line_billeds)

    primary_code = lines[0].service_code.strip() if lines and lines[0].service_code else None
    primary_pos = lines[0].place_of_service.strip() if lines and lines[0].place_of_service else None

    # Audit service lines by clinical taxonomy
    diagnostic_count = 0
    surgical_count = 0
    emergency_em_count = 0
    routine_count = 0

    for line in lines:
        code_str = line.service_code.strip() if line.service_code else ""
        cpt_int = _parse_cpt_int(code_str)

        # EMERGENCY_E_AND_M strictly requires Emergency E&M CPT code 99281-99285
        if code_str in EMERGENCY_EM_CODES:
            emergency_em_count += 1

        if code_str in ROUTINE_OUTPATIENT_CODES:
            routine_count += 1

        if cpt_int is not None:
            if SURGICAL_CPT_MIN <= cpt_int <= SURGICAL_CPT_MAX:
                surgical_count += 1
            elif (
                (RADIOLOGY_CPT_MIN <= cpt_int <= RADIOLOGY_CPT_MAX)
                or (PATHOLOGY_CPT_MIN <= cpt_int <= PATHOLOGY_CPT_MAX)
                or (CARDIOLOGY_DIAG_MIN <= cpt_int <= CARDIOLOGY_DIAG_MAX)
            ):
                diagnostic_count += 1

    # -------------------------------------------------------------------------
    # Evaluation Rules Hierarchy
    # -------------------------------------------------------------------------
    assigned_segment: ClaimSegment
    confidence: float
    rationale: str

    # Rule 1: Multi-line Diagnostic (line count >= 2 and primarily diagnostic)
    if line_count >= 2 and diagnostic_count >= (line_count / 2):
        assigned_segment = "MULTI_LINE_DIAGNOSTIC"
        confidence = 0.95
        matched_rules.append(
            f"MULTI_LINE_DIAGNOSTIC: Claim has {line_count} lines, with {diagnostic_count} diagnostic imaging/pathology/cardiology lines."
        )
        rationale = (
            f"Claim satisfies multi-line diagnostic criteria ({line_count} lines, "
            f"{diagnostic_count} diagnostic services)."
        )

    # Rule 2: High Dollar Surgical
    elif surgical_count > 0 or (total_billed is not None and total_billed >= HIGH_DOLLAR_THRESHOLD and any(
        _parse_cpt_int(l.service_code) and SURGICAL_CPT_MIN <= _parse_cpt_int(l.service_code) <= SURGICAL_CPT_MAX
        for l in lines
    )):
        assigned_segment = "HIGH_DOLLAR_SURGICAL"
        confidence = 0.95 if (total_billed and total_billed >= HIGH_DOLLAR_THRESHOLD) else 0.85
        matched_rules.append(
            f"HIGH_DOLLAR_SURGICAL: Surgical CPT procedure detected (lines with surgery: {surgical_count}); "
            f"total billed: ${total_billed or 0:.2f}."
        )
        rationale = (
            f"Claim contains surgical procedure codes (CPT 10000-69999) with "
            f"billed amount of ${total_billed or 0:.2f}."
        )

    # Rule 3: Emergency E&M (Strictly requires emergency E&M CPT 99281-99285)
    elif emergency_em_count > 0 or (primary_code in EMERGENCY_EM_CODES):
        assigned_segment = "EMERGENCY_E_AND_M"
        confidence = 0.95
        matched_rules.append(
            f"EMERGENCY_E_AND_M: Emergency E&M CPT code {primary_code} identified (lines with emergency E&M: {emergency_em_count})."
        )
        rationale = (
            f"Claim service falls under Emergency Evaluation & Management "
            f"(code: {primary_code}, POS: {primary_pos})."
        )

    # Rule 4: Diagnostic Services (Radiology / Cardiology / Pathology, even in POS 23)
    elif diagnostic_count > 0:
        assigned_segment = "ROUTINE_OUTPATIENT"
        confidence = 0.85
        matched_rules.append(
            f"DIAGNOSTIC_OUTPATIENT: Diagnostic radiology/cardiology/pathology service ({primary_code}) "
            f"rendered in setting (POS: {primary_pos}). Diagnostic procedures in POS 23 retain clinical classification."
        )
        rationale = (
            f"Single-line diagnostic procedure ({primary_code}) classified under diagnostic/outpatient care "
            f"rather than Emergency E&M."
        )

    # Rule 5: Routine Outpatient E&M or Clinic
    elif routine_count > 0 or (primary_code in ROUTINE_OUTPATIENT_CODES) or (primary_pos in ("11", "22") and surgical_count == 0):
        assigned_segment = "ROUTINE_OUTPATIENT"
        confidence = 0.90 if primary_code in ROUTINE_OUTPATIENT_CODES else 0.80
        matched_rules.append(
            f"ROUTINE_OUTPATIENT: Routine office visit code ({primary_code}) or non-emergency outpatient POS ({primary_pos})."
        )
        rationale = (
            f"Claim identified as routine outpatient care (code: {primary_code}, POS: {primary_pos})."
        )

    else:
        assigned_segment = "OTHER"
        confidence = 0.50
        matched_rules.append("OTHER: Unclassified service code or missing taxonomy match.")
        rationale = "Service code or setting did not match predefined surgical, emergency, diagnostic, or outpatient rules."

    return ClaimSegmentationResult(
        claim_id=claim_input.claim_id,
        assigned_segment=assigned_segment,
        confidence=confidence,
        matched_rules=matched_rules,
        segment_rationale=rationale,
        line_count=line_count,
        primary_service_code=primary_code,
        primary_place_of_service=primary_pos,
        model_version=SEGMENTATION_MODEL_VERSION,
    )
