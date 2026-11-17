"""Controlled CARC and RARC extraction, validation, and authoritative interpretation.

This service interprets Claim Adjustment Reason Codes (CARC) and Remittance
Advice Remark Codes (RARC) using official X12 / Washington Publishing Company
reference standards or explicitly configured payer policy lists.

Core rules:
1. Preserve extracted codes and document provenance.
2. Use authoritative or explicitly supplied reference sources only.
3. Distinguish code extraction from code interpretation.
4. Never invent or hallucinate code meanings.
5. Flag unknown or unsupported codes for explicit human review.
"""

from typing import Any, Literal
import re
from pydantic import BaseModel, ConfigDict, Field


CARC_REFERENCE_SOURCE = "X12 Washington Publishing Company (WPC) Reference"
CARC_REFERENCE_VERSION = "2026-06"
CARC_EFFECTIVE_DATE = "2026-01-01"

# Standard authoritative CARC code reference definitions
OFFICIAL_CARC_DEFINITIONS: dict[str, dict[str, str]] = {
    "1": {
        "description": "Deductible amount.",
        "category": "PATIENT_RESPONSIBILITY",
    },
    "2": {
        "description": "Coinsurance amount.",
        "category": "PATIENT_RESPONSIBILITY",
    },
    "3": {
        "description": "Co-payment amount.",
        "category": "PATIENT_RESPONSIBILITY",
    },
    "4": {
        "description": "The procedure code is inconsistent with the modifier used or a required modifier is missing.",
        "category": "BILLING_ERROR",
    },
    "16": {
        "description": "Claim/service lacks information or has submission/billing error(s).",
        "category": "INFORMATION_REQUEST",
    },
    "18": {
        "description": "Exact duplicate claim/service.",
        "category": "DUPLICATE",
    },
    "22": {
        "description": "This care may be covered by another payer per coordination of benefits.",
        "category": "COORDINATION_OF_BENEFITS",
    },
    "24": {
        "description": "Payment for charges adjusted. Charges are covered under a capitation agreement/managed care plan.",
        "category": "CONTRACTUAL_ADJUSTMENT",
    },
    "27": {
        "description": "Expenses incurred after coverage terminated.",
        "category": "ELIGIBILITY_DENIAL",
    },
    "29": {
        "description": "The time limit for filing has expired.",
        "category": "TIMELY_FILING",
    },
    "45": {
        "description": "Charge exceeds fee schedule/maximum allowable or contracted/legislated fee arrangement.",
        "category": "CONTRACTUAL_ADJUSTMENT",
    },
    "96": {
        "description": "Non-covered charge(s).",
        "category": "COVERAGE_DENIAL",
    },
    "97": {
        "description": "The benefit for this service is included in the payment/allowance for another service/procedure that has already been adjudicated.",
        "category": "BUNDLED_SERVICE",
    },
    "107": {
        "description": "The related or qualifying claim/service was not identified on this claim.",
        "category": "INFORMATION_REQUEST",
    },
    "119": {
        "description": "Benefit maximum for this time period or occurrence has been reached.",
        "category": "BENEFIT_MAXIMUM",
    },
    "151": {
        "description": "Payment adjusted because the payer deems the information submitted does not support this many/frequency of services.",
        "category": "MEDICAL_NECESSITY",
    },
    "167": {
        "description": "This (these) diagnosis(es) is (are) not covered.",
        "category": "DIAGNOSIS_DENIAL",
    },
    "197": {
        "description": "Precertification/authorization/notification/pre-treatment absent.",
        "category": "PRIOR_AUTHORIZATION",
    },
    "204": {
        "description": "This service/equipment/drug is not covered under the patient's current benefit plan.",
        "category": "COVERAGE_DENIAL",
    },
    "252": {
        "description": "An attachment/other documentation is required to adjudicate this claim/service.",
        "category": "DOCUMENTATION_REQUEST",
    },
    "253": {
        "description": "Sequestration - reduction in federal payment.",
        "category": "STATUTORY_ADJUSTMENT",
    },
}

