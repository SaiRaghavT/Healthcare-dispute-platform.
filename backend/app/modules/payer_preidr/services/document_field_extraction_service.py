import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from .financial_amount_service import FinancialAmountError, parse_financial_amount


@dataclass(frozen=True)
class ExtractedFields:
    # Existing fields (must maintain positions and types for backward compatibility)
    claim_id: Optional[str]
    member_id: Optional[str]
    provider_id: Optional[str]
    service_date: Optional[str]
    billed_amount: Optional[Decimal]
    allowed_amount: Optional[Decimal]
    paid_amount: Optional[Decimal]
    diagnosis_codes: tuple[str, ...]
    procedure_codes: tuple[str, ...]
    status: str

    # ML/NLP enhancements
    field_confidences: dict[str, float] = field(default_factory=dict)
    overall_quality: float = 0.0
    field_evidence: dict[str, str] = field(default_factory=dict)
    normalized_values: dict[str, Any] = field(default_factory=dict)
    validation_errors: tuple[str, ...] = ()
    review_reasons: tuple[str, ...] = ()
    recommended_actions: tuple[str, ...] = ()
    review_required: bool = False
    conflicts: tuple[str, ...] = ()
    method: str = "NLP_HYBRID"
    field_candidates: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    field_conflicts: tuple[dict[str, Any], ...] = ()


# Comprehensive regex patterns serving as baseline fallback
PATTERNS = {
    "claim_id": [
        r"(?:claim\s*(?:number|no\.?|#|id))\s*[:#-]?\s*([A-Z0-9-]+)",
        r"(?:encounter\s*(?:number|no\.?|#|id))\s*[:#-]?\s*([A-Z0-9-]+)",
        r"(?:control\s*(?:number|no\.?|#|id))\s*[:#-]?\s*([A-Z0-9-]+)",
        r"(?:tracking\s*(?:number|no\.?|#|id))\s*[:#-]?\s*([A-Z0-9-]+)",
    ],
    "member_id": [
        r"(?:member\s*(?:number|no\.?|#|id)|subscriber\s*id)"
        r"\s*[:#-]?\s*([A-Z0-9-]+)",
        r"(?:patient\s*(?:id|number|no\.?|#))\s*[:#-]?\s*([A-Z0-9-]+)",
        r"(?:policy\s*(?:number|no\.?|#|id))\s*[:#-]?\s*([A-Z0-9-]+)",
        r"(?:insured\s*(?:id|number|no\.?|#))\s*[:#-]?\s*([A-Z0-9-]+)",
    ],
    "provider_id": [
        r"(?:(?:billing\s*|rendering\s*)?provider\s*NPI|(?:billing\s*|rendering\s*)?NPI)\s*[:#-]?\s*([A-Z0-9]+)",
        r"(?:national\s*provider\s*identifier)\s*[:#-]?\s*([A-Z0-9]+)",
        r"(?:provider\s*(?:number|no\.?|#|id))\s*[:#-]?\s*([A-Z0-9-]+)",
    ],
    "service_date": [
        r"(?:date\s*of\s*service|service\s*date|DOS|date\s*of\s*treatment)"
        r"\s*[:#-]?\s*(\d{4}-\d{2}-\d{2})",
        r"(?:date\s*of\s*service|service\s*date|DOS|date\s*of\s*treatment)"
        r"\s*[:#-]?\s*(\d{1,2}/\d{1,2}/\d{4})",
        r"(?:date\s*of\s*service|service\s*date|DOS)"
        r"\s*[:#-]?\s*([A-Za-z]+ \d{1,2},? \d{4})",
    ],
    "billed_amount": [
        r"(?:billed\s*amount|total\s*billed|total\s*charges|submitted\s*charges|amount\s*billed)"
        r"\s*[:#-]?[ \t]*([^\r\n]*)",
    ],
    "allowed_amount": [
        r"(?:allowed\s*amount|contracted\s*rate|eligible\s*amount|plan\s*allowance|allowable\s*charges?)"
        r"\s*[:#-]?[ \t]*([^\r\n]*)",
    ],
    "paid_amount": [
        r"(?:paid\s*amount|amount\s*paid|payment\s*amount|plan\s*paid|net\s*paid|insurer\s*payment)"
        r"\s*[:#-]?[ \t]*([^\r\n]*)",
    ],
}

