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


def reviewed_fact(event_date):
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import ReviewedDeadlineFact

    return ReviewedDeadlineFact(
        event_id=uuid4(), event_date=event_date, document_id=uuid4(), document_version=1,
        document_sha256="a" * 64, reviewer_id=uuid4(), source_reference="reviewed evidence", scope_key="claim",
    )


def evaluate_with_reviewed_close(agent, request):
    facts = {"open_negotiation_end_date": reviewed_fact(request.open_negotiation_end_date)}
    priors = [request.prior_dispute, *request.additional_prior_disputes]
    for prior in priors:
        if prior:
            facts[f"prior_determination_date:{prior.prior_dispute_id}"] = reviewed_fact(prior.prior_determination_date)
    return agent.evaluate(request, evidence=facts)


def reviewed_announcement():
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import RegulatoryAnnouncement

    return RegulatoryAnnouncement(
        source_id="synthetic", rule_id="RULE-ON-PERIOD-GATEWAY-2026",
        capability_id="FEDERAL_IDR_OPEN_NEGOTIATION_PORTAL", title="Synthetic boundary fixture",
        source_url="https://www.cms.gov/example", document_identifier="fixture-1",
        publication_date=date(2027, 1, 15), retrieved_date=date(2027, 1, 15),
        reviewed_date=date(2027, 1, 16), verification_status="VERIFIED", reviewer_id="reviewer",
        sha256="b" * 64,
    )


@pytest.fixture
def test_org_id() -> UUID:
    return UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def test_claim_id() -> UUID:
    return UUID("99999999-9999-4999-8999-999999999999")


@pytest.fixture
def client(monkeypatch) -> TestClient:
    monkeypatch.setattr(DeadlineLLMAdvisorService, "_check_ollama", lambda self: False)
    monkeypatch.setattr(DeadlineLLMAdvisorService, "is_available", lambda self: False)
    from backend.app.core.database import get_db
    from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context

    class ClaimLookup:
        def scalar(self, statement):
            return uuid4()

        def scalars(self, statement):
            return []

    monkeypatch.setitem(app.dependency_overrides, get_provider_context, lambda: ProviderContext(
        UUID("11111111-1111-4111-8111-111111111111"), uuid4(),
    ))
    monkeypatch.setitem(app.dependency_overrides, get_db, ClaimLookup)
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
    assert m0.business_days_remaining == 29
    assert m0.due_date == date(2026, 7, 14)
    assert all(m.is_projected for m in output.milestones[1:])
    assert m0.urgency == DeadlineUrgency.HEALTHY

    # Milestone 1: Open Negotiation Period
    m1 = output.milestones[1]
    assert m1.stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD
    assert m1.statutory_duration == 30

    # Cooling-off must be strictly NOT_APPLICABLE when no prior dispute exists
    assert output.cooling_off_assessment.status == CoolingOffStatus.NOT_APPLICABLE
    assert output.cooling_off_assessment.is_prohibited is False
    assert output.cooling_off_assessment.prohibition_end_date is None


def test_open_negotiation_uses_notice_sent_date(test_org_id, test_claim_id):
    """The 30-business-day negotiation period begins when the notice is first sent."""
    agent = DeadlineIntelligenceAgent()
    engine = StatutoryDeadlineEngine()
    holidays = engine.get_holidays_for_years(2026, 2026)

    # Remittance received June 1, notice sent June 15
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

    # Milestone 1 trigger date must match the notice sent date
    m1 = output.milestones[1]
    assert m1.stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD
    assert m1.trigger_date == notice_date
    expected_period_due, _ = engine.add_business_days(notice_date, 30, holidays, include_start=True)
    assert m1.due_date == expected_period_due
    assert output.current_dispute_stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD


def test_cooling_off_single_dispute_90_calendar_days_prohibition(test_org_id, test_claim_id):
    """Single dispute cooling-off: 90 calendar days prohibition followed by 30 business days subsequent window."""
    agent = DeadlineIntelligenceAgent()
    engine = StatutoryDeadlineEngine()
    holidays = engine.get_holidays_for_years(2026, 2026)

    # Prior determination on April 1, 2026
    det_date = date(2026, 4, 1)
    expected_prohibition_end = det_date + timedelta(days=89)  # June 29, 2026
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
        open_negotiation_end_date=date(2026, 5, 1),
        as_of_date=date(2026, 5, 2),
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output_active = evaluate_with_reviewed_close(agent, req_active)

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
        open_negotiation_end_date=date(2026, 5, 29),
        as_of_date=date(2026, 7, 15),
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output_eligible = evaluate_with_reviewed_close(agent, req_eligible)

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
        open_negotiation_end_date=date(2026, 5, 29),
        as_of_date=date(2026, 12, 1),
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output_expired = evaluate_with_reviewed_close(agent, req_expired)

    assert output_expired.cooling_off_assessment.status == CoolingOffStatus.SUBSEQUENT_WINDOW_EXPIRED
    assert output_expired.cooling_off_assessment.is_prohibited is False