# Standard authoritative RARC code reference definitions
OFFICIAL_RARC_DEFINITIONS: dict[str, dict[str, str]] = {
    "N1": {
        "description": "Alert: You may appeal this decision.",
        "category": "APPEAL_RIGHTS",
    },
    "N24": {
        "description": "Missing/incomplete/invalid Electronic Remittance Advice (ERA) information.",
        "category": "BILLING_ERROR",
    },
    "N30": {
        "description": "Patient ineligible for this service.",
        "category": "ELIGIBILITY",
    },
    "N130": {
        "description": "Consult plan benefit documents for information regarding frequency limitations.",
        "category": "LIMITATION_NOTE",
    },
    "N381": {
        "description": "Consult our provider portal for the specific medical policy/guidelines.",
        "category": "POLICY_NOTE",
    },
    "MA01": {
        "description": "Alert: If you do not agree with what we approved for these items, you may appeal.",
        "category": "APPEAL_RIGHTS",
    },
    "MA04": {
        "description": "Secondary payment based on Primary Payer.",
        "category": "COORDINATION_OF_BENEFITS",
    },
    "MA130": {
        "description": "Your claim contains incomplete and/or invalid information, and no appeal rights are afforded.",
        "category": "BILLING_ERROR",
    },
}

_CARC_PATTERN = re.compile(r"^\d{1,4}$")
_RARC_PATTERN = re.compile(r"^[A-Za-z]{1,2}\d{1,4}$")


class InterpretedReasonCode(BaseModel):
    """Structured interpretation result for an individual CARC or RARC reason code."""

    model_config = ConfigDict(extra="forbid")

    code_system: Literal["CARC", "RARC"]
    code: str
    extracted_code: str
    interpreted: bool
    description: str | None = None
    category: str | None = None
    reference_source: str
    reference_version: str | None = None
    effective_date: str | None = None
    status: Literal["INTERPRETED", "UNKNOWN_CODE", "INVALID_FORMAT"]
    review_required: bool
    source_references: list[dict[str, Any]] = Field(default_factory=list)


class ReasonCodeSystemInterpretation(BaseModel):
    """System-level aggregation of reason code observations and interpretations."""

    model_config = ConfigDict(extra="forbid")

    code_system: Literal["CARC", "RARC"]
    codes: list[str] = Field(default_factory=list)
    interpretation: Literal["INTERPRETED", "NOT_PERFORMED", "REVIEW_REQUIRED"]
    reference_source: str
    reference_version: str | None = None
    effective_date: str | None = None
    interpretations: list[InterpretedReasonCode] = Field(default_factory=list)
    unknown_codes: list[str] = Field(default_factory=list)
    source_references: list[dict[str, Any]] = Field(default_factory=list)
    review_required: bool = False


