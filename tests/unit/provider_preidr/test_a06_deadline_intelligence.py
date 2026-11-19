"""Unit tests for Agent A06: Deadline Intelligence Engine.

Validates statutory business day calculations, US federal holidays (5 U.S.C. § 6103),
No Surprises Act deadlines (45 CFR § 149.510), urgency classification, local Ollama narrative,
and FastAPI routes.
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
    DeadlineStage,
    DeadlineUrgency,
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


def test_open_negotiation_30_business_days(test_org_id, test_claim_id):
    """Open negotiation period is exactly 30 business days under 45 CFR § 149.510(b)(1)."""
    agent = DeadlineIntelligenceAgent()
    # Trigger date: Monday June 1, 2026
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 6, 1),
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)

    assert len(output.milestones) == 5
    m1 = output.milestones[0]
    assert m1.stage == DeadlineStage.OPEN_NEGOTIATION
    assert m1.statutory_duration == 30
    assert m1.calculation_basis == CalculationBasis.BUSINESS_DAYS
    assert m1.statutory_citation == "45 CFR § 149.510(b)(1)"
    # June 1 + 30 business days (skipping weekends & Juneteenth June 19 holiday)
    # Should fall in mid-July
    assert m1.due_date > date(2026, 7, 10)
    assert m1.business_days_remaining == 30
    assert m1.urgency == DeadlineUrgency.HEALTHY


def test_federal_idr_initiation_4_business_days(test_org_id, test_claim_id):
    """Federal IDR Initiation is 4 business days following end of open negotiation (45 CFR § 149.510(b)(2))."""
    agent = DeadlineIntelligenceAgent()
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 6, 1),
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)
    m2 = output.milestones[1]

    assert m2.stage == DeadlineStage.IDR_INITIATION
    assert m2.statutory_duration == 4
    assert m2.calculation_basis == CalculationBasis.BUSINESS_DAYS
    assert m2.statutory_citation == "45 CFR § 149.510(b)(2)"
    # Due date must be 4 business days after m1.due_date
    engine = StatutoryDeadlineEngine()
    holidays = engine.get_holidays_for_years(2026, 2026)
    expected_due, _ = engine.add_business_days(output.milestones[0].due_date, 4, holidays)
    assert m2.due_date == expected_due


def test_entity_selection_and_offer_submission_milestones(test_org_id, test_claim_id):
    """Entity selection (3 business days) and offer submission (10 business days)."""
    agent = DeadlineIntelligenceAgent()
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 6, 1),
        include_llm_narrative=False,
    )
    output = agent.evaluate(req)

    m3 = output.milestones[2]
    assert m3.stage == DeadlineStage.ENTITY_SELECTION
    assert m3.statutory_duration == 3
    assert m3.statutory_citation == "45 CFR § 149.510(c)(1)(i)"

    m4 = output.milestones[3]
    assert m4.stage == DeadlineStage.OFFER_SUBMISSION
    assert m4.statutory_duration == 10
    assert m4.statutory_citation == "45 CFR § 149.510(c)(1)(iv)"

    m5 = output.milestones[4]
    assert m5.stage == DeadlineStage.COOLING_OFF_PERIOD
    assert m5.statutory_duration == 90
    assert m5.calculation_basis == CalculationBasis.CALENDAR_DAYS
    assert m5.statutory_citation == "45 CFR § 149.510(c)(4)(vi)"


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


def test_deterministic_procedural_narrative_generation(test_org_id, test_claim_id):
    """Deterministic fallback produces authoritative statutory narrative."""
    advisor = DeadlineLLMAdvisorService(llm_caller=None)
    narrative, actions, is_llm = advisor._generate_deterministic_narrative(
        current_stage="OPEN_NEGOTIATION",
        next_deadline_name="Open Negotiation Period",
        next_deadline_date=date(2026, 7, 15),
        business_days_remaining=2,
        overall_urgency="CRITICAL",
        statutory_regime="FEDERAL_NSA",
    )
    assert is_llm is False
    assert "CRITICAL TIMELINE ALERT" in narrative
    assert len(actions) >= 3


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
        current_stage="OPEN_NEGOTIATION",
        next_deadline_name="Open Negotiation Period",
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
        "statutory_regime": "FEDERAL_NSA",
        "include_llm_narrative": True,
    }
    res_eval = client.post("/api/v1/provider-preidr/deadline-intelligence/evaluate", json=eval_payload)
    assert res_eval.status_code == 200
    eval_data = res_eval.json()
    assert eval_data["agent_id"] == "A06_DEADLINE_INTELLIGENCE"
    assert eval_data["claim_id"] == str(test_claim_id)
    assert len(eval_data["milestones"]) == 5
    assert eval_data["overall_urgency"] in ("HEALTHY", "WARNING", "CRITICAL", "EXPIRED")
    assert len(eval_data["recommended_actions"]) >= 1

    # 3. GET claim deadlines endpoint
    res_claim = client.get(
        f"/api/v1/provider-preidr/deadline-intelligence/claims/{test_claim_id}"
        f"?organization_id={test_org_id}&remittance_date=2026-06-01"
    )
    assert res_claim.status_code == 200
    claim_data = res_claim.json()
    assert claim_data["claim_id"] == str(test_claim_id)
    assert claim_data["next_deadline_name"] is not None