def test_cooling_off_batched_dispute_30_business_days_prohibition(test_org_id, test_claim_id):
    """Batched dispute cooling-off: 30 business days prohibition followed by 4 business days subsequent window."""
    agent = DeadlineIntelligenceAgent()
    # CMS October 29, 2026 guidance, example 7.
    det_date = date(2027, 2, 12)
    expected_prohibition_end = date(2027, 3, 26)
    expected_subsequent_window_end = date(2027, 4, 1)

    prior_ref = PriorDisputeReference(
        prior_dispute_id="DISP-BATCH-999",
        prior_determination_date=det_date,
        prior_open_negotiation_start_date=date(2026, 11, 1),
        prior_dispute_type=DisputeType.BATCHED,
        same_payer_party=True,
        overlapping_service_code=True,
    )

    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2027, 1, 15),
        open_negotiation_end_date=date(2027, 3, 1),
        as_of_date=date(2027, 3, 2),
        dispute_type=DisputeType.BATCHED,
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output = evaluate_with_reviewed_close(agent, req)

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
    assert "certified IDR entity fee" in m4.description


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
    assert eval_data["regulatory_rule_version"] is None
    assert eval_data["cooling_off_assessment"]["status"] == "NOT_APPLICABLE"
    assert len(eval_data["milestones"]) == 5
    assert eval_data["assessment_status"] == "UNRESOLVED"
    assert eval_data["milestones"][0]["is_projected"]

    # 3. GET claim deadlines endpoint
    res_claim = client.get(
        f"/api/v1/provider-preidr/deadline-intelligence/claims/{test_claim_id}"
        f"?organization_id={test_org_id}&remittance_date=2026-06-01&dispute_type=SINGLE"
    )
    assert res_claim.status_code == 200
    claim_data = res_claim.json()
    assert claim_data["claim_id"] == str(test_claim_id)
    assert claim_data["next_deadline_name"] is None
    assert claim_data["cooling_off_assessment"]["status"] == "NOT_APPLICABLE"


@pytest.mark.parametrize(
    ("prior_start", "expected_end"),
    [(date(2026, 10, 31), date(2027, 5, 12)), (date(2026, 11, 1), date(2027, 3, 26))],
)
def test_batched_cooling_off_uses_prior_negotiation_start(prior_start, expected_end):
    engine = StatutoryDeadlineEngine()
    result = engine.evaluate_cooling_off_period(
        PriorDisputeReference(
            prior_determination_date=date(2027, 2, 12),
            prior_dispute_type=DisputeType.BATCHED,
            prior_open_negotiation_start_date=prior_start,
            same_payer_party=True,
            overlapping_service_code=True,
        ),
        date(2027, 3, 2),
        engine.get_holidays_for_years(2026, 2027),
        open_neg_end=date(2027, 3, 1),
    )
    assert result.prohibition_end_date == expected_end


def test_expired_open_negotiation_does_not_advance_without_notice(test_org_id, test_claim_id):
    output = DeadlineIntelligenceAgent().evaluate(A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 7, 18),
        include_llm_narrative=False,
    ), evidence={"remittance_date": reviewed_fact(date(2026, 6, 1))})
    assert output.current_dispute_stage == DeadlineStage.OPEN_NEGOTIATION_INITIATION
    assert output.overall_urgency == DeadlineUrgency.EXPIRED
    assert output.next_deadline_date == date(2026, 7, 14)


def test_claim_deadlines_requires_receipt_date(client, test_org_id, test_claim_id):
    result = client.get(
        f"/api/v1/provider-preidr/deadline-intelligence/claims/{test_claim_id}"
        f"?organization_id={test_org_id}"
    )
    assert result.status_code == 422


def test_cms_single_dispute_cooling_off_example():
    engine = StatutoryDeadlineEngine()
    result = engine.evaluate_cooling_off_period(
        PriorDisputeReference(
            prior_determination_date=date(2027, 2, 4),
            prior_dispute_type=DisputeType.BUNDLED,
            same_payer_party=True,
            overlapping_service_code=True,
        ),
        date(2027, 5, 5),
        engine.get_holidays_for_years(2027, 2027),
        open_neg_end=date(2027, 2, 15),
    )
    assert result.prohibition_end_date == date(2027, 5, 4)
    assert result.subsequent_window_end_date == date(2027, 6, 16)


