"""Deterministic compliance engine and statutory rule registry for Agent A07.

Implements all CMS batching validation checks under 45 CFR § 149.510(c)(3) & (c)(4),
the June 4, 2026 Final Rule (91 FR 33900), and October 29, 2026 CMS Guidance.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchCandidateClaim,
    BatchCandidateClaimLine,
    BatchingEligibilityStatus,
    BatchingRuleVersion,
    SimilarityPathway,
    SpecialtyCodeFamily,
    ValidationCheckResult,
)

# Federal Holidays under 5 U.S.C. § 6103
FEDERAL_HOLIDAYS_2026_2027: Set[date] = {
    # 2026
    date(2026, 1, 1),    # New Year's Day
    date(2026, 1, 19),   # MLK Jr. Day
    date(2026, 2, 16),   # Washington's Birthday
    date(2026, 5, 25),   # Memorial Day
    date(2026, 6, 19),   # Juneteenth
    date(2026, 7, 3),    # Independence Day (Observed)
    date(2026, 9, 7),    # Labor Day
    date(2026, 10, 12),  # Columbus Day
    date(2026, 11, 11),  # Veterans Day
    date(2026, 11, 26),  # Thanksgiving Day
    date(2026, 12, 25),  # Christmas Day
    # 2027
    date(2027, 1, 1),    # New Year's Day
    date(2027, 1, 18),   # MLK Jr. Day
    date(2027, 2, 15),   # Washington's Birthday
    date(2027, 5, 31),   # Memorial Day
    date(2027, 6, 18),   # Juneteenth (Observed)
    date(2027, 7, 5),    # Independence Day (Observed)
    date(2027, 9, 6),    # Labor Day
    date(2027, 10, 11),  # Columbus Day
    date(2027, 11, 11),  # Veterans Day
    date(2027, 11, 25),  # Thanksgiving Day
    date(2027, 12, 24),  # Christmas Day (Observed)
}

# Verified CMS Comparable Code Mappings (October 29, 2026 Guidance Appendix)
CMS_COMPARABLE_CODE_EQUIVALENCES: Dict[str, Set[str]] = {
    "93000": {"G0403", "93000"},
    "G0403": {"93000", "G0403"},
    "93005": {"G0404", "93005"},
    "G0404": {"93005", "G0404"},
    "93010": {"G0405", "93010"},
    "G0405": {"93010", "G0405"},
    "71045": {"G0130", "71045"},
    "G0130": {"71045", "G0130"},
    "71046": {"R0070", "71046"},
    "R0070": {"71046", "R0070"},
}

# Anesthesia Qualifying Circumstance Add-on Codes (Do not add to line limit)
ANESTHESIA_QUALIFYING_CIRCUMSTANCE_CODES: Set[str] = {
    "99100", "99116", "99135", "99140"
}

# Specialty-Specific Category I CPT Code Ranges (October 29, 2026 CMS Guidance)
SPECIALTY_CPT_RANGES: List[Tuple[SpecialtyCodeFamily, int, int]] = [
    (SpecialtyCodeFamily.ANESTHESIOLOGY, 100, 1999),
    (SpecialtyCodeFamily.RADIOLOGY_DIAGNOSTIC, 70010, 76499),
    (SpecialtyCodeFamily.RADIOLOGY_ULTRASOUND, 76506, 76999),
    (SpecialtyCodeFamily.RADIOLOGY_GUIDANCE, 77001, 77022),
    (SpecialtyCodeFamily.RADIOLOGY_BREAST, 77046, 77067),
    (SpecialtyCodeFamily.RADIOLOGY_BONE_JOINT, 77071, 77086),
    (SpecialtyCodeFamily.RADIOLOGY_RADIATION_ONCOLOGY, 77261, 77799),
    (SpecialtyCodeFamily.RADIOLOGY_NUCLEAR_MEDICINE, 78012, 79999),
    (SpecialtyCodeFamily.PATHOLOGY_PANELS, 80047, 80081),
    (SpecialtyCodeFamily.PATHOLOGY_ASSAYS, 80150, 80299),
    (SpecialtyCodeFamily.PATHOLOGY_DRUG_TESTING, 80305, 80377),
    (SpecialtyCodeFamily.PATHOLOGY_URINALYSIS, 81000, 81099),
    (SpecialtyCodeFamily.PATHOLOGY_MOLECULAR, 81161, 81479),
    (SpecialtyCodeFamily.PATHOLOGY_GENOMIC, 81410, 81471),
    (SpecialtyCodeFamily.PATHOLOGY_CHEMISTRY, 82000, 84999),
    (SpecialtyCodeFamily.PATHOLOGY_HEMATOLOGY, 85002, 85999),
    (SpecialtyCodeFamily.PATHOLOGY_IMMUNOLOGY, 86000, 86849),
    (SpecialtyCodeFamily.PATHOLOGY_TRANSFUSION, 86850, 86999),
    (SpecialtyCodeFamily.PATHOLOGY_MICROBIOLOGY, 87003, 87999),
    (SpecialtyCodeFamily.PATHOLOGY_ANATOMIC, 88104, 88399),
]


def is_business_day(d: date) -> bool:
    """Check if date is a non-weekend, non-federal-holiday business day."""
    if d.weekday() >= 5:  # Saturday, Sunday
        return False
    return d not in FEDERAL_HOLIDAYS_2026_2027


def calculate_business_days_between(start_d: date, end_d: date) -> int:
    """Count business days between start_d and end_d inclusive of start_d and end_d."""
    if start_d > end_d:
        start_d, end_d = end_d, start_d
    count = 0
    curr = start_d
    while curr <= end_d:
        if is_business_day(curr):
            count += 1
        curr += timedelta(days=1)
    return count


def resolve_applicable_rule_version(
    open_negotiation_start_date: Optional[date],
) -> Tuple[BatchingRuleVersion, str]:
    """Resolve governing batching framework based on open negotiation start date."""
    if not open_negotiation_start_date:
        return (BatchingRuleVersion.UNRESOLVED, "RULE-UNRESOLVED-MISSING-ON-DATE")
    
    transition_boundary = date(2026, 11, 1)
    if open_negotiation_start_date >= transition_boundary:
        return (BatchingRuleVersion.CMS_2026_UPDATED, "RULE-BATCHING-2026-UPDATED")
    else:
        return (BatchingRuleVersion.CMS_HISTORICAL_PRE_NOV_2026, "RULE-BATCHING-HISTORICAL")


def validate_provider_identity(
    claims: List[BatchCandidateClaim],
) -> ValidationCheckResult:
    """Verify all items are billed by the same provider NPI or facility."""
    if not claims:
        return ValidationCheckResult(
            check_name="PROVIDER_IDENTITY",
            passed=False,
            details="No claims provided",
            is_unresolved=True,
        )

    npis = {c.provider_npi.strip() for c in claims if c.provider_npi and c.provider_npi.strip()}
    tins = {c.provider_tin.strip() for c in claims if c.provider_tin and c.provider_tin.strip()}
    facilities = {c.facility_id.strip() for c in claims if c.facility_id and c.facility_id.strip()}

    # Check for missing provider identity
    for c in claims:
        if not c.provider_npi and not c.provider_tin and not c.facility_id:
            return ValidationCheckResult(
                check_name="PROVIDER_IDENTITY",
                passed=False,
                details=f"Claim {c.claim_id} lacks provider NPI, TIN, and facility identifier",
                statutory_citation="45 CFR § 149.510(c)(3)(i)",
                is_unresolved=True,
            )

    # Disallow mismatched providers/facilities
    if len(npis) > 1:
        return ValidationCheckResult(
            check_name="PROVIDER_IDENTITY",
            passed=False,
            details=f"Incompatible multiple provider NPIs in batch: {sorted(npis)}",
            statutory_citation="45 CFR § 149.510(c)(3)(i)",
            is_unresolved=False,
        )

    if not npis and len(facilities) > 1:
        return ValidationCheckResult(
            check_name="PROVIDER_IDENTITY",
            passed=False,
            details=f"Incompatible multiple facility IDs in batch: {sorted(facilities)}",
            statutory_citation="45 CFR § 149.510(c)(3)(i)",
            is_unresolved=False,
        )

    matched_val = list(npis)[0] if npis else (list(facilities)[0] if facilities else list(tins)[0])
    return ValidationCheckResult(
        check_name="PROVIDER_IDENTITY",
        passed=True,
        details=f"All claims match verified provider/facility identifier: {matched_val}",
        statutory_citation="45 CFR § 149.510(c)(3)(i)",
        is_unresolved=False,
    )


def validate_payer_identity(
    claims: List[BatchCandidateClaim],
) -> ValidationCheckResult:
    """Verify all items are payable by the same group health plan or health insurance issuer."""
    if not claims:
        return ValidationCheckResult(
            check_name="PAYER_IDENTITY",
            passed=False,
            details="No claims provided",
            is_unresolved=True,
        )

    payers = {c.payer_id.strip() for c in claims if c.payer_id and c.payer_id.strip()}
    plans = {c.plan_id.strip() for c in claims if c.plan_id and c.plan_id.strip()}

    for c in claims:
        if not c.payer_id or not c.payer_id.strip():
            return ValidationCheckResult(
                check_name="PAYER_IDENTITY",
                passed=False,
                details=f"Claim {c.claim_id} missing payer identifier",
                statutory_citation="45 CFR § 149.510(c)(3)(ii)",
                is_unresolved=True,
            )

    if len(payers) > 1:
        return ValidationCheckResult(
            check_name="PAYER_IDENTITY",
            passed=False,
            details=f"Incompatible multiple payers in batch: {sorted(payers)}",
            statutory_citation="45 CFR § 149.510(c)(3)(ii)",
            is_unresolved=False,
        )

    # For self-insured plans, multiple different plans sharing a TPA cannot be batched
    is_self_insured = any(c.plan_type == "SELF_INSURED" for c in claims)
    if is_self_insured and len(plans) > 1:
        return ValidationCheckResult(
            check_name="PAYER_IDENTITY",
            passed=False,
            details=f"Self-insured claims cannot be batched across different plans even with shared TPA: {sorted(plans)}",
            statutory_citation="45 CFR § 149.510(c)(3)(ii)",
            is_unresolved=False,
        )

    return ValidationCheckResult(
        check_name="PAYER_IDENTITY",
        passed=True,
        details=f"All claims payable by verified single payer/plan: {list(payers)[0]}",
        statutory_citation="45 CFR § 149.510(c)(3)(ii)",
        is_unresolved=False,
    )


def identify_specialty_family(code: str) -> Optional[SpecialtyCodeFamily]:
    """Identify if a CPT numeric code belongs to an authorized specialty CPT range."""
    # Strip any trailing whitespace or modifier
    clean_code = code.strip().split("-")[0].split()[0]
    if not clean_code.isdigit():
        return None
    val = int(clean_code)
    for fam, low, high in SPECIALTY_CPT_RANGES:
        if low <= val <= high:
            return fam
    return None


def evaluate_similar_condition_pathways(
    claims: List[BatchCandidateClaim],
) -> Tuple[SimilarityPathway, Optional[SpecialtyCodeFamily], ValidationCheckResult]:
    """Evaluate whether candidate claims satisfy at least one of the 3 CMS pathways."""
    if not claims:
        return (
            SimilarityPathway.UNRESOLVED,
            None,
            ValidationCheckResult(
                check_name="SIMILARITY_PATHWAY",
                passed=False,
                details="No claims provided",
                is_unresolved=True,
            ),
        )

    all_lines: List[BatchCandidateClaimLine] = [line for c in claims for line in c.lines]
    if not all_lines:
        return (
            SimilarityPathway.UNRESOLVED,
            None,
            ValidationCheckResult(
                check_name="SIMILARITY_PATHWAY",
                passed=False,
                details="No claim lines provided in candidate batch",
                is_unresolved=True,
            ),
        )

    # --- PATHWAY A: Single Patient Encounter ---
    # Same patient, same encounter, consecutive service dates, billed on same claim form
    patient_ids = {c.patient_id for c in claims if c.patient_id}
    encounter_ids = {c.encounter_id for c in claims if c.encounter_id}
    claim_form_ids = {c.claim_form_id for c in claims if c.claim_form_id}

    if all(c.patient_id and c.encounter_id for c in claims) and len(patient_ids) == 1 and len(encounter_ids) == 1:
        # Check consecutive service dates
        service_dates = sorted({line.service_date for line in all_lines})
        if len(service_dates) <= 1:
            is_consecutive = True
        else:
            is_consecutive = True
            for i in range(len(service_dates) - 1):
                if (service_dates[i + 1] - service_dates[i]).days > 1:
                    is_consecutive = False
                    break
        
        # Check claim form matching if forms are designated
        same_claim_form = len(claims) == 1 or (
            len(claim_form_ids) == 1 and all(c.claim_form_id for c in claims)
        )

        if is_consecutive and same_claim_form:
            return (
                SimilarityPathway.SINGLE_PATIENT_ENCOUNTER,
                None,
                ValidationCheckResult(
                    check_name="SIMILARITY_PATHWAY",
                    passed=True,
                    details=f"Qualified under Pathway A (Single Patient Encounter, encounter {list(encounter_ids)[0]})",
                    statutory_citation="45 CFR § 149.510(c)(3)(iii)(A)",
                    is_unresolved=False,
                ),
            )

    # --- PATHWAY B: Same or Comparable Service Code ---
    service_codes = {line.service_code.strip() for line in all_lines}
    if len(service_codes) == 1:
        return (
            SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE,
            None,
            ValidationCheckResult(
                check_name="SIMILARITY_PATHWAY",
                passed=True,
                details=f"Qualified under Pathway B (Identical Service Code: {list(service_codes)[0]})",
                statutory_citation="45 CFR § 149.510(c)(3)(iii)(B)",
                is_unresolved=False,
            ),
        )
    
    # Check CMS comparable cross-coding equivalence
    all_comparable = True
    first_code = list(service_codes)[0]
    expected_equivs = CMS_COMPARABLE_CODE_EQUIVALENCES.get(first_code, {first_code})
    for code in service_codes:
        if code not in expected_equivs:
            all_comparable = False
            break
    
    if all_comparable:
        return (
            SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE,
            None,
            ValidationCheckResult(
                check_name="SIMILARITY_PATHWAY",
                passed=True,
                details=f"Qualified under Pathway B (Comparable Service Codes: {sorted(service_codes)})",
                statutory_citation="45 CFR § 149.510(c)(3)(iii)(B)",
                is_unresolved=False,
            ),
        )

    # --- PATHWAY C: Specialty-Specific Category I CPT Code Ranges ---
    families = {identify_specialty_family(line.service_code) for line in all_lines}
    if None not in families and len(families) == 1:
        matched_family = list(families)[0]
        if matched_family and matched_family != SpecialtyCodeFamily.NONE:
            return (
                SimilarityPathway.SPECIALTY_SPECIFIC_CPT_RANGE,
                matched_family,
                ValidationCheckResult(
                    check_name="SIMILARITY_PATHWAY",
                    passed=True,
                    details=f"Qualified under Pathway C (Specialty Code Range: {matched_family.value})",
                    statutory_citation="45 CFR § 149.510(c)(3)(iii)(C)",
                    is_unresolved=False,
                ),
            )

    # Incompatible or unresolved
    return (
        SimilarityPathway.INELIGIBLE,
        None,
        ValidationCheckResult(
            check_name="SIMILARITY_PATHWAY",
            passed=False,
            details=f"Does not satisfy any of the 3 CMS pathways. Codes present: {sorted(service_codes)}",
            statutory_citation="45 CFR § 149.510(c)(3)(iii)",
            is_unresolved=False,
        ),
    )


def validate_service_date_window(
    claims: List[BatchCandidateClaim],
) -> Tuple[int, date, date, ValidationCheckResult]:
    """Calculate and validate that all items fall within a 30-business-day furnishing window."""
    all_dates = [line.service_date for c in claims for line in c.lines]
    if not all_dates:
        return (
            0,
            date.today(),
            date.today(),
            ValidationCheckResult(
                check_name="SERVICE_DATE_WINDOW",
                passed=False,
                details="No service dates available",
                is_unresolved=True,
            ),
        )

    earliest = min(all_dates)
    latest = max(all_dates)
    b_days = calculate_business_days_between(earliest, latest)

    # 30-business-day window following the date the first item was furnished
    if b_days > 30:
        return (
            b_days,
            earliest,
            latest,
            ValidationCheckResult(
                check_name="SERVICE_DATE_WINDOW",
                passed=False,
                details=f"Service date interval exceeds 30 business days: {b_days} business days ({earliest} to {latest})",
                statutory_citation="45 CFR § 149.510(c)(3)(iv)",
                is_unresolved=False,
            ),
        )

    return (
        b_days,
        earliest,
        latest,
        ValidationCheckResult(
            check_name="SERVICE_DATE_WINDOW",
            passed=True,
            details=f"Service dates within 30 business days ({b_days} business days: {earliest} to {latest})",
            statutory_citation="45 CFR § 149.510(c)(3)(iv)",
            is_unresolved=False,
        ),
    )


def validate_open_negotiation(
    claims: List[BatchCandidateClaim],
    as_of_date: Optional[date] = None,
) -> ValidationCheckResult:
    """Verify open negotiation completion requirements under A06 evidence."""
    for c in claims:
        if not c.open_negotiation_start_date or not c.open_negotiation_end_date:
            return ValidationCheckResult(
                check_name="OPEN_NEGOTIATION_TIMING",
                passed=False,
                details=f"Claim {c.claim_id} lacks verified A06 open negotiation dates",
                statutory_citation="45 CFR § 149.510(b)(1)",
                is_unresolved=True,
            )
        
        # Verify open negotiation window was at least 30 business days
        b_days = calculate_business_days_between(
            c.open_negotiation_start_date, c.open_negotiation_end_date
        )
        if b_days < 30:
            return ValidationCheckResult(
                check_name="OPEN_NEGOTIATION_TIMING",
                passed=False,
                details=f"Claim {c.claim_id} open negotiation completed in only {b_days} business days (< 30 business days)",
                statutory_citation="45 CFR § 149.510(b)(1)",
                is_unresolved=False,
            )

        # Check four-business-day IDR initiation window if as_of_date (intended initiation date) is provided
        if as_of_date and as_of_date > c.open_negotiation_end_date:
            gap_days = calculate_business_days_between(c.open_negotiation_end_date, as_of_date) - 1
            if gap_days > 4:
                return ValidationCheckResult(
                    check_name="OPEN_NEGOTIATION_TIMING",
                    passed=False,
                    details=f"Claim {c.claim_id} open negotiation ended {gap_days} business days prior to initiation (> 4 business days limit)",
                    statutory_citation="91 FR 33900; 45 CFR § 149.510(c)(1)",
                    is_unresolved=False,
                )

    return ValidationCheckResult(
        check_name="OPEN_NEGOTIATION_TIMING",
        passed=True,
        details="All claims satisfy statutory 30-business-day open negotiation completion",
        statutory_citation="45 CFR § 149.510(b)(1)",
        is_unresolved=False,
    )


def resolve_cooling_off_rule_and_duration(
    dispute_type: Optional[str],
    open_negotiation_start_date: Optional[date],
) -> Tuple[str, int, str, str]:
    """
    Determine statutory cooling-off rule, duration, basis, and citation under CMS guidance.
    
    CMS distinction (Oct 2, 2026 Notice & Oct 29, 2026 Guidance):
    1. Batched disputes with open negotiation beginning before Nov 1, 2026: 90 calendar days.
    2. Batched disputes with open negotiation beginning on or after Nov 1, 2026: 30 business days.
    3. Single disputes: 90 calendar days regardless of open-negotiation start date.
    4. Bundled disputes: 90 calendar days regardless of open-negotiation start date.
    """
    dtype = (dispute_type or "BATCHED").upper()
    if dtype in ("SINGLE", "BUNDLED"):
        return (
            "RULE-COOLING-OFF-SINGLE-BUNDLED",
            90,
            "CALENDAR_DAYS",
            "45 CFR § 149.510(c)(4)(vi)",
        )
    
    # Batched disputes
    if open_negotiation_start_date and open_negotiation_start_date >= date(2026, 11, 1):
        return (
            "RULE-COOLING-OFF-BATCHED-2026",
            30,
            "BUSINESS_DAYS",
            "CMS Federal IDR Operations Final Rule (91 FR 33900); 45 CFR § 149.510(c)(4)(vi)",
        )
    else:
        return (
            "RULE-COOLING-OFF-BATCHED-LEGACY",
            90,
            "CALENDAR_DAYS",
            "45 CFR § 149.510(c)(4)(vi)",
        )


def validate_cooling_off(
    claims: List[BatchCandidateClaim],
    rule_version: BatchingRuleVersion,
    a06_assessment_lookup: Optional[Any] = None,
) -> ValidationCheckResult:
    """Verify statutory cooling-off compliance by consuming A06 timing assessments."""
    for c in claims:
        rule_id, duration, basis, citation = resolve_cooling_off_rule_and_duration(
            dispute_type=c.prior_dispute_type,
            open_negotiation_start_date=c.prior_open_negotiation_start_date or c.open_negotiation_start_date,
        )
        c.cooling_off_rule_id = rule_id
        c.cooling_off_statutory_basis = f"{duration}_{basis}"

        # 1. Consume A06 persisted assessment if lookup provided and not pre-evaluated
        if c.is_cooling_off_active is None and c.a06_assessment_id and a06_assessment_lookup:
            try:
                a06_eval = a06_assessment_lookup(c.a06_assessment_id)
                if a06_eval:
                    c.is_cooling_off_active = getattr(a06_eval, "is_prohibited", False)
                    c.cooling_off_end_date = getattr(a06_eval, "prohibition_end_date", None)
            except Exception as e:
                logger.warning(f"Failed to lookup A06 assessment {c.a06_assessment_id}: {e}")

        # 2. Check active lockout
        if c.is_cooling_off_active:
            # Active cooling-off blocks dispute initiation
            unit_desc = "business days" if basis == "BUSINESS_DAYS" else "calendar days"
            return ValidationCheckResult(
                check_name="COOLING_OFF_PERIOD",
                passed=False,
                details=(
                    f"Claim {c.claim_id} is currently under an active statutory cooling-off period under rule {rule_id} "
                    f"({duration} {unit_desc}: lockout until {c.cooling_off_end_date})"
                ),
                statutory_citation=citation,
                is_unresolved=False,
            )

    return ValidationCheckResult(
        check_name="COOLING_OFF_PERIOD",
        passed=True,
        details="All claims satisfy statutory cooling-off requirements (no active lockouts)",
        statutory_citation="45 CFR § 149.510(c)(4)(vi)",
        is_unresolved=False,
    )


def count_qualified_line_items(lines: List[BatchCandidateClaimLine]) -> int:
    """Count qualified IDR line items excluding modifiers and anesthesia qualifying circumstances."""
    count = 0
    for line in lines:
        code = line.service_code.strip()
        # Modifiers are attached to the line item, not counted as separate items
        if line.is_anesthesia_qualifying_circumstance or code in ANESTHESIA_QUALIFYING_CIRCUMSTANCE_CODES:
            # Qualifying circumstance add-ons do not count toward the line item limit
            continue
        count += 1
    return count


def validate_line_item_limit(
    lines: List[BatchCandidateClaimLine],
    rule_version: BatchingRuleVersion,
) -> Tuple[int, ValidationCheckResult]:
    """Validate that qualified line items do not exceed the 50-item limit under CMS 2026 rules."""
    q_count = count_qualified_line_items(lines)
    
    if rule_version == BatchingRuleVersion.CMS_2026_UPDATED:
        if q_count > 50:
            return (
                q_count,
                ValidationCheckResult(
                    check_name="LINE_ITEM_LIMIT",
                    passed=False,
                    details=f"Batched dispute contains {q_count} qualified line items (exceeds 50 line-item statutory maximum)",
                    statutory_citation="91 FR 33900; Oct 29, 2026 CMS Guidance Section 4.8",
                    is_unresolved=False,
                ),
            )
        return (
            q_count,
            ValidationCheckResult(
                check_name="LINE_ITEM_LIMIT",
                passed=True,
                details=f"Contains {q_count} qualified line items (within 50 line-item limit)",
                statutory_citation="91 FR 33900",
                is_unresolved=False,
            ),
        )
    else:
        # Historical rules do not impose the 50-line item ceiling
        return (
            q_count,
            ValidationCheckResult(
                check_name="LINE_ITEM_LIMIT",
                passed=True,
                details=f"Contains {q_count} qualified line items (50-line limit not applicable under historical rules)",
                statutory_citation="CMS Historical Guidance",
                is_unresolved=False,
            ),
        )


def evaluate_bundled_arrangement(
    claims: List[BatchCandidateClaim],
) -> Optional[ValidationCheckResult]:
    """Check if claims represent a bundled payment arrangement requiring separate routing."""
    bundled_claims = [c for c in claims if c.is_bundled_payment_arrangement]
    if bundled_claims:
        return ValidationCheckResult(
            check_name="BUNDLED_PAYMENT_ARRANGEMENT",
            passed=False,
            details=f"Claims {[c.claim_id for c in bundled_claims]} represent a bundled payment arrangement and cannot be processed as an ordinary batch",
            statutory_citation="45 CFR § 149.510(c)(3)",
            is_unresolved=False,
        )
    return None