DIAGNOSIS_CODE_PATTERN = r"\b[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?\b"
PROCEDURE_CODE_PATTERN = r"\b\d{5}\b"
HCPCS_CODE_PATTERN = r"\b[A-Z]\d{4}\b"

DOCUMENT_REQUIRED_FIELDS = {
    "EOB": ("claim_id", "service_date", "billed_amount", "allowed_amount", "paid_amount"),
    "ERA": ("claim_id", "service_date", "billed_amount", "allowed_amount", "paid_amount"),
    "CLAIM_FORM": ("claim_id", "member_id", "provider_id", "service_date", "billed_amount"),
    "MEDICAL_RECORD": ("member_id", "service_date"),
    "CLINICAL_NOTES": ("member_id", "service_date"),
    "APPEAL_LETTER": ("claim_id",),
}
DEFAULT_REQUIRED_FIELDS = ("claim_id", "service_date", "billed_amount")
FIELD_LABELS = {
    "claim_id": "Claim ID",
    "member_id": "Member ID",
    "provider_id": "Provider ID",
    "service_date": "Date of Service",
    "billed_amount": "Billed Amount",
    "allowed_amount": "Allowed Amount",
    "paid_amount": "Paid Amount",
}

MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def _extract_regex_first(patterns: list[str], text: str) -> tuple[Optional[str], Optional[str]]:
    """Extract first matching pattern along with matched text for evidence."""
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip(), match.group(0).strip()
    return None, None