def test_deadline_api_rejects_another_organization(client, test_claim_id):
    response = client.post("/api/v1/provider-preidr/deadline-intelligence/evaluate", json={
        "claim_id": str(test_claim_id),
        "organization_id": str(uuid4()),
        "remittance_date": "2026-06-01",
    })
    assert response.status_code == 403


def test_graph_does_not_treat_remittance_date_as_verified_receipt(test_org_id, test_claim_id):
    from backend.app.modules.provider_preidr.graph.nodes import node_a06_deadline_intelligence

    state = {
        "claim_id": test_claim_id,
        "organization_id": test_org_id,
        "idr_statutory_regime": "FEDERAL_NSA",
        "remittance_date": "2026-06-01",
    }
    assert node_a06_deadline_intelligence(state)["deadline_analysis"]["execution_status"] == "BLOCKED"
    state.update(
        verified_payment_receipt_date="2026-06-01",
        payment_receipt_evidence_ref="receipt-1",
        deadline_reviewed_facts={"remittance_date": reviewed_fact(date(2026, 6, 1)).model_dump(mode="json")},
    )
    result = node_a06_deadline_intelligence(state)
    assert result["next_deadline_date"] == "2026-07-14"
    assert result["deadline_analysis"]["receipt_evidence_ref"] == "receipt-1"


def test_cms_batched_cooling_off_lookback():
    engine = StatutoryDeadlineEngine()
    result = engine.evaluate_cooling_off_period(
        PriorDisputeReference(
            prior_determination_date=date(2027, 2, 12),
            prior_dispute_type=DisputeType.BATCHED,
            prior_open_negotiation_start_date=date(2026, 11, 2),
            same_payer_party=True,
            overlapping_service_code=True,
        ),
        date(2027, 3, 29),
        engine.get_holidays_for_years(2026, 2027),
        open_neg_end=date(2027, 2, 5),
    )
    assert result.status == CoolingOffStatus.ELIGIBLE_FOR_SUBSEQUENT_IDR
    assert result.subsequent_window_end_date == date(2027, 4, 1)


def test_approved_override_updates_actionable_deadline(test_org_id, test_claim_id):
    output = DeadlineIntelligenceAgent().evaluate(A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 7, 15),
        approved_deadline_override={
            "stage": "OPEN_NEGOTIATION_INITIATION",
            "due_date": "2026-07-20",
            "evidence_ref": "approved-extension",
        },
    ), evidence={"remittance_date": reviewed_fact(date(2026, 6, 1))})
    assert output.next_deadline_date == date(2026, 7, 20)
    assert output.milestones[0].override_evidence_ref == "approved-extension"
    assert not output.is_expired


def test_overlapping_cooling_off_uses_final_end(test_org_id, test_claim_id):
    engine = DeadlineIntelligenceAgent()
    prior_disputes = [
        PriorDisputeReference(
            prior_determination_date=determination,
            prior_dispute_type=DisputeType.SINGLE,
            same_payer_party=True,
            overlapping_service_code=True,
        )
        for determination in (date(2027, 3, 4), date(2027, 3, 5))
    ]
    result = evaluate_with_reviewed_close(engine, A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2027, 2, 1),
        open_negotiation_end_date=date(2027, 3, 12),
        as_of_date=date(2027, 6, 3),
        additional_prior_disputes=prior_disputes,
    ))
    assert result.cooling_off_assessment.prohibition_end_date == date(2027, 6, 2)
    assert result.next_deadline_date == date(2027, 7, 16)


def test_post_determination_payment_uses_calendar_days(test_org_id, test_claim_id):
    result = DeadlineIntelligenceAgent().evaluate(A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        payment_determination_date=date(2026, 11, 2),
        as_of_date=date(2026, 11, 19),
    ), evidence={"payment_determination_date": reviewed_fact(date(2026, 11, 2))})
    assert result.current_dispute_stage == DeadlineStage.PAYMENT_DUE
    assert result.next_deadline_date == date(2026, 12, 2)


def test_post_initiation_agreement_uses_business_days(test_org_id, test_claim_id):
    result = DeadlineIntelligenceAgent().evaluate(A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 8, 3),
        idr_initiation_date=date(2026, 10, 15),
        agreement_reached_date=date(2026, 11, 2),
        as_of_date=date(2026, 11, 3),
    ), evidence={"agreement_reached_date": reviewed_fact(date(2026, 11, 2))})
    assert result.next_deadline_date == date(2026, 11, 5)
    payment = next(m for m in result.milestones if m.stage == DeadlineStage.AGREEMENT_PAYMENT)
    assert payment.calculation_basis == CalculationBasis.BUSINESS_DAYS
    assert payment.due_date == date(2026, 12, 16)


