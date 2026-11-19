from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationInput,
    ClaimSegmentationResult,
)
from backend.app.modules.provider_preidr.services.A01_claim_intake.fhir_pos_parser import (
    VALID_CMS_POS_CODES,
    normalize_pos_code,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.service_code_taxonomy import (
    TAXONOMY_VERSION,
    classify_service_code,
)

SEGMENTATION_MODEL_VERSION = "a02-segment-dimensions-v2.0"


def segment_claim(claim_input: ClaimSegmentationInput) -> ClaimSegmentationResult:
    """Return independent service, care-setting, and financial classifications.

    Service classification remains unknown until a versioned taxonomy is approved.
    Financial classification remains unclassified until a threshold is approved.
    The legacy assigned_segment/confidence fields are retained for compatibility.
    """
    warnings: list[str] = []
    limitations: list[str] = []
    evidence: list[str] = []
    provenance: list[str] = []
    pos_values: set[str] = set()
    raw_pos_values: set[str] = set()
    pos_statuses: set[str] = set()
    categories: set[str] = set()
    all_codes_mapped = True

    primary_code = next(
        (line.service_code.strip() for line in claim_input.lines
         if line.service_code and line.service_code.strip()),
        None,
    )

    for line in claim_input.lines:
        code_result = classify_service_code(line.service_code)
        provenance.append(
            f"line {line.line_number}: code={code_result.code or 'missing'}; "
            f"status={code_result.status}; taxonomy={code_result.taxonomy_version}; "
            f"source={code_result.provenance}"
        )
        if code_result.status == "MAPPED":
            categories.add(code_result.category)
        else:
            all_codes_mapped = False
            if code_result.status in {"UNMAPPED", "UNSUPPORTED"}:
                limitations.append(
                    f"Service code {code_result.code} is {code_result.status.lower()}; no approved taxonomy mapping was applied."
                )

        raw = line.place_of_service_raw or line.place_of_service
        if raw and str(raw).strip():
            raw_pos_values.add(str(raw).strip())
        status = line.place_of_service_status
        if status is None:
            normalized, status = normalize_pos_code(line.place_of_service)
        elif status == "VALID":
            normalized, status = normalize_pos_code(line.place_of_service)
        else:
            normalized = None
        pos_statuses.add(status)
        if normalized:
            pos_values.add(normalized)

    if not claim_input.lines:
        limitations.append("No service lines were supplied for segmentation.")
    if not all_codes_mapped or not categories:
        service_category = "UNKNOWN"
        service_status = "UNMAPPED" if primary_code else "MISSING"
        limitations.append(
            f"Service category is not classified: approved service-code taxonomy is unavailable ({TAXONOMY_VERSION})."
        )
    elif len(categories) > 1:
        service_category = "MIXED"
        service_status = "MIXED"
    else:
        service_category = next(iter(categories))
        service_status = "MAPPED"

    if "CONFLICT" in pos_statuses or len(pos_values) > 1:
        care_setting = "CONFLICT"
        primary_pos = None
        limitations.append("Conflicting POS evidence exists across claim lines; no single care setting was selected.")
        warnings.append("POS_CONFLICT: conflicting service-line POS values were retained without selecting one.")
    elif len(pos_values) == 1:
        primary_pos = next(iter(pos_values))
        care_setting = VALID_CMS_POS_CODES.get(primary_pos, "UNKNOWN")
    else:
        primary_pos = None
        care_setting = "UNKNOWN"
        if "UNSUPPORTED" in pos_statuses:
            limitations.append("Unsupported POS evidence was retained but not classified.")
            warnings.append("POS_UNSUPPORTED: unsupported POS evidence was excluded from care-setting classification.")
        else:
            limitations.append("POS evidence is missing; care setting is unknown.")

    if len(pos_values) > 1:
        warnings.append("POS_VARIATION: multiple valid POS values occur across claim lines.")
    if primary_code:
        evidence.append(f"Primary reported service code {primary_code} (not taxonomy validated)")
    evidence.extend(
        f"POS {value} ({VALID_CMS_POS_CODES.get(value, 'CMS POS')})"
        for value in sorted(pos_values)
    )
    if claim_input.billed_amount is not None:
        evidence.append(f"Header billed amount ${claim_input.billed_amount:.2f}")
    elif any(line.billed_amount is not None for line in claim_input.lines):
        limitations.append("Header billed amount is missing; partial line totals were not used for financial classification.")

    limitations.append("Financial value category is NOT_CLASSIFIED because no approved high-dollar threshold is configured.")
    rationale = (
        "Service category and financial value are unclassified pending approved mappings and threshold. "
        f"Care setting: {care_setting}. Legacy assigned_segment is OTHER for compatibility only."
    )
    return ClaimSegmentationResult(
        claim_id=claim_input.claim_id,
        assigned_segment="OTHER",
        confidence=0.0,
        confidence_interpretation="UNCALIBRATED_HEURISTIC_NOT_A_PROBABILITY",
        matched_rules=["SEGMENTATION_UNCLASSIFIED_PENDING_APPROVED_RULES"],
        segment_rationale=rationale,
        line_count=len(claim_input.lines),
        primary_service_code=primary_code,
        primary_place_of_service=primary_pos,
        pos_status=("CONFLICT" if care_setting == "CONFLICT" else
                    "UNSUPPORTED" if "UNSUPPORTED" in pos_statuses else
                    "VALID" if primary_pos else "MISSING"),
        pos_raw=", ".join(sorted(raw_pos_values)) or None,
        evidence_used=evidence,
        limitations=list(dict.fromkeys(limitations)),
        warnings=list(dict.fromkeys(warnings)),
        model_version=SEGMENTATION_MODEL_VERSION,
        service_category=service_category,
        service_category_status=service_status,
        taxonomy_version=TAXONOMY_VERSION,
        mapping_provenance=provenance,
        care_setting=care_setting,
        pos_values=sorted(pos_values),
        pos_raw_values=sorted(raw_pos_values),
        financial_value_category="NOT_CLASSIFIED",
        financial_value_threshold=None,
    )