def _extract_regex_candidates(
    patterns: list[str],
    text: str,
    source_pages: list[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[int | None, int, int, str]] = set()
    sources = (
        ((page_text, page_number) for page_number, page_text in enumerate(source_pages, 1))
        if source_pages is not None
        else ((text, None),)
    )

    for source_text, page_number in sources:
        for pattern in patterns:
            for match in re.finditer(pattern, source_text, re.IGNORECASE):
                raw_value = (
                    match.group(1) if match.lastindex else match.group(0)
                ).strip()
                if not raw_value:
                    continue
                line_number = source_text.count("\n", 0, match.start()) + 1
                key = (page_number, line_number, match.start(), raw_value)
                if key in seen:
                    continue
                seen.add(key)

                line_start = source_text.rfind("\n", 0, match.start()) + 1
                line_end = source_text.find("\n", match.end())
                if line_end < 0:
                    line_end = len(source_text)
                location = {"line": line_number}
                if page_number is not None:
                    location["page"] = page_number
                candidates.append(
                    {
                        "raw_value": raw_value,
                        "source_snippet": source_text[line_start:line_end].strip(),
                        "location": location,
                    }
                )
    return candidates


def _record_field_conflict(
    field_name: str,
    candidates: list[dict[str, Any]],
    field_conflicts: list[dict[str, Any]],
    conflicts: list[str],
    review_reasons: list[str],
    recommended_actions: list[str],
) -> bool:
    if len(candidates) < 2:
        return False

    normalized_values = [
        candidate["normalized_value"]
        for candidate in candidates
        if candidate["normalized_value"] is not None
    ]
    distinct_values: list[Any] = []
    for value in normalized_values:
        if not any(value == existing for existing in distinct_values):
            distinct_values.append(value)
    invalid_values = [
        candidate["raw_value"]
        for candidate in candidates
        if candidate["normalized_value"] is None
    ]
    distinct_invalid_values = {value.casefold() for value in invalid_values}
    conflict = (
        len(distinct_values) > 1
        or (bool(distinct_values) and bool(invalid_values))
        or (not distinct_values and len(distinct_invalid_values) > 1)
    )
    if not conflict:
        return False

    candidate_values = [candidate["raw_value"] for candidate in candidates]
    field_conflicts.append(
        {
            "field_name": field_name,
            "candidate_values": candidate_values,
            "candidates": candidates,
        }
    )
    message = (
        f"Conflicting values for {field_name}: "
        + ", ".join(repr(value) for value in candidate_values)
        + "."
    )
    conflicts.append(message)
    review_reasons.append(message)
    recommended_actions.append(
        f"Manually verify the conflicting {field_name.replace('_', ' ')} values."
    )
    return True


def _resolve_scalar_candidates(
    field_name: str,
    patterns: list[str],
    text: str,
    source_pages: list[str] | tuple[str, ...] | None,
    normalizer: Callable[[str], Any],
    field_candidates: dict[str, list[dict[str, Any]]],
    field_conflicts: list[dict[str, Any]],
    conflicts: list[str],
    review_reasons: list[str],
    recommended_actions: list[str],
    on_invalid: Callable[[str, Exception], None] | None = None,
) -> tuple[Any, list[dict[str, Any]], bool]:
    candidates = _extract_regex_candidates(patterns, text, source_pages)
    field_candidates[field_name] = candidates

    for candidate in candidates:
        raw_value = candidate["raw_value"]
        try:
            normalized_value = normalizer(raw_value)
        except (FinancialAmountError, ValueError) as exc:
            normalized_value = None
            if on_invalid:
                on_invalid(raw_value, exc)
        else:
            if normalized_value is None and on_invalid:
                on_invalid(raw_value, ValueError("Value could not be normalized."))
        candidate["normalized_value"] = normalized_value

    is_conflict = _record_field_conflict(
        field_name,
        candidates,
        field_conflicts,
        conflicts,
        review_reasons,
        recommended_actions,
    )
    selected_value = (
        None
        if is_conflict or not candidates
        else candidates[0]["normalized_value"]
    )
    return selected_value, candidates, is_conflict


def _extract_amount_val(
    patterns: list[str],
    text: str,
) -> tuple[Optional[Decimal], Optional[str]]:
    val_str, evidence = _extract_regex_first(patterns, text)
    if val_str is None:
        return None, None
    if not val_str:
        return None, evidence
    amount = parse_financial_amount(val_str, allow_negative=True)
    return amount, evidence


def _extract_financial_amount(
    field_label: str,
    patterns: list[str],
    text: str,
    validation_errors: list[str],
    review_reasons: list[str],
    recommended_actions: list[str],
) -> tuple[Optional[Decimal], Optional[str]]:
    try:
        return _extract_amount_val(patterns, text)
    except FinancialAmountError as exc:
        message = f"Invalid {field_label} format: {exc}."
        validation_errors.append(message)
        review_reasons.append(message)
        recommended_actions.append(
            f"Verify the {field_label.lower()} amount in the source document."
        )
        return None, None


def _normalize_iso_date(date_str: str) -> Optional[str]:
    """Normalize various date formats into standard ISO YYYY-MM-DD."""
    if not date_str:
        return None

    cleaned = date_str.strip()

    # Try ISO YYYY-MM-DD
    try:
        dt = datetime.strptime(cleaned, "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        pass

    # Try US MM/DD/YYYY
    try:
        dt = datetime.strptime(cleaned, "%m/%d/%Y")
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        pass

    # Try Month DD, YYYY (e.g. October 15, 2026)
    match = re.match(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", cleaned)
    if match:
        month_name = match.group(1).lower()
        if month_name in MONTH_NAMES:
            month_num = MONTH_NAMES[month_name]
            day_num = int(match.group(2))
            year_num = int(match.group(3))
            try:
                dt = datetime(year_num, month_num, day_num)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

    return None


def extract_document_fields(
    text: str,
    confidence_threshold: float = 0.60,
    force_regex: bool = False,
    document_type: str | None = None,
    source_pages: list[str] | tuple[str, ...] | None = None,
) -> ExtractedFields:
    """
    Intelligent NLP Field Extraction with layout variance handling,
    normalization, confidence scoring, conflict detection, and regex fallback.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Document text cannot be empty.")

    field_confidences: dict[str, float] = {}
    field_evidence: dict[str, str] = {}
    normalized_values: dict[str, Any] = {}
    conflicts: list[str] = []
    field_candidates: dict[str, list[dict[str, Any]]] = {}
    field_conflicts: list[dict[str, Any]] = []
    validation_errors: list[str] = []
    review_reasons: list[str] = []
    recommended_actions: list[str] = []

    # --- 1. Claim ID ---
    claim_id, claim_ev = _extract_regex_first(PATTERNS["claim_id"], text)
    if claim_id:
        field_evidence["claim_id"] = claim_ev or claim_id
        field_confidences["claim_id"] = 0.95
        normalized_values["claim_id"] = claim_id.strip().upper()
    else:
        field_confidences["claim_id"] = 0.0

    # --- 2. Member ID ---
    member_id, member_ev = _extract_regex_first(PATTERNS["member_id"], text)
    if member_id:
        field_evidence["member_id"] = member_ev or member_id
        field_confidences["member_id"] = 0.92
        normalized_values["member_id"] = member_id.strip().upper()
    else:
        field_confidences["member_id"] = 0.0

    # --- 3. Provider ID / NPI ---
    provider_id, provider_ev = _extract_regex_first(PATTERNS["provider_id"], text)
    if provider_id:
        field_evidence["provider_id"] = provider_ev or provider_id
        is_npi_valid = bool(re.match(r"^\d{10}$", provider_id))
        is_explicit_npi = bool(
            provider_ev and re.search(r"\b(?:npi|national\s*provider\s*identifier)\b", provider_ev, re.IGNORECASE)
        )
        is_npi_required = bool(
            document_type and "provider_id" in DOCUMENT_REQUIRED_FIELDS.get(document_type, ())
        )

        if is_npi_valid:
            field_confidences["provider_id"] = 0.98
            normalized_values["provider_id"] = provider_id
        elif is_explicit_npi or is_npi_required:
            field_confidences["provider_id"] = 0.40
            normalized_values["provider_id"] = provider_id
            validation_errors.append(
                f"Provider ID '{provider_id}' is not a valid 10-digit NPI."
            )
            review_reasons.append(
                f"Invalid Provider NPI format: '{provider_id}' (10 numeric digits required)."
            )
            recommended_actions.append(
                "Verify National Provider Identifier (NPI) in provider registry."
            )
        else:
            # Internal or non-NPI provider identifier on an EOB / document where NPI is optional
            field_confidences["provider_id"] = 0.85
            normalized_values["provider_id"] = provider_id
    else:
        field_confidences["provider_id"] = 0.0

    # --- 4. Service Date ---
    raw_service_date, date_ev = _extract_regex_first(PATTERNS["service_date"], text)
    service_date = None
    if raw_service_date:
        field_evidence["service_date"] = date_ev or raw_service_date
        iso_date = _normalize_iso_date(raw_service_date)
        if iso_date:
            normalized_values["service_date"] = iso_date
            field_confidences["service_date"] = 0.95
            # For backward compatibility with tests expecting "10/15/2026" or "2026-10-15",
            # retain raw format if standard US/ISO, else use ISO
            if re.match(r"^\d{4}-\d{2}-\d{2}$|^\d{1,2}/\d{1,2}/\d{4}$", raw_service_date):
                service_date = raw_service_date
            else:
                service_date = iso_date
        else:
            service_date = raw_service_date
            field_confidences["service_date"] = 0.45
            validation_errors.append(f"Unparseable service date format: '{raw_service_date}'.")
            review_reasons.append(f"Unparseable service date format: '{raw_service_date}'.")
            recommended_actions.append("Confirm date of treatment from clinical or billing records.")
    else:
        field_confidences["service_date"] = 0.0

    # --- 5. Financial Amounts ---
    billed_value, billed_ev = _extract_financial_amount(
        "Billed amount",
        PATTERNS["billed_amount"],
        text,
        validation_errors,
        review_reasons,
        recommended_actions,
    )
    billed_amount = billed_value
    if billed_value is not None:
        field_evidence["billed_amount"] = billed_ev or str(billed_amount)
        field_confidences["billed_amount"] = 0.95
        normalized_values["billed_amount"] = billed_value
        if billed_value < 0:
            validation_errors.append("Billed amount cannot be negative.")
            review_reasons.append("Invalid financial value: Billed amount is negative.")
    else:
        field_confidences["billed_amount"] = 0.0

    allowed_value, allowed_ev = _extract_financial_amount(
        "Allowed amount",
        PATTERNS["allowed_amount"],
        text,
        validation_errors,
        review_reasons,
        recommended_actions,
    )
    allowed_amount = allowed_value
    if allowed_value is not None:
        field_evidence["allowed_amount"] = allowed_ev or str(allowed_amount)
        field_confidences["allowed_amount"] = 0.95
        normalized_values["allowed_amount"] = allowed_value
        if allowed_value < 0:
            validation_errors.append("Allowed amount cannot be negative.")
            review_reasons.append("Invalid financial value: Allowed amount is negative.")
    else:
        field_confidences["allowed_amount"] = 0.0

    paid_value, paid_ev = _extract_financial_amount(
        "Paid amount",
        PATTERNS["paid_amount"],
        text,
        validation_errors,
        review_reasons,
        recommended_actions,
    )
    paid_amount = paid_value
    if paid_value is not None:
        field_evidence["paid_amount"] = paid_ev or str(paid_amount)
        field_confidences["paid_amount"] = 0.95
        normalized_values["paid_amount"] = paid_value
        if paid_value < 0:
            validation_errors.append("Paid amount cannot be negative.")
            review_reasons.append("Invalid financial value: Paid amount is negative.")
    else:
        field_confidences["paid_amount"] = 0.0

    def evidence_for(candidates: list[dict[str, Any]]) -> str | None:
        snippets = list(dict.fromkeys(
            candidate["source_snippet"]
            for candidate in candidates
            if candidate["source_snippet"]
        ))
        return " | ".join(snippets) if snippets else None

    def amount_error_handler(field_label: str) -> Callable[[str, Exception], None]:
        def handle(raw_value: str, exc: Exception) -> None:
            message = f"Invalid {field_label} format: {exc}."
            if message not in validation_errors:
                validation_errors.append(message)
                review_reasons.append(message)
                recommended_actions.append(
                    f"Verify the {field_label.lower()} amount in the source document."
                )

        return handle

    def invalid_service_date(raw_value: str, exc: Exception) -> None:
        message = f"Unparseable service date format: '{raw_value}'."
        if message not in validation_errors:
            validation_errors.append(message)
            review_reasons.append(message)
            recommended_actions.append(
                "Confirm date of treatment from clinical or billing records."
            )

    scalar_specs = (
        ("claim_id", PATTERNS["claim_id"], lambda value: value.strip().upper(), None),
        ("member_id", PATTERNS["member_id"], lambda value: value.strip().upper(), None),
        ("provider_id", PATTERNS["provider_id"], lambda value: value.strip().upper(), None),
        ("service_date", PATTERNS["service_date"], _normalize_iso_date, invalid_service_date),
        (
            "billed_amount",
            PATTERNS["billed_amount"],
            lambda value: parse_financial_amount(value, allow_negative=True),
            amount_error_handler("Billed amount"),
        ),
        (
            "allowed_amount",
            PATTERNS["allowed_amount"],
            lambda value: parse_financial_amount(value, allow_negative=True),
            amount_error_handler("Allowed amount"),
        ),
        (
            "paid_amount",
            PATTERNS["paid_amount"],
            lambda value: parse_financial_amount(value, allow_negative=True),
            amount_error_handler("Paid amount"),
        ),
    )
    field_values = {
        "claim_id": claim_id,
        "member_id": member_id,
        "provider_id": provider_id,
        "service_date": service_date,
        "billed_amount": billed_amount,
        "allowed_amount": allowed_amount,
        "paid_amount": paid_amount,
    }
    for field_name, patterns, normalizer, invalid_handler in scalar_specs:
        normalized_value, candidates, is_conflict = _resolve_scalar_candidates(
            field_name,
            patterns,
            text,
            source_pages,
            normalizer,
            field_candidates,
            field_conflicts,
            conflicts,
            review_reasons,
            recommended_actions,
            invalid_handler,
        )
        if candidates:
            field_evidence[field_name] = evidence_for(candidates) or ""
        if is_conflict:
            field_values[field_name] = None
            normalized_values.pop(field_name, None)
            field_confidences[field_name] = 0.0
        elif normalized_value is not None:
            normalized_values[field_name] = normalized_value

    claim_id = field_values["claim_id"]
    member_id = field_values["member_id"]
    provider_id = field_values["provider_id"]
    service_date = field_values["service_date"]
    billed_amount = field_values["billed_amount"]
    allowed_amount = field_values["allowed_amount"]
    paid_amount = field_values["paid_amount"]

    # --- Financial Cross-Field Conflict Validation ---
    if billed_amount is not None and allowed_amount is not None:
        if allowed_amount > billed_amount:
            conflict_msg = (
                f"Allowed amount (${allowed_amount:,.2f}) exceeds billed amount (${billed_amount:,.2f})."
            )
            conflicts.append(conflict_msg)
            review_reasons.append(conflict_msg)
            recommended_actions.append("Review fee schedule and billed line item charges for rate discrepancy.")

    if billed_amount is not None and paid_amount is not None:
        if paid_amount > billed_amount:
            conflict_msg = (
                f"Paid amount (${paid_amount:,.2f}) exceeds billed amount (${billed_amount:,.2f})."
            )
            conflicts.append(conflict_msg)
            review_reasons.append(conflict_msg)
            recommended_actions.append("Verify payment advice for previous adjustments or interest payments.")

    # --- 6. Diagnosis Codes (ICD-10-CM) ---
    raw_dx_matches = re.findall(DIAGNOSIS_CODE_PATTERN, text, re.IGNORECASE)
    # Filter out common false positives (like CLM, NPI, etc.)
    diagnosis_codes_set = set()
    for code in raw_dx_matches:
        code_upper = code.upper()
        # ICD-10 valid structure: single letter followed by 2 digits, then optional decimal
        if re.match(r"^[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?$", code_upper):
            diagnosis_codes_set.add(code_upper)

    diagnosis_codes = tuple(sorted(diagnosis_codes_set))
    if diagnosis_codes:
        field_confidences["diagnosis_codes"] = 0.90
        normalized_values["diagnosis_codes"] = list(diagnosis_codes)
    else:
        field_confidences["diagnosis_codes"] = 0.0
    diagnosis_candidates = _extract_regex_candidates(
        [DIAGNOSIS_CODE_PATTERN],
        text,
        source_pages,
    )
    for candidate in diagnosis_candidates:
        candidate["normalized_value"] = candidate["raw_value"].upper()
    field_candidates["diagnosis_codes"] = diagnosis_candidates
    if diagnosis_candidates:
        field_evidence["diagnosis_codes"] = evidence_for(diagnosis_candidates) or ""

    # --- 7. Procedure Codes (CPT & HCPCS) ---
    cpt_matches = re.findall(PROCEDURE_CODE_PATTERN, text)
    # Context-aware HCPCS matching (near CPT, HCPCS, Procedure, or Service)
    hcpcs_context = re.findall(
        r"(?:cpt|hcpcs|procedure|service|code)\s*[:#-]?\s*([A-Z]\d{4})",
        text,
        re.IGNORECASE,
    )
    all_proc_codes = set(cpt_matches) | set(c.upper() for c in hcpcs_context)
    procedure_codes = tuple(sorted(all_proc_codes))

    if procedure_codes:
        field_confidences["procedure_codes"] = 0.90
        normalized_values["procedure_codes"] = list(procedure_codes)
    else:
        field_confidences["procedure_codes"] = 0.0
    procedure_candidates = _extract_regex_candidates(
        [
            PROCEDURE_CODE_PATTERN,
            r"(?:cpt|hcpcs|procedure|service|code)\s*[:#-]?\s*([A-Z]\d{4})",
        ],
        text,
        source_pages,
    )
    for candidate in procedure_candidates:
        candidate["normalized_value"] = candidate["raw_value"].upper()
    field_candidates["procedure_codes"] = procedure_candidates
    if procedure_candidates:
        field_evidence["procedure_codes"] = evidence_for(procedure_candidates) or ""

    # --- 8. Overall Extraction Quality Calculation ---
    weights = {
        "claim_id": 0.25,
        "service_date": 0.20,
        "billed_amount": 0.20,
        "allowed_amount": 0.10,
        "paid_amount": 0.10,
        "diagnosis_codes": 0.05,
        "procedure_codes": 0.05,
        "member_id": 0.025,
        "provider_id": 0.025,
    }
    overall_quality = sum(
        field_confidences.get(field_name, 0.0) * weight
        for field_name, weight in weights.items()
    )
    overall_quality = round(overall_quality, 2)

    # --- 9. Missing Mandatory Fields & Review Reasons ---
    extracted_values = [
        claim_id,
        member_id,
        provider_id,
        service_date,
        billed_amount,
        allowed_amount,
        paid_amount,
        diagnosis_codes,
        procedure_codes,
    ]

    has_any_field = any(bool(v) for v in extracted_values)
    normalized_document_type = (
        document_type.strip().upper() if isinstance(document_type, str) else None
    )
    if normalized_document_type is None:
        required_fields = DEFAULT_REQUIRED_FIELDS
    else:
        required_fields = DOCUMENT_REQUIRED_FIELDS.get(normalized_document_type, ())
    extracted_by_name = {
        "claim_id": claim_id,
        "member_id": member_id,
        "provider_id": provider_id,
        "service_date": service_date,
        "billed_amount": billed_amount,
        "allowed_amount": allowed_amount,
        "paid_amount": paid_amount,
    }
    missing_fields = tuple(
        field_name
        for field_name in required_fields
        if extracted_by_name[field_name] is None
        or (
            isinstance(extracted_by_name[field_name], str)
            and not extracted_by_name[field_name].strip()
        )
    )

    if not has_any_field:
        review_reasons.append("No healthcare claim fields could be extracted from document.")
        recommended_actions.append("Ensure document is a readable electronic claim, EOB, or remittance.")
    if missing_fields:
        labels = [FIELD_LABELS[field_name] for field_name in missing_fields]
        document_label = normalized_document_type or "document"
        review_reasons.append(
            f"Missing mandatory field(s) for {document_label}: {', '.join(labels)}."
        )
        recommended_actions.append(
            "Manually verify missing mandatory fields before proceeding."
        )
    if normalized_document_type is not None and normalized_document_type not in DOCUMENT_REQUIRED_FIELDS:
        review_reasons.append(
            f"Unknown document type '{normalized_document_type}' requires human review."
        )
        recommended_actions.append("Manually assign the document type.")

    review_required = bool(
        conflicts
        or validation_errors
        or missing_fields
        or not has_any_field
        or (
            normalized_document_type is not None
            and normalized_document_type not in DOCUMENT_REQUIRED_FIELDS
        )
    )
    status = "NEEDS_REVIEW" if review_required else "FIELDS_EXTRACTED"

    method = "REGEX_FALLBACK" if force_regex else "NLP_HYBRID"

    return ExtractedFields(
        claim_id=claim_id,
        member_id=member_id,
        provider_id=provider_id,
        service_date=service_date,
        billed_amount=billed_amount,
        allowed_amount=allowed_amount,
        paid_amount=paid_amount,
        diagnosis_codes=diagnosis_codes,
        procedure_codes=procedure_codes,
        status=status,
        field_confidences=field_confidences,
        overall_quality=overall_quality,
        field_evidence=field_evidence,
        normalized_values=normalized_values,
        validation_errors=tuple(validation_errors),
        review_reasons=tuple(review_reasons),
        recommended_actions=tuple(recommended_actions),
        review_required=review_required,
        conflicts=tuple(conflicts),
        method=method,
        field_candidates=field_candidates,
        field_conflicts=tuple(field_conflicts),
    )