def test_missing_prior_type_blocks_filing_deadline(test_org_id, test_claim_id):
    result = DeadlineIntelligenceAgent().evaluate(A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 9, 1),
        open_negotiation_end_date=date(2026, 11, 16),
        as_of_date=date(2026, 11, 17),
        prior_dispute=PriorDisputeReference(
            prior_determination_date=date(2026, 11, 10),
            same_payer_party=True,
            overlapping_service_code=True,
        ),
    ))
    assert result.assessment_status == "UNRESOLVED"
    assert result.next_deadline_date is None


def test_save_assessment_reuses_persisted_snapshot(test_org_id, test_claim_id):
    from contextlib import nullcontext
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.assessment_repository import save_assessment

    request = A06DeadlineRequest(
        claim_id=test_claim_id, organization_id=test_org_id,
        remittance_date=date(2026, 6, 1), receipt_evidence_ref="receipt-1",
    )
    fact = reviewed_fact(request.remittance_date)
    result = DeadlineIntelligenceAgent().evaluate(request, evidence={"remittance_date": fact})
    assessment_id = uuid4()
    created_at = datetime.now(timezone.utc)
    statements = []

    class Database:
        def begin_nested(self):
            return nullcontext()

        def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(one=lambda: SimpleNamespace(
                assessment_id=assessment_id, created_at=created_at, result=result.model_dump(mode="json"),
            ))

        def commit(self):
            pass

    saved = save_assessment(Database(), request, result, uuid4())
    assert saved.assessment_id == assessment_id
    assert saved.result.receipt_evidence_ref == "receipt-1"
    assert "ON CONFLICT ON CONSTRAINT uq_a06_assessment_input DO NOTHING" in str(statements[0])
    inputs = statements[0].compile().params["inputs"]
    assert inputs["as_of_date"] == result.as_of_date.isoformat()
    assert inputs["applied_milestones"][0]["trigger_evidence"]["event_id"] == str(fact.event_id)
    assert inputs["applied_milestones"][0]["applied_rule"]["version"] == result.milestones[0].applied_rule.version
    assert inputs["applied_milestones"][0]["applied_rule"]["source_url"]


def test_reviewed_events_supply_graph_inputs_and_reject_ambiguous_receipts(test_claim_id):
    from types import SimpleNamespace
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.assessment_repository import resolve_workflow_events

    def row(kind, event_date):
        fact = reviewed_fact(event_date)
        return SimpleNamespace(
            **fact.model_dump(exclude={"reviewer_id"}),
            recorded_by=fact.reviewer_id, event_type=kind, prior_dispute_facts=None,
        )

    receipt = row("INITIAL_PAYMENT_RECEIVED", date(2026, 6, 1))
    notice = row("OPEN_NEGOTIATION_NOTICE_SENT", date(2026, 6, 15))
    rows = [receipt, notice]
    db = SimpleNamespace(scalars=lambda statement: rows)
    resolved = resolve_workflow_events(db, test_claim_id, uuid4())
    assert resolved["verified_payment_receipt_date"] == "2026-06-01"
    assert resolved["payment_receipt_evidence_ref"] == str(receipt.event_id)
    assert resolved["verified_deadline_events"] == {"open_negotiation_notice_date": "2026-06-15"}
    rows.append(SimpleNamespace(event_type="DENIAL_NOTICE_RECEIVED"))
    assert resolve_workflow_events(db, test_claim_id, uuid4()) == {}


