"""Comprehensive test suite for Agent A07 — Batching Intelligence.

Covers all statutory, provider/payer, similar-condition pathways, timing,
line-item limits, Ollama AI grouping, and API integration scenarios.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import List, Optional

import pytest
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.agent import (
    BatchingIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.batching_rules import (
    calculate_business_days_between,
    count_qualified_line_items,
    evaluate_bundled_arrangement,
    evaluate_similar_condition_pathways,
    identify_specialty_family,
    is_business_day,
    resolve_applicable_rule_version,
    resolve_cooling_off_rule_and_duration,
    validate_cooling_off,
    validate_line_item_limit,
    validate_open_negotiation,
    validate_payer_identity,
    validate_provider_identity,
    validate_service_date_window,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.ollama_grouper import (
    OllamaBatchGrouper,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchCandidateClaim,
    BatchCandidateClaimLine,
    BatchGenerationRequest,
    BatchReviewRequest,
    BatchingEligibilityStatus,
    BatchingRuleVersion,
    HumanReviewStatus,
    SimilarityPathway,
    SpecialtyCodeFamily,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.service import (
    BatchingIntelligenceService,
)
from backend.app.modules.provider_preidr.api.application import app

client = TestClient(app)


# ---------------------------------------------------------------------------
# Helper Fixtures
# ---------------------------------------------------------------------------

def make_claim(
    claim_id: str = "claim-001",
    provider_npi: str = "1992837465",
    payer_id: str = "PAYER-001",
    plan_id: str = "PLAN-001",
    plan_type: str = "FULLY_INSURED",
    patient_id: Optional[str] = None,
    encounter_id: Optional[str] = None,
    claim_form_id: Optional[str] = None,
    service_code: str = "99285",
    service_date: date = date(2026, 11, 10),
    on_start: date = date(2026, 11, 12),
    on_end: date = date(2026, 12, 24),
    modifiers: List[str] = None,
    is_anesthesia_qc: bool = False,
    is_bundled: bool = False,
    cooling_off_active: bool = False,
    cooling_start: date = None,
    cooling_end: date = None,
    is_idr_eligible: Optional[bool] = True,
    statutory_regime: Optional[str] = "FEDERAL_NSA",
    ineligibility_reason: Optional[str] = None,
) -> BatchCandidateClaim:
    resolved_patient_id = patient_id if patient_id is not None else f"patient-{claim_id}"
    resolved_encounter_id = encounter_id if encounter_id is not None else f"enc-{claim_id}"
    resolved_claim_form_id = claim_form_id if claim_form_id is not None else f"form-{claim_id}"
    return BatchCandidateClaim(
        claim_id=claim_id,
        provider_npi=provider_npi,
        payer_id=payer_id,
        plan_id=plan_id,
        plan_type=plan_type,
        patient_id=resolved_patient_id,
        encounter_id=resolved_encounter_id,
        claim_form_id=resolved_claim_form_id,
        open_negotiation_start_date=on_start,
        open_negotiation_end_date=on_end,
        is_bundled_payment_arrangement=is_bundled,
        is_cooling_off_active=cooling_off_active,
        cooling_off_start_date=cooling_start,
        cooling_off_end_date=cooling_end,
        is_idr_eligible=is_idr_eligible,
        statutory_regime=statutory_regime,
        ineligibility_reason=ineligibility_reason,
        lines=[
            BatchCandidateClaimLine(
                line_id=f"line-{claim_id}-1",
                claim_id=claim_id,
                line_number=1,
                service_code=service_code,
                service_date=service_date,
                modifiers=modifiers or [],
                is_anesthesia_qualifying_circumstance=is_anesthesia_qc,
            )
        ],
    )


# ---------------------------------------------------------------------------
# A. Regulatory & Framework Tests (1–5)
# ---------------------------------------------------------------------------

def test_01_updated_rule_applies_on_or_after_nov_1_2026():
    rule_ver, rule_id = resolve_applicable_rule_version(date(2026, 11, 1))
    assert rule_ver == BatchingRuleVersion.CMS_2026_UPDATED
    assert rule_id == "RULE-BATCHING-2026-UPDATED"


def test_02_historical_rule_applies_before_nov_1_2026():
    rule_ver, rule_id = resolve_applicable_rule_version(date(2026, 10, 31))
    assert rule_ver == BatchingRuleVersion.CMS_HISTORICAL_PRE_NOV_2026
    assert rule_id == "RULE-BATCHING-HISTORICAL"


def test_03_transition_boundary():
    v1, _ = resolve_applicable_rule_version(date(2026, 10, 31))
    v2, _ = resolve_applicable_rule_version(date(2026, 11, 1))
    assert v1 != v2
    assert v1 == BatchingRuleVersion.CMS_HISTORICAL_PRE_NOV_2026
    assert v2 == BatchingRuleVersion.CMS_2026_UPDATED


def test_04_historical_rule_does_not_impose_50_line_limit():
    lines = [
        BatchCandidateClaimLine(
            line_id=f"l-{i}", claim_id=f"c-{i}", line_number=1, service_code="99285", service_date=date(2026, 10, 15)
        )
        for i in range(55)
    ]
    count, chk = validate_line_item_limit(lines, BatchingRuleVersion.CMS_HISTORICAL_PRE_NOV_2026)
    assert count == 55
    assert chk.passed is True


def test_05_missing_open_negotiation_date_unresolved():
    rule_ver, rule_id = resolve_applicable_rule_version(None)
    assert rule_ver == BatchingRuleVersion.UNRESOLVED


# ---------------------------------------------------------------------------
# B. Provider & Payer Matching Tests (6–16)
# ---------------------------------------------------------------------------

def test_06_same_provider_npi_passes():
    c1 = make_claim("c1", provider_npi="1111111111")
    c2 = make_claim("c2", provider_npi="1111111111")
    res = validate_provider_identity([c1, c2])
    assert res.passed is True


def test_07_different_provider_npi_fails():
    c1 = make_claim("c1", provider_npi="1111111111")
    c2 = make_claim("c2", provider_npi="2222222222")
    res = validate_provider_identity([c1, c2])
    assert res.passed is False
    assert "Incompatible multiple provider NPIs" in res.details


def test_08_missing_provider_identity_unresolved():
    c1 = make_claim("c1", provider_npi="")
    c1.provider_tin = None
    c1.facility_id = None
    res = validate_provider_identity([c1])
    assert res.passed is False
    assert res.is_unresolved is True


def test_09_same_fully_insured_payer_passes():
    c1 = make_claim("c1", payer_id="BCBS-TX")
    c2 = make_claim("c2", payer_id="BCBS-TX")
    res = validate_payer_identity([c1, c2])
    assert res.passed is True


def test_10_different_payers_fail():
    c1 = make_claim("c1", payer_id="BCBS-TX")
    c2 = make_claim("c2", payer_id="AETNA-NY")
    res = validate_payer_identity([c1, c2])
    assert res.passed is False
    assert "Incompatible multiple payers" in res.details


def test_11_same_self_insured_plan_passes():
    c1 = make_claim("c1", payer_id="TPA-01", plan_id="PLAN-ACME", plan_type="SELF_INSURED")
    c2 = make_claim("c2", payer_id="TPA-01", plan_id="PLAN-ACME", plan_type="SELF_INSURED")
    res = validate_payer_identity([c1, c2])
    assert res.passed is True


def test_12_different_self_insured_plans_sharing_tpa_fails():
    # 45 CFR 149.510(c)(3): Different self-insured plans cannot be batched merely because they share a TPA
    c1 = make_claim("c1", payer_id="TPA-01", plan_id="PLAN-ALPHA", plan_type="SELF_INSURED")
    c2 = make_claim("c2", payer_id="TPA-01", plan_id="PLAN-BETA", plan_type="SELF_INSURED")
    res = validate_payer_identity([c1, c2])
    assert res.passed is False
    assert "Self-insured claims cannot be batched across different plans" in res.details


def test_13_missing_payer_identity_unresolved():
    c1 = make_claim("c1", payer_id="")
    res = validate_payer_identity([c1])
    assert res.passed is False
    assert res.is_unresolved is True


# ---------------------------------------------------------------------------
# C. Similar-Condition Pathway Tests (17–31)
# ---------------------------------------------------------------------------

def test_17_pathway_a_single_patient_encounter_same_claim():
    c1 = make_claim("c1", patient_id="p1", encounter_id="enc1", claim_form_id="form1", service_code="99285")
    pathway, _, chk = evaluate_similar_condition_pathways([c1])
    assert pathway == SimilarityPathway.SINGLE_PATIENT_ENCOUNTER
    assert chk.passed is True


def test_18_pathway_a_consecutive_service_dates():
    c1 = make_claim("c1", patient_id="p1", encounter_id="enc1", claim_form_id="form1", service_code="99285")
    c1.lines = [
        BatchCandidateClaimLine(line_id="l1", claim_id="c1", line_number=1, service_code="99285", service_date=date(2026, 11, 10)),
        BatchCandidateClaimLine(line_id="l2", claim_id="c1", line_number=2, service_code="71045", service_date=date(2026, 11, 11)),
    ]
    pathway, _, chk = evaluate_similar_condition_pathways([c1])
    assert pathway == SimilarityPathway.SINGLE_PATIENT_ENCOUNTER
    assert chk.passed is True


def test_19_pathway_a_non_consecutive_dates_falls_to_code_or_ineligible():
    c1 = make_claim("c1", patient_id="p1", encounter_id="enc1", claim_form_id="form1")
    c1.lines = [
        BatchCandidateClaimLine(line_id="l1", claim_id="c1", line_number=1, service_code="99285", service_date=date(2026, 11, 10)),
        BatchCandidateClaimLine(line_id="l2", claim_id="c1", line_number=2, service_code="71045", service_date=date(2026, 11, 15)), # 5 days gap
    ]
    pathway, _, chk = evaluate_similar_condition_pathways([c1])
    # 99285 and 71045 are different codes and not consecutive dates, so ineligible under Pathway A and B
    assert pathway == SimilarityPathway.INELIGIBLE
    assert chk.passed is False


def test_20_pathway_b_identical_cpt_across_different_patients():
    c1 = make_claim("c1", patient_id="p1", encounter_id="enc1", service_code="99285")
    c2 = make_claim("c2", patient_id="p2", encounter_id="enc2", service_code="99285")
    pathway, _, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE
    assert chk.passed is True


def test_21_pathway_b_comparable_cpt_hcpcs_mapping():
    # 93000 and G0403 are comparable in official CMS guidance
    c1 = make_claim("c1", patient_id="p1", service_code="93000")
    c2 = make_claim("c2", patient_id="p2", service_code="G0403")
    pathway, _, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE
    assert chk.passed is True
    assert "Comparable Service Codes" in chk.details


def test_22_pathway_b_unverified_code_equivalence_fails():
    c1 = make_claim("c1", service_code="99285")
    c2 = make_claim("c2", service_code="99213")
    pathway, _, chk = evaluate_similar_condition_pathways([c1, c2])
    # Different E/M codes not in specialty range or comparable mapping
    assert pathway == SimilarityPathway.INELIGIBLE


def test_23_pathway_c_radiology_diagnostic_range():
    # CPT 70010 - 76499
    c1 = make_claim("c1", service_code="71045") # Chest X-ray
    c2 = make_claim("c2", service_code="74176") # CT Abdomen
    pathway, fam, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.SPECIALTY_SPECIFIC_CPT_RANGE
    assert fam == SpecialtyCodeFamily.RADIOLOGY_DIAGNOSTIC
    assert chk.passed is True


def test_24_pathway_c_radiology_ultrasound_range():
    # CPT 76506 - 76999
    c1 = make_claim("c1", service_code="76700") # Ultrasound Abdomen
    c2 = make_claim("c2", service_code="76801") # Ultrasound Obstetric
    pathway, fam, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.SPECIALTY_SPECIFIC_CPT_RANGE
    assert fam == SpecialtyCodeFamily.RADIOLOGY_ULTRASOUND


def test_25_pathway_c_different_radiology_subranges_fail():
    # 71045 (Diagnostic 70010-76499) vs 76700 (Ultrasound 76506-76999)
    c1 = make_claim("c1", service_code="71045")
    c2 = make_claim("c2", service_code="76700")
    pathway, _, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.INELIGIBLE


def test_26_pathway_c_pathology_panels_range():
    # CPT 80047 - 80081
    c1 = make_claim("c1", service_code="80053") # Comprehensive metabolic panel
    c2 = make_claim("c2", service_code="80076") # Hepatic function panel
    pathway, fam, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.SPECIALTY_SPECIFIC_CPT_RANGE
    assert fam == SpecialtyCodeFamily.PATHOLOGY_PANELS


def test_27_pathway_c_anesthesiology_range():
    # CPT 00100 - 01999
    c1 = make_claim("c1", service_code="00140")
    c2 = make_claim("c2", service_code="00400")
    pathway, fam, chk = evaluate_similar_condition_pathways([c1, c2])
    assert pathway == SimilarityPathway.SPECIALTY_SPECIFIC_CPT_RANGE
    assert fam == SpecialtyCodeFamily.ANESTHESIOLOGY


def test_28_modifiers_do_not_count_as_separate_lines():
    line = BatchCandidateClaimLine(
        line_id="l1", claim_id="c1", line_number=1, service_code="99285", service_date=date(2026, 11, 10), modifiers=["26", "59"]
    )
    count = count_qualified_line_items([line])
    assert count == 1


def test_29_anesthesia_qualifying_circumstances_do_not_add_to_line_count():
    l1 = BatchCandidateClaimLine(
        line_id="l1", claim_id="c1", line_number=1, service_code="00140", service_date=date(2026, 11, 10)
    )
    l2 = BatchCandidateClaimLine(
        line_id="l2", claim_id="c1", line_number=2, service_code="99100", service_date=date(2026, 11, 10), is_anesthesia_qualifying_circumstance=True
    )
    count = count_qualified_line_items([l1, l2])
    assert count == 1


# ---------------------------------------------------------------------------
# D. Timing & Business Day Tests (32–44)
# ---------------------------------------------------------------------------

def test_32_service_dates_within_30_business_days():
    # 20 business days apart
    c1 = make_claim("c1", service_date=date(2026, 11, 2))
    c2 = make_claim("c2", service_date=date(2026, 11, 20))
    b_days, earliest, latest, res = validate_service_date_window([c1, c2])
    assert res.passed is True
    assert b_days <= 30


def test_33_service_dates_exceeding_30_business_days_fail():
    c1 = make_claim("c1", service_date=date(2026, 11, 2))
    c2 = make_claim("c2", service_date=date(2026, 12, 28)) # ~40 business days
    b_days, earliest, latest, res = validate_service_date_window([c1, c2])
    assert res.passed is False
    assert b_days > 30


def test_34_business_days_excludes_weekends_and_holidays():
    # Nov 26, 2026 is Thanksgiving (Federal Holiday)
    # Nov 25 (Wed), Nov 26 (Thu - Holiday), Nov 27 (Fri), Nov 28 (Sat), Nov 29 (Sun), Nov 30 (Mon)
    b_days = calculate_business_days_between(date(2026, 11, 25), date(2026, 11, 30))
    # Days: Wed (1), Thu (holiday, 0), Fri (1), Sat (0), Sun (0), Mon (1) = 3 business days
    assert b_days == 3


def test_35_open_negotiation_duration_less_than_30_business_days_fails():
    c1 = make_claim(
        "c1",
        on_start=date(2026, 11, 2),
        on_end=date(2026, 11, 16), # only 10 business days
    )
    res = validate_open_negotiation([c1])
    assert res.passed is False
    assert "< 30 business days" in res.details


def test_36_open_negotiation_gap_exceeds_4_business_days():
    c1 = make_claim(
        "c1",
        on_start=date(2026, 11, 2),
        on_end=date(2026, 12, 15), # 31 business days (valid ON)
    )
    # Intended initiation date is 10 business days after ON end
    res = validate_open_negotiation([c1], as_of_date=date(2026, 12, 30))
    assert res.passed is False
    assert "> 4 business days limit" in res.details


def test_37_active_cooling_off_fails():
    c1 = make_claim("c1", cooling_off_active=True, cooling_start=date(2026, 11, 1), cooling_end=date(2026, 12, 15))
    res = validate_cooling_off([c1], BatchingRuleVersion.CMS_2026_UPDATED)
    assert res.passed is False
    assert "active statutory cooling-off" in res.details


def test_37a_cooling_off_batched_legacy_pre_nov_1_2026():
    """Batched dispute with open negotiation starting prior to Nov 1, 2026: 90 calendar days."""
    rule_id, duration, basis, citation = resolve_cooling_off_rule_and_duration(
        dispute_type="BATCHED",
        open_negotiation_start_date=date(2026, 10, 31),
    )
    assert rule_id == "RULE-COOLING-OFF-BATCHED-LEGACY"
    assert duration == 90
    assert basis == "CALENDAR_DAYS"
    assert "45 CFR § 149.510(c)(4)(vi)" in citation


def test_37b_cooling_off_batched_2026_on_or_after_nov_1_2026():
    """Batched dispute with open negotiation starting on or after Nov 1, 2026: 30 business days."""
    rule_id, duration, basis, citation = resolve_cooling_off_rule_and_duration(
        dispute_type="BATCHED",
        open_negotiation_start_date=date(2026, 11, 1),
    )
    assert rule_id == "RULE-COOLING-OFF-BATCHED-2026"
    assert duration == 30
    assert basis == "BUSINESS_DAYS"
    assert "91 FR 33900" in citation


def test_37c_cooling_off_single_dispute_90_calendar_days():
    """Single dispute: 90 calendar days regardless of open-negotiation start date."""
    # Even on or after Nov 1, 2026, single disputes remain 90 calendar days
    rule_id, duration, basis, _ = resolve_cooling_off_rule_and_duration(
        dispute_type="SINGLE",
        open_negotiation_start_date=date(2026, 12, 1),
    )
    assert rule_id == "RULE-COOLING-OFF-SINGLE-BUNDLED"
    assert duration == 90
    assert basis == "CALENDAR_DAYS"


def test_37d_cooling_off_bundled_dispute_90_calendar_days():
    """Bundled dispute: 90 calendar days regardless of open-negotiation start date."""
    rule_id, duration, basis, _ = resolve_cooling_off_rule_and_duration(
        dispute_type="BUNDLED",
        open_negotiation_start_date=date(2026, 12, 1),
    )
    assert rule_id == "RULE-COOLING-OFF-SINGLE-BUNDLED"
    assert duration == 90
    assert basis == "CALENDAR_DAYS"


def test_37e_cooling_off_consumes_a06_assessment():
    """A07 consumes A06 persisted timing assessment without independently recalculating deadlines."""
    class MockA06Assessment:
        is_prohibited = True
        prohibition_end_date = date(2026, 12, 20)

    def mock_a06_lookup(ass_id: str):
        if ass_id == "a06-assessment-123":
            return MockA06Assessment()
        return None

    c1 = make_claim("c1")
    c1.a06_assessment_id = "a06-assessment-123"
    c1.is_cooling_off_active = None  # Not yet resolved locally

    res = validate_cooling_off([c1], BatchingRuleVersion.CMS_2026_UPDATED, a06_assessment_lookup=mock_a06_lookup)
    assert res.passed is False
    assert "active statutory cooling-off" in res.details
    assert "2026-12-20" in res.details
    assert c1.is_cooling_off_active is True
    assert c1.cooling_off_end_date == date(2026, 12, 20)


def test_38_missing_open_negotiation_date_unresolved():
    c1 = make_claim("c1")
    c1.open_negotiation_start_date = None
    res = validate_open_negotiation([c1])
    assert res.passed is False
    assert res.is_unresolved is True


# ---------------------------------------------------------------------------
# E. Line-Item Limits & Group Splitting (45–50)
# ---------------------------------------------------------------------------

def test_45_exactly_50_qualified_lines_passes():
    lines = [
        BatchCandidateClaimLine(
            line_id=f"l-{i}", claim_id=f"c-{i}", line_number=1, service_code="99285", service_date=date(2026, 11, 10)
        )
        for i in range(50)
    ]
    count, chk = validate_line_item_limit(lines, BatchingRuleVersion.CMS_2026_UPDATED)
    assert count == 50
    assert chk.passed is True


def test_46_51_lines_fails_without_splitting():
    lines = [
        BatchCandidateClaimLine(
            line_id=f"l-{i}", claim_id=f"c-{i}", line_number=1, service_code="99285", service_date=date(2026, 11, 10)
        )
        for i in range(51)
    ]
    count, chk = validate_line_item_limit(lines, BatchingRuleVersion.CMS_2026_UPDATED)
    assert count == 51
    assert chk.passed is False
    assert "exceeds 50 line-item statutory maximum" in chk.details


def test_47_120_compatible_lines_split_into_valid_batches():
    claims = [make_claim(f"c-{i}", service_code="99285") for i in range(120)]
    service = BatchingIntelligenceService()
    req = BatchGenerationRequest(
        tenant_id="tenant-001",
        claims=claims,
        use_llm_assist=False,
        split_oversized=True,
    )
    res = service.generate_and_validate_batches(req)
    assert len(res.proposed_batches) == 3
    # 50, 50, 20
    assert res.proposed_batches[0].qualified_line_item_count == 50
    assert res.proposed_batches[1].qualified_line_item_count == 50
    assert res.proposed_batches[2].qualified_line_item_count == 20
    for b in res.proposed_batches:
        assert b.status == BatchingEligibilityStatus.ELIGIBLE


def test_48_bundled_payment_arrangement_excluded():
    c1 = make_claim("c1", is_bundled=True)
    res = evaluate_bundled_arrangement([c1])
    assert res is not None
    assert res.passed is False
    assert "bundled payment arrangement" in res.details


# ---------------------------------------------------------------------------
# F. Ollama AI Grouping & Fallback Tests (51–61)
# ---------------------------------------------------------------------------

def test_51_ollama_custom_caller_success():
    def mock_ollama_caller(sys_prompt: str, user_prompt: str) -> str:
        return json.dumps({
            "proposed_groups": [
                {
                    "candidate_group_id": "cg-1",
                    "claim_ids": ["c1", "c2"],
                    "line_ids": ["line-c1-1", "line-c2-1"],
                    "proposed_similarity_pathway": "SAME_OR_COMPARABLE_SERVICE_CODE",
                    "candidate_code_relationships": ["99285 <=> 99285"],
                    "supporting_facts": ["Same NPI", "Same Payer"],
                    "missing_facts": [],
                    "potential_conflicts": [],
                    "explanation": "Mock Ollama grouped 2 emergency claims.",
                }
            ],
            "unassigned_claim_ids": [],
            "review_required_items": [],
        })

    grouper = OllamaBatchGrouper(custom_caller=mock_ollama_caller)
    c1 = make_claim("c1", service_code="99285")
    c2 = make_claim("c2", service_code="99285")
    proposal, meta = grouper.propose_candidate_batches([c1, c2], "CMS 2026 Context")
    assert len(proposal.proposed_groups) == 1
    assert proposal.proposed_groups[0].proposed_similarity_pathway == SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE
    assert meta["used_ai"] is True


def test_52_ollama_malformed_json_triggers_deterministic_fallback():
    def malformed_caller(sys_prompt: str, user_prompt: str) -> str:
        return "I am an AI and I think these claims belong together: {not valid json}"

    grouper = OllamaBatchGrouper(custom_caller=malformed_caller)
    c1 = make_claim("c1", service_code="99285")
    proposal, meta = grouper.propose_candidate_batches([c1], "Context")
    assert meta["fallback_used"] is True
    assert len(proposal.proposed_groups) == 1


def test_53_ollama_unknown_claim_ids_stripped():
    def unknown_caller(sys_prompt: str, user_prompt: str) -> str:
        return json.dumps({
            "proposed_groups": [
                {
                    "candidate_group_id": "cg-1",
                    "claim_ids": ["c1", "c999_fake_claim"],
                    "line_ids": ["line-c1-1", "fake-line"],
                    "proposed_similarity_pathway": "SAME_OR_COMPARABLE_SERVICE_CODE",
                    "explanation": "Grouped with hallucinated claim.",
                }
            ]
        })

    grouper = OllamaBatchGrouper(custom_caller=unknown_caller)
    c1 = make_claim("c1", service_code="99285")
    proposal, meta = grouper.propose_candidate_batches([c1], "Context")
    assert proposal.proposed_groups[0].claim_ids == ["c1"]
    assert proposal.proposed_groups[0].line_ids == ["line-c1-1"]


def test_54_ollama_duplicate_line_assignments_deduped():
    def dup_caller(sys_prompt: str, user_prompt: str) -> str:
        return json.dumps({
            "proposed_groups": [
                {
                    "candidate_group_id": "cg-1",
                    "claim_ids": ["c1"],
                    "line_ids": ["line-c1-1"],
                    "proposed_similarity_pathway": "SAME_OR_COMPARABLE_SERVICE_CODE",
                    "explanation": "Group 1",
                },
                {
                    "candidate_group_id": "cg-2",
                    "claim_ids": ["c1"],
                    "line_ids": ["line-c1-1"], # Duplicate assignment!
                    "proposed_similarity_pathway": "SAME_OR_COMPARABLE_SERVICE_CODE",
                    "explanation": "Group 2 duplicate",
                },
            ]
        })

    grouper = OllamaBatchGrouper(custom_caller=dup_caller)
    c1 = make_claim("c1", service_code="99285")
    proposal, _ = grouper.propose_candidate_batches([c1], "Context")
    # Second group with duplicate line is discarded
    assert len(proposal.proposed_groups) == 1
    assert proposal.proposed_groups[0].candidate_group_id == "cg-1"


def test_55_real_local_ollama_smoke():
    """Optional smoke test against the live local Ollama server if running."""
    grouper = OllamaBatchGrouper()
    if not grouper.is_available():
        pytest.skip("Local Ollama daemon not reachable on port 11434")
    c1 = make_claim("c1", service_code="99285")
    c2 = make_claim("c2", service_code="99285")
    proposal, meta = grouper.propose_candidate_batches([c1, c2], "CMS 2026 Context")
    assert meta["used_ai"] is True
    assert len(proposal.proposed_groups) >= 1


# ---------------------------------------------------------------------------
# G. Agent & API Integration Tests
# ---------------------------------------------------------------------------

def test_60_agent_full_pipeline_eligible():
    agent = BatchingIntelligenceAgent()
    c1 = make_claim("c1", service_code="99285")
    c2 = make_claim("c2", service_code="99285")
    req = BatchGenerationRequest(
        tenant_id="tenant-acme",
        claims=[c1, c2],
        use_llm_assist=False,
    )
    result = agent.generate_batches(req)
    assert result.tenant_id == "tenant-acme"
    assert len(result.proposed_batches) == 1
    batch = result.proposed_batches[0]
    assert batch.status == BatchingEligibilityStatus.ELIGIBLE
    assert batch.qualified_line_item_count == 2


def test_61_api_generate_and_review_workflow():
    payload = {
        "tenant_id": "tenant-test-api",
        "use_llm_assist": False,
        "claims": [
            {
                "claim_id": "clm-api-1",
                "provider_npi": "1992837465",
                "payer_id": "PAYER-BCBS",
                "patient_id": "p1",
                "encounter_id": "e1",
                "open_negotiation_start_date": "2026-11-10",
                "open_negotiation_end_date": "2026-12-23",
                "is_idr_eligible": True,
                "statutory_regime": "FEDERAL_NSA",
                "lines": [
                    {
                        "line_id": "l-api-1",
                        "claim_id": "clm-api-1",
                        "line_number": 1,
                        "service_code": "99285",
                        "service_date": "2026-11-05",
                    }
                ],
            }
        ],
    }

    # 1. POST /generate
    res = client.post(
        "/api/v1/provider-preidr/batching/generate",
        json=payload,
        headers={"X-Tenant-ID": "tenant-test-api"},
    )
    assert res.status_code == 200
    data = res.json()
    assessment_id = data["assessment_id"]
    assert len(data["proposed_batches"]) == 1
    assert data["proposed_batches"][0]["status"] == "ELIGIBLE"

    # 2. GET /{assessment_id}
    res_get = client.get(
        f"/api/v1/provider-preidr/batching/{assessment_id}",
        headers={"X-Tenant-ID": "tenant-test-api"},
    )
    assert res_get.status_code == 200
    assert res_get.json()["assessment_id"] == assessment_id

    # 3. Tenant Isolation Check: accessing from different tenant returns 404
    res_iso = client.get(
        f"/api/v1/provider-preidr/batching/{assessment_id}",
        headers={"X-Tenant-ID": "different-tenant"},
    )
    assert res_iso.status_code == 404

    # 4. POST /{assessment_id}/review
    res_rev = client.post(
        f"/api/v1/provider-preidr/batching/{assessment_id}/review",
        json={"reviewer_decision": "APPROVED", "reviewer_notes": "Reviewed and confirmed compliant."},
        headers={"X-Tenant-ID": "tenant-test-api"},
    )
    assert res_rev.status_code == 200
    assert res_rev.json()["proposed_batches"][0]["human_review_status"] == "APPROVED"


def test_62_langgraph_invocation_only_when_explicitly_requested():
    """Verify that A07 never executes automatically; requires explicit run_batching_intelligence=True."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a07_batching_intelligence
    from backend.app.modules.provider_preidr.graph.workflow import route_after_a10

    # 1. When run_batching_intelligence is missing or False, router routes to END
    state_without_flag = {"organization_id": "org-test"}
    next_step = route_after_a10(state_without_flag)
    assert next_step == "__end__"

    # 2. When node is executed with missing flag, it returns SKIPPED immediately without running Ollama
    res = node_a07_batching_intelligence(state_without_flag)
    assert res["current_step"] == "a07_batching_intelligence"
    assert res["batching_status"] == "SKIPPED"
    assert res["proposed_batches_count"] == 0

    # 3. When run_batching_intelligence is True, router routes to a07_batching_intelligence
    state_with_flag = {"organization_id": "org-test", "run_batching_intelligence": True}
    next_step_active = route_after_a10(state_with_flag)
    assert next_step_active == "a07_batching_intelligence"


