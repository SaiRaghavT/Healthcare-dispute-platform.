"""Unit tests for Agent A06: Deadline Intelligence Engine (2026 Regulatory Compliance).

Validates statutory business day calculations, US federal holidays (5 U.S.C. § 6103),
No Surprises Act deadlines (45 CFR § 149.510), 2026 CMS Federal IDR Operations Rules:
- 30-business-day open negotiation initiation window from remittance date.
- 30-business-day open negotiation period from portal notice date.
- 4-business-day IDR initiation window.
- 3-business-day certified IDR entity selection.
- 10-business-day final offer and $15.00 statutory administrative fee submission.
- Cooling-off logic:
    * Single dispute: 90 calendar days prohibition, followed by 30 business days subsequent initiation window.
    * Batched dispute: 30 business days prohibition, followed by 4 business days subsequent initiation window.
    * Absence of prior determination: strictly NOT_APPLICABLE (no manufactured cooling-off).
- Urgency tiers, local Ollama procedural narrative, and FastAPI endpoints.
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.agent import (
    DeadlineIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.calendar_rules import (
    StatutoryDeadlineEngine,
    get_us_federal_holidays,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.llm_advisor import (
    DeadlineLLMAdvisorService,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineRequest,
    CalculationBasis,
    CoolingOffStatus,
    DeadlineStage,
    DeadlineUrgency,
    DisputeType,
    PriorDisputeReference,
    RegulatoryRuleVersion,
)
from backend.app.modules.provider_preidr.api.application import app


@pytest.fixture
def test_org_id() -> UUID:
    return UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def test_claim_id() -> UUID:
    return UUID("99999999-9999-4999-8999-999999999999")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_us_federal_holidays_generation_and_observance():
    """Verify that all 11 statutory US federal holidays are properly generated with observance."""
    holidays_2026 = get_us_federal_holidays(2026)

    # 2026 Memorial Day: Last Monday in May = May 25, 2026
    assert date(2026, 5, 25) in holidays_2026
    assert "Memorial Day" in holidays_2026[date(2026, 5, 25)]

    # 2026 Independence Day: July 4 is Saturday -> Observed Friday July 3, 2026
    assert date(2026, 7, 3) in holidays_2026
    assert "Independence Day (Observed)" in holidays_2026[date(2026, 7, 3)]

    # 2026 Thanksgiving: 4th Thursday in November = Nov 26, 2026
    assert date(2026, 11, 26) in holidays_2026
    assert "Thanksgiving Day" in holidays_2026[date(2026, 11, 26)]

    # 2026 Christmas Day: Dec 25, 2026 is Friday
    assert date(2026, 12, 25) in holidays_2026
    assert "Christmas Day" in holidays_2026[date(2026, 12, 25)]


def test_business_day_addition_skips_weekends_and_holidays():
    """Adding business days must strictly skip weekends and federal holidays."""
    engine = StatutoryDeadlineEngine()
    holidays = {
        date(2026, 7, 3): "Independence Day (Observed)",
    }

    # Start on Thursday July 2, 2026.
    # Day 1: July 3 is Holiday (skipped)
    # July 4, 5 are Sat/Sun (skipped)
    # Day 1: Monday July 6
    # Day 2: Tuesday July 7
    due_date, observed = engine.add_business_days(date(2026, 7, 2), 2, holidays)
    assert due_date == date(2026, 7, 7)
    assert any("Independence Day" in h for h in observed)


def test_open_negotiation_initiation_and_period_under_2026_rules(test_org_id, test_claim_id):
    """Under 2026 rules, open negotiation initiation is 30 business days from remittance."""
    agent = DeadlineIntelligenceAgent()
    # Trigger date: Monday June 1, 2026
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 6, 1),
        regulatory_rule_version=RegulatoryRuleVersion.NSA_2026_OPERATIONS,
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)

    # Standard chain without prior dispute has 5 milestones
    assert len(output.milestones) == 5

    # Milestone 0: Open Negotiation Initiation Deadline
    m0 = output.milestones[0]
    assert m0.stage == DeadlineStage.OPEN_NEGOTIATION_INITIATION
    assert m0.statutory_duration == 30
    assert m0.calculation_basis == CalculationBasis.BUSINESS_DAYS
    assert m0.statutory_citation == "45 CFR § 149.510(b)(1)"
    assert m0.business_days_remaining == 30
    assert m0.urgency == DeadlineUrgency.HEALTHY

    # Milestone 1: Open Negotiation Period
    m1 = output.milestones[1]
    assert m1.stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD
    assert m1.statutory_duration == 30

    # Cooling-off must be strictly NOT_APPLICABLE when no prior dispute exists
    assert output.cooling_off_assessment.status == CoolingOffStatus.NOT_APPLICABLE
    assert output.cooling_off_assessment.is_prohibited is False
    assert output.cooling_off_assessment.prohibition_end_date is None


def test_open_negotiation_portal_notice_trigger_distinction(test_org_id, test_claim_id):
    """When open negotiation notice is submitted via portal, the 30-business-day negotiation period begins."""
    agent = DeadlineIntelligenceAgent()
    engine = StatutoryDeadlineEngine()
    holidays = engine.get_holidays_for_years(2026, 2026)

    # Remittance received June 1, notice submitted in portal June 15
    notice_date = date(2026, 6, 15)
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        open_negotiation_notice_date=notice_date,
        as_of_date=date(2026, 6, 16),
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)

    # Milestone 1 trigger date must match portal notice date
    m1 = output.milestones[1]
    assert m1.stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD
    assert m1.trigger_date == notice_date
    expected_period_due, _ = engine.add_business_days(notice_date, 30, holidays)
    assert m1.due_date == expected_period_due
    assert output.current_dispute_stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD


def test_cooling_off_single_dispute_90_calendar_days_prohibition(test_org_id, test_claim_id):
    """Single dispute cooling-off: 90 calendar days prohibition followed by 30 business days subsequent window."""
    agent = DeadlineIntelligenceAgent()
    engine = StatutoryDeadlineEngine()
    holidays = engine.get_holidays_for_years(2026, 2026)

    # Prior determination on April 1, 2026
    det_date = date(2026, 4, 1)
    expected_prohibition_end = det_date + timedelta(days=90)  # June 30, 2026
    expected_subsequent_window_end, _ = engine.add_business_days(expected_prohibition_end, 30, holidays)

    prior_ref = PriorDisputeReference(
        prior_dispute_id="DISP-PREV-001",
        prior_determination_date=det_date,
        prior_dispute_type=DisputeType.SINGLE,
        same_payer_party=True,
        overlapping_service_code=True,
    )

    # Case 1: As of May 1, 2026 (During active 90-calendar-day prohibition)
    req_active = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 15),
        as_of_date=date(2026, 5, 1),
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output_active = agent.evaluate(req_active)

    assert output_active.cooling_off_assessment.status == CoolingOffStatus.ACTIVE_PROHIBITION
    assert output_active.cooling_off_assessment.is_prohibited is True
    assert output_active.cooling_off_assessment.prohibition_end_date == expected_prohibition_end
    assert output_active.cooling_off_assessment.prohibition_duration == 90
    assert output_active.cooling_off_assessment.prohibition_basis == CalculationBasis.CALENDAR_DAYS
    assert output_active.current_dispute_stage == DeadlineStage.COOLING_OFF_PROHIBITION
    # The milestone chain must include the cooling-off prohibition
    assert any(m.stage == DeadlineStage.COOLING_OFF_PROHIBITION for m in output_active.milestones)

    # Case 2: As of July 15, 2026 (Prohibition expired, inside 30-business-day subsequent IDR window)
    req_eligible = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 15),
        as_of_date=date(2026, 7, 15),
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output_eligible = agent.evaluate(req_eligible)

    assert output_eligible.cooling_off_assessment.status == CoolingOffStatus.ELIGIBLE_FOR_SUBSEQUENT_IDR
    assert output_eligible.cooling_off_assessment.is_prohibited is False
    assert output_eligible.cooling_off_assessment.subsequent_window_end_date == expected_subsequent_window_end
    assert output_eligible.cooling_off_assessment.subsequent_window_duration == 30
    assert output_eligible.cooling_off_assessment.business_days_remaining_in_window is not None
    assert output_eligible.cooling_off_assessment.business_days_remaining_in_window > 0

    # Case 3: As of December 1, 2026 (Subsequent window has expired)
    req_expired = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 15),
        as_of_date=date(2026, 12, 1),
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output_expired = agent.evaluate(req_expired)

    assert output_expired.cooling_off_assessment.status == CoolingOffStatus.SUBSEQUENT_WINDOW_EXPIRED
    assert output_expired.cooling_off_assessment.is_prohibited is False


def test_cooling_off_batched_dispute_30_business_days_prohibition(test_org_id, test_claim_id):
    """Batched dispute cooling-off: 30 business days prohibition followed by 4 business days subsequent window."""
    agent = DeadlineIntelligenceAgent()
    engine = StatutoryDeadlineEngine()
    holidays = engine.get_holidays_for_years(2026, 2026)

    # Prior determination on April 1, 2026
    det_date = date(2026, 4, 1)
    expected_prohibition_end, _ = engine.add_business_days(det_date, 30, holidays)
    expected_subsequent_window_end, _ = engine.add_business_days(expected_prohibition_end, 4, holidays)

    prior_ref = PriorDisputeReference(
        prior_dispute_id="DISP-BATCH-999",
        prior_determination_date=det_date,
        prior_dispute_type=DisputeType.BATCHED,
        same_payer_party=True,
        overlapping_service_code=True,
    )

    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 15),
        as_of_date=date(2026, 4, 20),
        dispute_type=DisputeType.BATCHED,
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)

    assert output.cooling_off_assessment.status == CoolingOffStatus.ACTIVE_PROHIBITION
    assert output.cooling_off_assessment.is_prohibited is True
    assert output.cooling_off_assessment.prohibition_duration == 30
    assert output.cooling_off_assessment.prohibition_basis == CalculationBasis.BUSINESS_DAYS
    assert output.cooling_off_assessment.prohibition_end_date == expected_prohibition_end
    assert output.cooling_off_assessment.subsequent_window_duration == 4
    assert output.cooling_off_assessment.subsequent_window_basis == CalculationBasis.BUSINESS_DAYS
    assert output.cooling_off_assessment.subsequent_window_end_date == expected_subsequent_window_end


def test_cooling_off_not_applicable_if_different_payer_or_service(test_org_id, test_claim_id):
    """Cooling-off only applies if same payer AND overlapping service code."""
    agent = DeadlineIntelligenceAgent()
    prior_diff_service = PriorDisputeReference(
        prior_determination_date=date(2026, 4, 1),
        prior_dispute_type=DisputeType.SINGLE,
        same_payer_party=True,
        overlapping_service_code=False,  # Different service code
    )
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 15),
        as_of_date=date(2026, 5, 1),
        prior_dispute=prior_diff_service,
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)
    assert output.cooling_off_assessment.status == CoolingOffStatus.NOT_APPLICABLE
    assert output.cooling_off_assessment.is_prohibited is False


def test_federal_idr_milestones_durations_and_citations(test_org_id, test_claim_id):
    """Verify statutory durations and citations for IDR initiation (4 BD), entity selection (3 BD), offer (10 BD)."""
    agent = DeadlineIntelligenceAgent()
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 6, 1),
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)

    # Milestone 2: IDR Initiation
    m2 = output.milestones[2]
    assert m2.stage == DeadlineStage.IDR_INITIATION
    assert m2.statutory_duration == 4
    assert m2.statutory_citation == "45 CFR § 149.510(b)(2)"

    # Milestone 3: Entity Selection
    m3 = output.milestones[3]
    assert m3.stage == DeadlineStage.ENTITY_SELECTION
    assert m3.statutory_duration == 3
    assert m3.statutory_citation == "45 CFR § 149.510(c)(1)(i)"

    # Milestone 4: Final Offer & Fee Submission
    m4 = output.milestones[4]
    assert m4.stage == DeadlineStage.OFFER_SUBMISSION
    assert m4.statutory_duration == 10
    assert m4.statutory_citation == "45 CFR § 149.510(c)(1)(iv)"
    assert "$15.00" in m4.description


def test_urgency_classification_expired_critical_warning_healthy():
    """Verify urgency thresholds."""
    engine = StatutoryDeadlineEngine()
    assert engine.calculate_urgency(-1) == DeadlineUrgency.EXPIRED
    assert engine.calculate_urgency(0) == DeadlineUrgency.CRITICAL
    assert engine.calculate_urgency(2) == DeadlineUrgency.CRITICAL
    assert engine.calculate_urgency(3) == DeadlineUrgency.CRITICAL
    assert engine.calculate_urgency(4) == DeadlineUrgency.WARNING
    assert engine.calculate_urgency(10) == DeadlineUrgency.WARNING
    assert engine.calculate_urgency(11) == DeadlineUrgency.HEALTHY


def test_deterministic_procedural_narrative_with_cooling_off():
    """Deterministic fallback produces authoritative cooling-off narrative when lockout is active."""
    advisor = DeadlineLLMAdvisorService(llm_caller=None)
    narrative, actions, is_llm = advisor._generate_deterministic_narrative(
        current_stage="COOLING_OFF_PROHIBITION",
        next_deadline_name="Cooling-Off Prohibition",
        next_deadline_date=date(2026, 6, 30),
        business_days_remaining=25,
        overall_urgency="WARNING",
        statutory_regime="FEDERAL_NSA",
        dispute_type="SINGLE",
        cooling_off_explanation="Statutory cooling-off period active through 2026-06-30.",
        is_cooling_off_prohibited=True,
    )
    assert is_llm is False
    assert "STATUTORY COOLING-OFF LOCKOUT" in narrative
    assert any("Hold Federal IDR portal submission" in act for act in actions)


def test_mock_llm_procedural_narrative():
    """Custom LLM caller generates enhanced narrative."""
    mock_json = """{
      "procedural_narrative": "Claim is in active 30-day open negotiation window. High priority response needed.",
      "recommended_actions": [
        "Issue formal Notice of Open Negotiation",
        "Engage payer settlement coordinator",
        "Prepare A11 benchmark documentation"
      ]
    }"""
    advisor = DeadlineLLMAdvisorService(llm_caller=lambda p: mock_json)
    narrative, actions, is_llm = advisor.generate_narrative(
        claim_id=str(uuid4()),
        current_stage="OPEN_NEGOTIATION_INITIATION",
        next_deadline_name="Open Negotiation Initiation Deadline",
        next_deadline_date=date(2026, 7, 15),
        business_days_remaining=15,
        overall_urgency="HEALTHY",
        statutory_regime="FEDERAL_NSA",
    )
    assert is_llm is True
    assert "30-day open negotiation window" in narrative
    assert len(actions) == 3


def test_deadline_intelligence_api_endpoints(client, test_org_id, test_claim_id):
    """Verify FastAPI routes: /evaluate, /claims/{claim_id}, and /health."""
    # 1. Health check
    res_health = client.get("/api/v1/provider-preidr/deadline-intelligence/health")
    assert res_health.status_code == 200
    health_data = res_health.json()
    assert health_data["agent"] == "A06 Deadline Intelligence"
    assert health_data["status"] == "healthy"
    assert "ollama_local_online" in health_data

    # 2. Evaluate endpoint
    eval_payload = {
        "claim_id": str(test_claim_id),
        "organization_id": str(test_org_id),
        "remittance_date": "2026-06-01",
        "dispute_type": "SINGLE",
        "regulatory_rule_version": "NSA_2026_OPERATIONS",
        "statutory_regime": "FEDERAL_NSA",
        "include_llm_narrative": False,
    }
    res_eval = client.post("/api/v1/provider-preidr/deadline-intelligence/evaluate", json=eval_payload)
    assert res_eval.status_code == 200
    eval_data = res_eval.json()
    assert eval_data["agent_id"] == "A06_DEADLINE_INTELLIGENCE"
    assert eval_data["claim_id"] == str(test_claim_id)
    assert eval_data["dispute_type"] == "SINGLE"
    assert eval_data["regulatory_rule_version"] == "NSA_2026_OPERATIONS"
    assert eval_data["cooling_off_assessment"]["status"] == "NOT_APPLICABLE"
    assert len(eval_data["milestones"]) == 5
    assert eval_data["overall_urgency"] in ("HEALTHY", "WARNING", "CRITICAL", "EXPIRED")
    assert len(eval_data["recommended_actions"]) >= 1

    # 3. GET claim deadlines endpoint
    res_claim = client.get(
        f"/api/v1/provider-preidr/deadline-intelligence/claims/{test_claim_id}"
        f"?organization_id={test_org_id}&remittance_date=2026-06-01&dispute_type=SINGLE"
    )
    assert res_claim.status_code == 200
    claim_data = res_claim.json()
    assert claim_data["claim_id"] == str(test_claim_id)
    assert claim_data["next_deadline_name"] is not None
    assert claim_data["cooling_off_assessment"]["status"] == "NOT_APPLICABLE"