@pytest.mark.parametrize("mismatch", ["claim", "dispute", "hash", "tenant"])
def test_event_registration_rejects_mismatched_evidence(monkeypatch, test_org_id, test_claim_id, mismatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.router import record_evidence_event, DocumentRepository
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import DeadlineEvidenceEvent
    from backend.app.modules.provider_preidr.services.provider_context import ProviderContext

    source_hash = "a" * 64
    monkeypatch.setattr(DocumentRepository, "find_evidence_version", lambda *args: {
        "metadata": {"claim_id": str(uuid4() if mismatch == "claim" else test_claim_id)},
        "dispute_id": uuid4() if mismatch == "dispute" else None,
        "content_sha256": "b" * 64 if mismatch == "hash" else source_hash,
    } if mismatch != "tenant" else None)
    actor = uuid4()
    event = DeadlineEvidenceEvent(
        event_type="INITIAL_PAYMENT_RECEIVED", event_date=date(2026, 6, 1),
        document_id=uuid4(), document_version=1, document_sha256=source_hash,
        source_reference="reviewed payer receipt",
    )
    with pytest.raises(HTTPException) as failure:
        record_evidence_event(
            test_claim_id, event, ProviderContext(test_org_id, actor), SimpleNamespace(user_id=actor),
            SimpleNamespace(scalar=lambda statement: test_claim_id),
        )
    assert failure.value.status_code == 422


def test_versioned_regulatory_rule_registry():
    """Verify statutory rule registry metadata, applicability gating, and dynamic 90-day derivation."""
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.calendar_rules import (
        REGULATORY_RULE_REGISTRY,
        resolve_statutory_rule,
    )
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
        GatewayRegulatoryContext,
    )

    # 1. Baseline Open Negotiation Initiation Rule
    on_init_rule = REGULATORY_RULE_REGISTRY["RULE-ON-INIT-45CFR149.510(b)(1)"]
    assert on_init_rule.duration == 30
    assert on_init_rule.basis == CalculationBasis.BUSINESS_DAYS
    assert on_init_rule.include_start_date is True
    assert on_init_rule.statutory_citation == "45 CFR § 149.510(b)(1)"

    # 2. Strict event_date requirement (no silent defaulting to date.today())
    with pytest.raises(ValueError, match="event_date is required"):
        resolve_statutory_rule(DeadlineStage.OPEN_NEGOTIATION_PERIOD, event_date=None)

    # 3. November 13, 2026 Release (dispute forms operational, but NOT open negotiation)
    nov_13_context = GatewayRegulatoryContext(
        dispute_forms_operational=True,
        dispute_forms_operational_date=date(2026, 11, 13),
        open_negotiation_portal_announced=False,
    )
    # Open negotiation in 2026 remains strictly under legacy rules
    legacy_on_2026 = resolve_statutory_rule(
        DeadlineStage.OPEN_NEGOTIATION_PERIOD,
        event_date=date(2026, 11, 20),
        gateway_context=nov_13_context,
    )
    assert legacy_on_2026.rule_id == "RULE-ON-PERIOD-LEGACY"

    # 4. Dynamic derivation of Gateway Open Negotiation Applicability Date (Notice + 90 days)
    # Suppose CMS publishes notice on January 15, 2027
    announcement_date = date(2027, 1, 15)
    spring_context = GatewayRegulatoryContext(
        dispute_forms_operational=True,
        open_negotiation_portal_announced=True,
        open_negotiation_announcement_date=announcement_date,
        open_negotiation_transition_days=90,
    )
    # Applicability date is dynamically calculated as Jan 15, 2027 + 90 calendar days = April 15, 2027
    expected_app_date = date(2027, 4, 15)
    assert reviewed_announcement().applicability_date == expected_app_date

    # On day 89 (April 14, 2027): Transition is NOT complete -> Still legacy rule
    pre_transition_rule = resolve_statutory_rule(
        DeadlineStage.OPEN_NEGOTIATION_PERIOD,
        event_date=date(2027, 4, 14),
        gateway_context=spring_context,
        announcement=reviewed_announcement(),
    )
    assert pre_transition_rule.rule_id == "RULE-ON-PERIOD-LEGACY"

    # On day 90 (April 15, 2027): Transition completes -> RULE-ON-PERIOD-GATEWAY-2026 activates
    active_gateway_rule = resolve_statutory_rule(
        DeadlineStage.OPEN_NEGOTIATION_PERIOD,
        event_date=date(2027, 4, 15),
        gateway_context=spring_context,
        announcement=reviewed_announcement(),
    )
    assert active_gateway_rule.rule_id == "RULE-ON-PERIOD-GATEWAY-2026"
    assert active_gateway_rule.applicability_date == expected_app_date
    assert active_gateway_rule.is_gateway_dependent is True

    # 5. Cooling-off rule applicability gating for batched disputes
    pre_cutoff_batch = resolve_statutory_rule(
        DeadlineStage.COOLING_OFF_PROHIBITION,
        event_date=date(2026, 10, 15),
        dispute_type=DisputeType.BATCHED,
    )
    assert pre_cutoff_batch.rule_id == "RULE-COOLING-OFF-BATCHED-LEGACY"
    assert pre_cutoff_batch.basis == CalculationBasis.CALENDAR_DAYS
    assert pre_cutoff_batch.duration == 90

    post_cutoff_batch = resolve_statutory_rule(
        DeadlineStage.COOLING_OFF_PROHIBITION,
        event_date=date(2026, 11, 15),
        dispute_type=DisputeType.BATCHED,
    )
    assert post_cutoff_batch.rule_id == "RULE-COOLING-OFF-BATCHED-2026"
    assert post_cutoff_batch.basis == CalculationBasis.BUSINESS_DAYS
    assert post_cutoff_batch.duration == 30