def test_64_langgraph_node_invokes_ollama_when_enabled(monkeypatch):
    """Verify that setting use_ollama_batching=True in workflow state actually invokes Ollama."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a07_batching_intelligence
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.agent import a07_agent

    captured = {}

    def mock_generate_batches(req):
        captured["use_llm_assist"] = req.use_llm_assist
        captured["tenant_id"] = req.tenant_id
        # Call underlying service with a mocked grouper caller
        return a07_agent.service.generate_and_validate_batches(req)

    monkeypatch.setattr(a07_agent, "generate_batches", mock_generate_batches)

    # 1. Deterministic mode (use_ollama_batching=False)
    state_det = {
        "organization_id": "org-test",
        "claim_id": "claim-001",
        "run_batching_intelligence": True,
        "is_idr_eligible": True,
        "idr_statutory_regime": "FEDERAL_NSA",
        "use_ollama_batching": False,
        "canonical_claim": {
            "billing_npi": "1992837465",
            "payer_id": "PAYER-001",
            "lines": [{"line_id": "l1", "service_code": "99285", "service_date": "2026-11-10"}],
        },
    }
    res_det = node_a07_batching_intelligence(state_det)
    assert captured.get("use_llm_assist") is False
    assert res_det["batching_llm_metadata"]["used_ai"] is False

    # 2. Ollama mode (use_ollama_batching=True)
    state_ollama = dict(state_det)
    state_ollama["use_ollama_batching"] = True

    # Mock Ollama custom caller to verify invocation
    def mock_ollama_caller(sys_prompt, user_prompt):
        captured["ollama_called"] = True
        return json.dumps({
            "proposed_groups": [
                {
                    "candidate_group_id": "cg-node-1",
                    "claim_ids": ["claim-001"],
                    "line_ids": ["l1"],
                    "proposed_similarity_pathway": "SAME_OR_COMPARABLE_SERVICE_CODE",
                    "explanation": "Grouped by Ollama via LangGraph node",
                }
            ],
            "unassigned_claim_ids": [],
            "review_required_items": [],
        })

    monkeypatch.setattr(a07_agent.service.grouper, "custom_caller", mock_ollama_caller)
    res_ollama = node_a07_batching_intelligence(state_ollama)

    assert captured.get("use_llm_assist") is True
    assert captured.get("ollama_called") is True
    assert res_ollama["batching_llm_metadata"]["used_ai"] is True
    assert res_ollama["proposed_batches_count"] == 1


def test_65_langgraph_node_ollama_failure_fallback(monkeypatch):
    """Verify that if Ollama raises an error or times out, LangGraph node falls back deterministically."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a07_batching_intelligence
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.agent import a07_agent

    def failing_ollama_caller(sys_prompt, user_prompt):
        raise TimeoutError("Ollama service timed out after 30s")

    monkeypatch.setattr(a07_agent.service.grouper, "custom_caller", failing_ollama_caller)

    state = {
        "organization_id": "org-fallback-test",
        "claim_id": "claim-fallback-1",
        "run_batching_intelligence": True,
        "is_idr_eligible": True,
        "idr_statutory_regime": "FEDERAL_NSA",
        "use_ollama_batching": True,
        "canonical_claim": {
            "billing_npi": "1992837465",
            "payer_id": "PAYER-001",
            "lines": [{"line_id": "l1", "service_code": "99285", "service_date": "2026-11-10"}],
        },
    }

    res = node_a07_batching_intelligence(state)
    assert res["current_step"] == "a07_batching_intelligence"
    assert res["proposed_batches_count"] == 1
    assert res["batching_llm_metadata"]["used_ai"] is False
    assert res["batching_llm_metadata"]["fallback_used"] is True
    assert "error" in res["batching_llm_metadata"]



