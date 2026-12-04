"""Authoritative CARC and RARC Code Catalog according to CMS / ASC X12 standards."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class CodeDefinition:
    """Authoritative definition for a CARC or RARC code."""
    code: str
    code_type: str  # "CARC" or "RARC"
    name: str
    official_description: str
    plain_language_meaning: str
    denial_category: str
    actionable_next_step: str
    is_downcoding: bool = False


# CMS / ASC X12 Authoritative Claim Adjustment Reason Codes (CARC)
CARC_CATALOG: Dict[str, CodeDefinition] = {
    "2": CodeDefinition(
        code="2",
        code_type="CARC",
        name="Coinsurance Amount",
        official_description="Coinsurance Amount.",
        plain_language_meaning="Assigned to patient coinsurance (cost-sharing).",
        denial_category="OTHER",
        actionable_next_step="Bill patient only for verified coinsurance (capped at in-network level under NSA).",
    ),
    "16": CodeDefinition(
        code="16",
        code_type="CARC",
        name="Missing Information / Billing Error",
        official_description="Claim/service lacks information or has submission/billing error(s) which is needed for adjudication.",
        plain_language_meaning="The payer rejected or pended the claim because vital billing or clinical documentation was absent from the initial submission.",
        denial_category="MISSING_DOCUMENTATION",
        actionable_next_step="Inspect remittance advice remark codes (RARCs) to identify the missing field or document, attach clinical charts, and re-submit as corrected claim or appeal.",
    ),
    "18": CodeDefinition(
        code="18",
        code_type="CARC",
        name="Exact Duplicate Claim",
        official_description="Exact duplicate claim/service.",
        plain_language_meaning="The payer claims this identical service was already submitted and adjudicated on a previous claim.",
        denial_category="ADMINISTRATIVE",
        actionable_next_step="Verify if this was resubmitted inadvertently. If billing for bilateral, distinct anatomical sites, or multiple sessions, refile with modifier 59, 76, or XS.",
    ),
    "29": CodeDefinition(
        code="29",
        code_type="CARC",
        name="Timely Filing Expired",
        official_description="The time limit for filing has expired.",
        plain_language_meaning="The payer denied reimbursement because the claim was received past their contractual or statutory timely filing deadline.",
        denial_category="TIMELY_FILING",
        actionable_next_step="Locate original clearinghouse 999/277 acceptance reports or proof of initial timely submission to overturn the deadline forfeiture.",
    ),
    "45": CodeDefinition(
        code="45",
        code_type="CARC",
        name="Contractual Fee Schedule Reduction",
        official_description="Charge exceeds fee schedule/maximum allowable or contracted/legislated fee arrangement.",
        plain_language_meaning="Reduced billed charges to payer's allowable / QPA benchmark.",
        denial_category="CONTRACTUAL_DISALLOWANCE",
        actionable_next_step="Compare allowed amount to QPA/benchmark; initiate NSA Open Negotiation within 30 business days if underpaid.",
    ),
    "50": CodeDefinition(
        code="50",
        code_type="CARC",
        name="Medical Necessity Denial",
        official_description="These are non-covered services because this is not deemed a 'medical necessity' by the payer.",
        plain_language_meaning="The payer's clinical review determined the billed procedure or severity was not medically indicated based on submitted diagnosis codes.",
        denial_category="MEDICAL_NECESSITY",
        actionable_next_step="Assemble operative notes, patient acuity summaries, pathology reports, and peer-reviewed clinical guidelines for IDR rebuttal.",
    ),
    "59": CodeDefinition(
        code="59",
        code_type="CARC",
        name="Multiple Procedure Reduction / Unbundling",
        official_description="Processed based on multiple or concurrent procedure rules.",
        plain_language_meaning="The payer reduced or zeroed payment because the service is considered incidental to or overlapping with a primary procedure.",
        denial_category="UNBUNDLING",
        actionable_next_step="Verify National Correct Coding Initiative (NCCI) edit tables. If procedures were separate incisions/encounters, substantiate distinct procedure with modifier 59/X{EPSU}.",
    ),
    "96": CodeDefinition(
        code="96",
        code_type="CARC",
        name="Non-Covered Charges",
        official_description="Non-covered charge(s). At least one Remark Code must be provided (may be comprised of either the NCPDP Reject Reason [Code], or Remittance Advice Remark Code that is not an ALERT.)",
        plain_language_meaning="The payer classified this procedure as excluded from the patient's plan benefit structure.",
        denial_category="BENEFIT_EXHAUSTED",
        actionable_next_step="Examine plan Certificate of Coverage and attached RARC. For emergency services, verify Federal No Surprises Act protections override plan exclusions.",
    ),
    "97": CodeDefinition(
        code="97",
        code_type="CARC",
        name="Inclusive Service / Bundled",
        official_description="The benefit for this service is included in the payment/allowance for another service/procedure that has already been adjudicated.",
        plain_language_meaning="Payer bundled this line item into the global surgical or primary evaluation package without separate reimbursement.",
        denial_category="UNBUNDLING",
        actionable_next_step="Review CPT global period definitions and facility billing guidelines. Challenge improper bundling if services occurred in distinct clinical phases.",
    ),
    "150": CodeDefinition(
        code="150",
        code_type="CARC",
        name="Payer Deems Info Does Not Support Level of Service (Downcoded)",
        official_description="The information submitted does not support this level of service.",
        plain_language_meaning="The payer unilaterally reduced the service or evaluation and management (E/M) code to a lower-level code alleging lack of documentation acuity (downcoding).",
        denial_category="IMPROPER_DOWNCODING",
        actionable_next_step="Flag for IDR downcoding challenge. Submit medical record extracts, MDM complexity scores, and physician notes substantiating the billed code level.",
        is_downcoding=True,
    ),
    "197": CodeDefinition(
        code="197",
        code_type="CARC",
        name="Precertification / Authorization Missing",
        official_description="Precertification/authorization/notification/pre-treatment absent.",
        plain_language_meaning="The payer requires prior authorization before the service is rendered, and no valid authorization was recorded.",
        denial_category="PRIOR_AUTH_MISSING",
        actionable_next_step="Verify if patient presentation was an emergency under the prudent layperson standard. Emergency services under NSA 45 CFR § 149 cannot require prior authorization.",
    ),
    "253": CodeDefinition(
        code="253",
        code_type="CARC",
        name="Sequestration Reduction",
        official_description="Sequestration - reduction in federal payment.",
        plain_language_meaning="Statutory 2% mandatory federal budgetary reduction applied to Medicare or federal healthcare programs.",
        denial_category="ADMINISTRATIVE",
        actionable_next_step="Verify correct statutory percentage calculation; non-rebuttable on standard Medicare claims.",
    ),
}

# CMS / ASC X12 Authoritative Remittance Advice Remark Codes (RARC)
RARC_CATALOG: Dict[str, CodeDefinition] = {
    "N56": CodeDefinition(
        code="N56",
        code_type="RARC",
        name="Procedure Code Invalid or Inconsistent with Date of Service",
        official_description="Procedure code billed is not correct/valid for the services billed or the date of service billed.",
        plain_language_meaning="The payer rejected or adjusted the claim line because the CPT/HCPCS procedure code was invalid, inactive, or inconsistent with the billed date of service.",
        denial_category="BILLING_DISCREPANCY",
        actionable_next_step="Verify CPT/HCPCS code validity for the exact date of service in the coding manual. Submit corrected claim if typographical error occurred.",
        is_downcoding=False,
    ),
    "N54": CodeDefinition(
        code="N54",
        code_type="RARC",
        name="Inconsistent with Pre-Authorization",
        official_description="Claim information is inconsistent with pre-determination/pre-authorization.",
        plain_language_meaning="The procedures billed on the claim differ from the specific CPT codes approved during the prior authorization process.",
        denial_category="PRIOR_AUTH_MISSING",
        actionable_next_step="Provide operative report explaining intra-operative findings that necessitated surgical expansion or code alteration beyond initial authorization.",
    ),
    "M127": CodeDefinition(
        code="M127",
        code_type="RARC",
        name="Missing Medical Record Documentation",
        official_description="Missing patient medical record.",
        plain_language_meaning="The payer requires the complete medical record, chart notes, or operative report to adjudicate this service.",
        denial_category="MISSING_DOCUMENTATION",
        actionable_next_step="Transmit full operative report, anesthesia record, and physician notes via secure document exchange.",
    ),
    "M15": CodeDefinition(
        code="M15",
        code_type="RARC",
        name="Separately Billed Services Bundled",
        official_description="Separately billed services have been bundled into another service.",
        plain_language_meaning="Payer bundled this specific line item into a primary CPT code.",
        denial_category="UNBUNDLING",
        actionable_next_step="Demonstrate independent medical necessity and distinct anatomical site using appropriate modifiers and clinical documentation.",
    ),
    "MA01": CodeDefinition(
        code="MA01",
        code_type="RARC",
        name="Dispute / Appeal Rights Notification",
        official_description="If you do not agree with what we approved for these services, you may appeal our decision.",
        plain_language_meaning="Statutory notice confirming provider's right to initiate formal dispute resolution or open negotiation.",
        denial_category="ADMINISTRATIVE",
        actionable_next_step="Calculate statutory deadlines (30 business day open negotiation window) and initiate Pre-IDR claim dispute packet.",
    ),
    "N115": CodeDefinition(
        code="N115",
        code_type="RARC",
        name="Non-Covered Under Current Plan",
        official_description="This procedure is not covered under the patient's current benefit plan.",
        plain_language_meaning="Service marked outside the plan's covered benefits.",
        denial_category="BENEFIT_EXHAUSTED",
        actionable_next_step="Check if NSA emergency stabilization rules override plan exclusions.",
    ),
}


def normalize_code(raw_code: str) -> str:
    """Strip standard prefixes like CO-, PR-, OA-, PI- or whitespace from code string."""
    cleaned = raw_code.strip()
    for prefix in ("CO-", "PR-", "OA-", "PI-", "CR-", "CO", "PR", "OA", "PI"):
        if cleaned.upper().startswith(prefix):
            cleaned = cleaned[len(prefix):].strip("-").strip()
            break
    return cleaned.upper()


def lookup_carc(raw_code: str) -> Optional[CodeDefinition]:
    """Lookup authoritative CARC definition by code."""
    code = normalize_code(raw_code)
    return CARC_CATALOG.get(code)


def lookup_rarc(raw_code: str) -> Optional[CodeDefinition]:
    """Lookup authoritative RARC definition by code."""
    code = normalize_code(raw_code)
    return RARC_CATALOG.get(code)


def detect_downcoding(carc_codes: List[str], rarc_codes: List[str]) -> Tuple[bool, str]:
    """
    Evaluate whether the combination of CARC and RARC codes indicates downcoding.
    
    Primary downcoding trigger under 45 CFR § 149 / ASC X12 standards:
    - CARC 150: "The information submitted does not support this level of service."
    """
    normalized_carcs = [normalize_code(c) for c in carc_codes]
    normalized_rarcs = [normalize_code(c) for c in rarc_codes]

    if "150" in normalized_carcs:
        if "45" in normalized_carcs:
            return True, "CARC 150 with CARC 45: Payer unilaterally downcoded the level of service and reduced reimbursement."
        return True, "CARC 150: Payer downcoded the procedure code alleging submitted documentation does not support the level of service."

    return False, "No downcoding patterns detected."