def test_cooling_off_bundled_dispute_90_calendar_days(test_org_id, test_claim_id):
    """Bundled disputes use 90 calendar days prohibition and 30 business days subsequent window."""
    agent = DeadlineIntelligenceAgent()
    det_date = date(2026, 5, 1)
    prior_ref = PriorDisputeReference(
        prior_dispute_id="DISP-BUNDLED-001",
        prior_determination_date=det_date,
        prior_dispute_type=DisputeType.BUNDLED,
        same_payer_party=True,
        overlapping_service_code=True,
    )

    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 1),
        open_negotiation_end_date=date(2026, 5, 15),
        as_of_date=date(2026, 5, 20),
        dispute_type=DisputeType.BUNDLED,
        prior_dispute=prior_ref,
        include_llm_narrative=False,
    )
    output = evaluate_with_reviewed_close(agent, req)

    assert output.cooling_off_assessment.status == CoolingOffStatus.ACTIVE_PROHIBITION
    assert output.cooling_off_assessment.is_prohibited is True
    assert output.cooling_off_assessment.prohibition_duration == 90
    assert output.cooling_off_assessment.prohibition_basis == CalculationBasis.CALENDAR_DAYS
    assert output.cooling_off_assessment.subsequent_window_duration == 30
    assert output.cooling_off_assessment.evaluated_prior_dispute_count == 1
    assert output.current_dispute_stage == DeadlineStage.COOLING_OFF_PROHIBITION


def test_batching_service_window_metadata_exposed(test_org_id, test_claim_id):
    """Agent A06 exposes 30-business-day batching service window metadata for batched disputes."""
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.calendar_rules import get_batching_timing_window

    historical = get_batching_timing_window(
        dispute_type=DisputeType.BATCHED, as_of_date=date(2026, 10, 31),
        service_start_date=date(2026, 10, 1), negotiation_start_date=date(2026, 10, 31),
    )
    assert historical.status == "HISTORICAL"
    assert historical.max_line_items is None

    request = A06DeadlineRequest(
        claim_id=test_claim_id, organization_id=test_org_id, remittance_date=date(2026, 10, 20),
        open_negotiation_notice_date=date(2026, 11, 1), first_service_date=date(2026, 10, 1),
        dispute_type=DisputeType.BATCHED, as_of_date=date(2026, 11, 2),
    )
    agent = DeadlineIntelligenceAgent()
    assert agent.evaluate(request).batching_timing_window.status == "UNRESOLVED"
    window = agent.evaluate(request, evidence={
        "first_service_date": reviewed_fact(request.first_service_date),
        "open_negotiation_notice_date": reviewed_fact(request.open_negotiation_notice_date),
    }).batching_timing_window
    assert window.service_window_start == date(2026, 10, 1)
    assert window.service_window_end == date(2026, 11, 16)
    assert window.max_line_items == 50


def test_approved_deadline_override_with_relief_type(test_org_id, test_claim_id):
    """Approved deadline override handles relief types (e.g. CMS_GATEWAY_OUTAGE)."""
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import ApprovedDeadlineOverride

    agent = DeadlineIntelligenceAgent()
    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 6, 1),
        as_of_date=date(2026, 6, 1),
        approved_deadline_override=ApprovedDeadlineOverride(
            stage=DeadlineStage.OPEN_NEGOTIATION_INITIATION,
            due_date=date(2026, 8, 1),
            evidence_ref="cms-gateway-outage-order-2026-06",
            relief_type="CMS_GATEWAY_OUTAGE",
            approval_authority="CMS Federal IDR Operations",
            rationale="Systemwide maintenance and filing pause announced by CMS.",
        ),
    )
    output = agent.evaluate(req, evidence={"remittance_date": reviewed_fact(req.remittance_date)})
    m0 = output.milestones[0]
    assert m0.due_date == date(2026, 8, 1)
    assert m0.override_evidence_ref == "cms-gateway-outage-order-2026-06"


def test_multiple_prior_determinations_aggregation(test_org_id, test_claim_id):
    """Multiple overlapping prior determinations are aggregated and track prior dispute count."""
    agent = DeadlineIntelligenceAgent()
    prior1 = PriorDisputeReference(
        prior_dispute_id="PRIOR-1",
        prior_determination_date=date(2026, 4, 1),
        prior_dispute_type=DisputeType.SINGLE,
        same_payer_party=True,
        overlapping_service_code=True,
    )
    prior2 = PriorDisputeReference(
        prior_dispute_id="PRIOR-2",
        prior_determination_date=date(2026, 5, 1),
        prior_dispute_type=DisputeType.SINGLE,
        same_payer_party=True,
        overlapping_service_code=True,
    )

    req = A06DeadlineRequest(
        claim_id=test_claim_id,
        organization_id=test_org_id,
        remittance_date=date(2026, 4, 15),
        open_negotiation_end_date=date(2026, 5, 15),
        as_of_date=date(2026, 5, 20),
        prior_dispute=prior1,
        additional_prior_disputes=[prior2],
        include_llm_narrative=False,
    )
    output = evaluate_with_reviewed_close(agent, req)
    assert output.cooling_off_assessment.status == CoolingOffStatus.ACTIVE_PROHIBITION
    assert output.cooling_off_assessment.evaluated_prior_dispute_count == 2
    # Prohibition must extend to the later of the two (from May 1 + 89 days = July 29)
    assert output.cooling_off_assessment.prohibition_end_date == date(2026, 5, 1) + timedelta(days=89)