def interpret_code(
    code_system: Literal["CARC", "RARC"],
    raw_code: str,
    source_references: list[dict[str, Any]] | None = None,
    custom_reference_map: dict[str, str] | None = None,
) -> InterpretedReasonCode:
    """Interpret a single CARC or RARC code without ever hallucinating meanings."""
    code_clean = str(raw_code).strip().upper()
    matching_refs = [
        ref
        for ref in (source_references or [])
        if isinstance(ref, dict) and str(ref.get("value", "")).strip().upper() == code_clean
    ]

    # Format validation
    pattern = _CARC_PATTERN if code_system == "CARC" else _RARC_PATTERN
    if not pattern.fullmatch(code_clean):
        return InterpretedReasonCode(
            code_system=code_system,
            code=code_clean,
            extracted_code=raw_code,
            interpreted=False,
            description=None,
            category=None,
            reference_source=CARC_REFERENCE_SOURCE,
            reference_version=CARC_REFERENCE_VERSION,
            effective_date=CARC_EFFECTIVE_DATE,
            status="INVALID_FORMAT",
            review_required=True,
            source_references=matching_refs,
        )

    # Check custom configuration first if provided
    if custom_reference_map and code_clean in custom_reference_map:
        return InterpretedReasonCode(
            code_system=code_system,
            code=code_clean,
            extracted_code=raw_code,
            interpreted=True,
            description=custom_reference_map[code_clean],
            category="CONFIGURED_PAYER_RULE",
            reference_source="CONFIGURED_PAYER_POLICY",
            reference_version=None,
            effective_date=None,
            status="INTERPRETED",
            review_required=False,
            source_references=matching_refs,
        )

    # Check authoritative dictionary
    official_dict = (
        OFFICIAL_CARC_DEFINITIONS
        if code_system == "CARC"
        else OFFICIAL_RARC_DEFINITIONS
    )
    if code_clean in official_dict:
        def_info = official_dict[code_clean]
        return InterpretedReasonCode(
            code_system=code_system,
            code=code_clean,
            extracted_code=raw_code,
            interpreted=True,
            description=def_info["description"],
            category=def_info["category"],
            reference_source=CARC_REFERENCE_SOURCE,
            reference_version=CARC_REFERENCE_VERSION,
            effective_date=CARC_EFFECTIVE_DATE,
            status="INTERPRETED",
            review_required=False,
            source_references=matching_refs,
        )

    # Unknown code: never guess or invent meaning
    return InterpretedReasonCode(
        code_system=code_system,
        code=code_clean,
        extracted_code=raw_code,
        interpreted=False,
        description=None,
        category=None,
        reference_source=CARC_REFERENCE_SOURCE,
        reference_version=CARC_REFERENCE_VERSION,
        effective_date=CARC_EFFECTIVE_DATE,
        status="UNKNOWN_CODE",
        review_required=True,
        source_references=matching_refs,
    )


def interpret_reason_codes(
    code_system: Literal["CARC", "RARC"],
    codes: list[str],
    source_references: list[dict[str, Any]] | None = None,
    custom_reference_map: dict[str, str] | None = None,
) -> ReasonCodeSystemInterpretation:
    """Interpret a collection of CARC or RARC codes for a document or claim."""
    unique_codes = list(dict.fromkeys(str(c).strip() for c in codes if str(c).strip()))
    if not unique_codes:
        return ReasonCodeSystemInterpretation(
            code_system=code_system,
            codes=[],
            interpretation="NOT_PERFORMED",
            reference_source=CARC_REFERENCE_SOURCE,
            reference_version=CARC_REFERENCE_VERSION,
            effective_date=CARC_EFFECTIVE_DATE,
            interpretations=[],
            unknown_codes=[],
            source_references=[],
            review_required=False,
        )

    interpretations = [
        interpret_code(
            code_system,
            code,
            source_references=source_references,
            custom_reference_map=custom_reference_map,
        )
        for code in unique_codes
    ]

    unknowns = [item.code for item in interpretations if item.status in ("UNKNOWN_CODE", "INVALID_FORMAT")]
    review_req = bool(unknowns)
    system_status: Literal["INTERPRETED", "REVIEW_REQUIRED"] = (
        "REVIEW_REQUIRED" if review_req else "INTERPRETED"
    )

    relevant_refs = [
        ref
        for ref in (source_references or [])
        if isinstance(ref, dict) and ref.get("field_name", "").casefold() in (f"{code_system.lower()}_codes", code_system.lower())
    ]

    return ReasonCodeSystemInterpretation(
        code_system=code_system,
        codes=unique_codes,
        interpretation=system_status,
        reference_source=CARC_REFERENCE_SOURCE,
        reference_version=CARC_REFERENCE_VERSION,
        effective_date=CARC_EFFECTIVE_DATE,
        interpretations=interpretations,
        unknown_codes=unknowns,
        source_references=relevant_refs,
        review_required=review_req,
    )