def test_63_batch_persistence_roundtrip():
    """Verify repository storage, tenant isolation, input hashing, and reviewer updates."""
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.assessment_repository import (
        BatchAssessmentRepository,
        compute_batch_input_hash,
    )

    repo = BatchAssessmentRepository()
    agent = BatchingIntelligenceAgent(repository=repo)
    c1 = make_claim("c1", service_code="99285")
    req = BatchGenerationRequest(
        tenant_id="tenant-persist-test",
        claims=[c1],
        use_llm_assist=False,
    )
    ass = agent.generate_batches(req)
    ass_id = ass.assessment_id

    # Verify input hash computation
    inp_hash = compute_batch_input_hash(ass)
    assert len(inp_hash) == 64

    # Verify retrieval
    retrieved = repo.get_assessment("tenant-persist-test", ass_id)
    assert retrieved is not None
    assert retrieved.assessment_id == ass_id

    # Verify tenant isolation
    assert repo.get_assessment("wrong-tenant", ass_id) is None

    # Verify recording reviewer decision
    updated = repo.record_human_review(
        tenant_id="tenant-persist-test",
        assessment_id=ass_id,
        decision=HumanReviewStatus.APPROVED,
        reviewer_notes="Confirmed compliant under CMS FY2026 rules.",
        reviewed_by="auditor-001",
    )
    assert updated is not None
    assert updated.human_review_status == HumanReviewStatus.APPROVED
    assert updated.reviewer_decision == HumanReviewStatus.APPROVED
    assert updated.reviewer_notes == "Confirmed compliant under CMS FY2026 rules."