@pytest.mark.parametrize("flag_date", ["2026-08-03", "9999-12-31"])
def test_provider_gateway_context_cannot_activate_rule(client, test_org_id, test_claim_id, flag_date):
    response = client.post("/api/v1/provider-preidr/deadline-intelligence/evaluate", json={
        "claim_id": str(test_claim_id), "organization_id": str(test_org_id),
        "remittance_date": "2026-10-01", "open_negotiation_notice_date": "2026-10-26",
        "as_of_date": "2026-11-20",
        "gateway_regulatory_context": {
            "open_negotiation_portal_announced": True, "open_negotiation_announcement_date": flag_date,
        },
    })
    assert response.status_code == 200
    assert "RULE-ON-PERIOD-GATEWAY-2026" not in response.json()["applicable_rule_ids"]


def test_negative_gateway_transition_rejected(client, test_org_id, test_claim_id):
    response = client.post("/api/v1/provider-preidr/deadline-intelligence/evaluate", json={
        "claim_id": str(test_claim_id), "organization_id": str(test_org_id), "remittance_date": "2026-10-01",
        "gateway_regulatory_context": {"open_negotiation_transition_days": -1},
    })
    assert response.status_code == 422


def test_verified_gateway_calculation_and_trigger_trace(monkeypatch, test_org_id, test_claim_id):
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence import regulatory_sources
    announcement = reviewed_announcement()
    monkeypatch.setattr(regulatory_sources, "OPEN_NEGOTIATION_ANNOUNCEMENT", announcement)
    agent = DeadlineIntelligenceAgent()
    base = dict(claim_id=test_claim_id, organization_id=test_org_id,
                remittance_date=date(2027, 4, 1), as_of_date=date(2027, 4, 16))
    before = date(2027, 4, 14)
    output = agent.evaluate(A06DeadlineRequest(**base, open_negotiation_notice_date=before),
                            evidence={"open_negotiation_notice_date": reviewed_fact(before)})
    assert "RULE-ON-PERIOD-LEGACY" in output.applicable_rule_ids
    assert "RULE-ON-PERIOD-GATEWAY-2026" not in output.applicable_rule_ids
    boundary = date(2027, 4, 15)
    request = A06DeadlineRequest(**base, open_negotiation_gateway_submission_date=boundary)
    assert agent.evaluate(request).assessment_status == "UNRESOLVED"
    fact = reviewed_fact(boundary)
    output = agent.evaluate(request, evidence={"open_negotiation_gateway_submission_date": fact})
    period = next(m for m in output.milestones if m.stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD)
    response = next(m for m in output.milestones if m.stage == DeadlineStage.OPEN_NEGOTIATION_RESPONSE)
    assert period.applied_rule.rule_id == "RULE-ON-PERIOD-GATEWAY-2026"
    assert period.trigger_evidence.event_id == fact.event_id
    assert period.regulatory_announcement.sha256 == announcement.sha256
    assert period.due_date == date(2027, 5, 26)
    assert response.due_date == date(2027, 5, 5)
    monkeypatch.setattr(regulatory_sources, "OPEN_NEGOTIATION_ANNOUNCEMENT",
                        announcement.model_copy(update={"verification_status": "PENDING_VERIFICATION"}))
    assert agent.evaluate(request, evidence={"open_negotiation_gateway_submission_date": fact}).assessment_status == "UNRESOLVED"


def test_bare_close_and_projected_rules_do_not_create_filing_authority(test_org_id, test_claim_id):
    agent = DeadlineIntelligenceAgent()
    request = A06DeadlineRequest(
        claim_id=test_claim_id, organization_id=test_org_id, remittance_date=date(2026, 10, 1),
        as_of_date=date(2026, 11, 20), open_negotiation_end_date=date(2026, 11, 19),
    )
    result = agent.evaluate(request)
    assert result.assessment_status == "UNRESOLVED" and result.next_deadline_date is None
    assert not result.applicable_rule_ids
    reviewed = evaluate_with_reviewed_close(agent, request)
    assert reviewed.next_deadline_date == date(2026, 11, 25)
    assert "RULE-IDR-INIT-45CFR149.510(b)(2)" in reviewed.applicable_rule_ids
    preview = agent.evaluate(request.model_copy(update={"open_negotiation_end_date": None}))
    assert not preview.applicable_rule_ids
    assert all(m.applied_rule is None for m in preview.milestones if m.is_projected)


def test_out_of_range_historical_claim_is_unresolved(test_org_id, test_claim_id):
    result = DeadlineIntelligenceAgent().evaluate(A06DeadlineRequest(
        claim_id=test_claim_id, organization_id=test_org_id, remittance_date=date(2021, 12, 1),
        as_of_date=date(2022, 1, 2),
    ))
    assert result.assessment_status == "UNRESOLVED"
    assert result.next_deadline_date is None


def test_event_resolver_groups_prior_determinations_by_reviewed_identity(test_claim_id):
    from types import SimpleNamespace
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.assessment_repository import resolve_workflow_events

    def row(kind, day, key="", metadata=None):
        fact = reviewed_fact(day)
        return SimpleNamespace(
            **fact.model_dump(exclude={"reviewer_id"}), recorded_by=fact.reviewer_id,
            event_type=kind, prior_dispute_key=key, prior_dispute_facts=metadata,
        )

    receipt = row("INITIAL_PAYMENT_RECEIVED", date(2026, 11, 10))
    rows = [receipt]
    for key in ("old-a", "old-b"):
        facts = dict(prior_dispute_id=key, prior_dispute_type="BATCHED", same_payer_party=True,
                     overlapping_service_code=True)
        rows.append(row("PRIOR_OPEN_NEGOTIATION_STARTED", date(2026, 11, 1), key, facts))
        rows.append(row("PRIOR_PAYMENT_DETERMINATION_ISSUED", date(2027, 2, 1), key, facts))
    db = SimpleNamespace(scalars=lambda statement: rows)
    result = resolve_workflow_events(db, test_claim_id, uuid4())
    assert [prior["prior_dispute_id"] for prior in result["deadline_prior_disputes"]] == ["old-a", "old-b"]
    assert not result["deadline_prior_dispute_incomplete"]
    assert "prior_determination_date:old-b" in result["deadline_reviewed_facts"]
    rows.pop()
    assert resolve_workflow_events(db, test_claim_id, uuid4())["deadline_prior_dispute_incomplete"]


def test_http_rejects_unreviewed_deadline_override(client, test_claim_id, test_org_id):
    response = client.post("/api/v1/provider-preidr/deadline-intelligence/evaluate", json={
        "claim_id": str(test_claim_id), "organization_id": str(test_org_id),
        "remittance_date": "2026-06-01",
        "approved_deadline_override": {"stage": "OPEN_NEGOTIATION_INITIATION",
                                       "due_date": "2026-12-31", "evidence_ref": "unreviewed"},
    })
    assert response.status_code == 422


def test_reviewed_receipt_endpoint_and_required_receipt_preview(client, test_claim_id, test_org_id, monkeypatch):
    from importlib import import_module

    router_module = import_module("backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.router")
    base = "/api/v1/provider-preidr/deadline-intelligence"
    evidence_path = f"{base}/claims/{test_claim_id}/evidence"
    assert client.get(evidence_path).json() == {"facts": {}, "prior_dispute_incomplete": False}
    event_id = str(uuid4())
    fact = {
        "event_id": event_id, "event_date": "2026-11-02", "document_id": str(uuid4()),
        "document_version": 1, "document_sha256": "a" * 64, "reviewer_id": str(uuid4()),
        "source_reference": "Reviewed receipt", "scope_key": "claim",
    }
    monkeypatch.setattr(router_module, "resolve_workflow_events", lambda *args: {
        "payment_receipt_evidence_ref": event_id, "deadline_reviewed_facts": {"remittance_date": fact},
    })
    evidence = client.get(evidence_path)
    assert evidence.status_code == 200
    assert evidence.json()["facts"]["remittance_date"] == fact
    request = {
        "organization_id": str(test_org_id), "claim_id": str(test_claim_id),
        "remittance_date": "2026-11-02", "as_of_date": "2026-11-20",
        "receipt_evidence_ref": "stale-ref",
    }
    preview = f"{base}/evaluate?require_reviewed_receipt=true"
    assert client.post(preview, json=request).status_code == 422
    request["receipt_evidence_ref"] = event_id
    response = client.post(preview, json=request)
    assert response.status_code == 200, response.text
    assert response.json()["milestones"][0]["trigger_evidence"]["event_id"] == event_id
