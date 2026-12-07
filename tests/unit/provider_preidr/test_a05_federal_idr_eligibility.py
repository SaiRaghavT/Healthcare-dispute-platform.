"""Comprehensive unit and statutory test suite for Agent A05: Federal IDR Eligibility Engine (45 CFR § 149)."""

from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility import (
    A05EligibilityRequest,
    CoverageType,
    FederalIdrEligibilityAgent,
    NetworkStatus,
    ServiceType,
    StatutoryRegime,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.statutory_rules import (
    FEDERAL_ADMIN_FEE_AMOUNT,
    STATUTORY_RULE_VERSION,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.eligibility_repository import (
    IdrEligibilityRepository,
    compute_eligibility_input_hash,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.router import get_optional_db
from backend.app.modules.provider_preidr.api.application import app
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext


@pytest.fixture
def api_client(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_optional_db, lambda: None)
    return TestClient(app)


@pytest.fixture
def agent():
    return FederalIdrEligibilityAgent()


@pytest.fixture
def sample_claim_id():
    return uuid4()


@pytest.mark.parametrize("source", ["external", "linked", "unlinked", "changed"])
def test_workspace_assessment_uses_claim_scope_and_preserves_review_source(monkeypatch, sample_claim_id, source):
    eligibility_routes = import_module("backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.router")
    organization_id, user_id = uuid4(), uuid4()
    provider = ProviderContext(organization_id, user_id)
    db = Mock()
    db.scalar.return_value = SimpleNamespace(registration_version=2, normalized_claim={
        "date_of_service": "2026-10-21", "lines": [{"service_code": "99285", "place_of_service": "23"}],
    })
    monkeypatch.setattr(eligibility_routes, "organization_membership_allows_a02", lambda *args, **kwargs: True)
    repository = Mock()
    monkeypatch.setattr(eligibility_routes, "IdrEligibilityRepository", lambda: repository)
    documents = Mock()
    document_id = uuid4()
    checksum = "a" * 64
    source_name = "Synthetic plan and remittance review"
    documents.find_by_claim_id.return_value = [] if source == "unlinked" else [{
        "document_id": document_id,
        "document_name": source_name,
        "content_sha256": "b" * 64 if source == "changed" else checksum,
    }]
    monkeypatch.setattr(eligibility_routes, "DocumentRepository", lambda: documents)
    facts = eligibility_routes.ReviewedClaimFacts(
        coverage_type="COMMERCIAL_SELF_INSURED", network_status="OUT_OF_NETWORK",
        place_of_service="23",
        source_reference=source_name if source == "external" else None,
        source_document_id=document_id if source != "external" else None,
        source_document_sha256=checksum if source != "external" else None,
    )

    if source in {"unlinked", "changed"}:
        with pytest.raises(HTTPException) as error:
            eligibility_routes.assess_workspace_eligibility(sample_claim_id, facts, SimpleNamespace(user_id=user_id), provider, db)
        assert error.value.status_code == 422
        repository.save_determination.assert_not_called()
        return
    eligibility_routes.assess_workspace_eligibility(sample_claim_id, facts, SimpleNamespace(user_id=user_id), provider, db)

    request, result = repository.save_determination.call_args.args
    assert request.claim_id == sample_claim_id and request.organization_id == organization_id
    assert request.procedure_codes == ["99285"]
    assert request.reviewed_source_reference == source_name
    if source == "linked":
        documents.find_by_claim_id.assert_called_once_with(str(sample_claim_id), str(organization_id))
        assert result.evaluated_facts["source_document_id"] == str(document_id)
        assert result.evaluated_facts["source_document_sha256"] == checksum
    else:
        documents.find_by_claim_id.assert_not_called()
    assert request.notice_and_consent_given is None
    assert result.claim_version == 2 and result.evaluated_facts["reviewer_id"] == str(user_id)
    assert repository.save_determination.call_args.kwargs == {"db": db, "require_database": True}


def test_workspace_eligibility_restores_an_earlier_service_scope(agent, sample_claim_id):
    request = A05EligibilityRequest(
        claim_id=sample_claim_id, organization_id=uuid4(), coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK, place_of_service="23",
    )
    result = agent.evaluate(request)
    session = Mock()
    repository = IdrEligibilityRepository()
    repository._record_to_saved = Mock()
    latest = SimpleNamespace(
        raw_input=request.model_copy(update={"place_of_service": "21"}).model_dump(mode="json"),
        rule_version=result.rule_version, claim_version=result.claim_version, determination_id=uuid4(),
    )
    latest_query = Mock()
    latest_query.scalar_one_or_none.return_value = latest
    persisted_query = Mock()
    session.execute.side_effect = [latest_query, None, persisted_query]

    repository.save_determination(request, result, db=session, require_database=True)

    inserted = session.execute.call_args_list[1].args[0].compile().params
    assert inserted["evaluated_facts"]["place_of_service"] == "23"
    assert inserted["input_hash"] != compute_eligibility_input_hash(request)
    session.commit.assert_called_once()

    latest.raw_input = request.model_dump(mode="json")
    session.reset_mock()
    session.execute.side_effect = [latest_query]
    repository.save_determination(request, result, db=session, require_database=True)
    session.execute.assert_called_once()
    session.commit.assert_called_once()


def test_emergency_commercial_claim_is_eligible_under_federal_nsa(agent, sample_claim_id):
    """Scenario 1: Out-of-network emergency room claim with self-insured plan qualifies for Federal IDR."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        service_category=ServiceType.EMERGENCY,
        billed_amount=Decimal("12500.00"),
        allowed_amount=Decimal("1800.00"),
        paid_amount=Decimal("1200.00"),
    )

    output = agent.evaluate(req)

    assert output.is_eligible is True
    assert output.statutory_regime == StatutoryRegime.FEDERAL_NSA
    assert output.service_type == ServiceType.EMERGENCY
    assert output.coverage_type == CoverageType.COMMERCIAL_SELF_INSURED
    assert output.federal_admin_fee == Decimal("15.00")
    assert output.rule_version == STATUTORY_RULE_VERSION
    assert len(output.eligibility_rationale) >= 2
    assert len(output.exclusion_reasons) == 0


def test_emergency_notice_and_consent_waiver_is_legally_ineffective(agent, sample_claim_id):
    """Scenario 2: Emergency care protections cannot be waived via Notice & Consent (45 CFR § 149.410)."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        notice_and_consent_given=True,  # Patient was asked to sign consent
    )

    output = agent.evaluate(req)

    # Must remain eligible despite signed waiver
    assert output.is_eligible is True
    assert any("Notice and Consent is statutorily prohibited" in r for r in output.eligibility_rationale)


def test_medicare_claim_is_statutorily_excluded(agent, sample_claim_id):
    """Scenario 3: Medicare claims are statutory exclusions under Title XVIII fee schedules."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.MEDICARE,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )

    output = agent.evaluate(req)

    assert output.is_eligible is False
    assert output.statutory_regime == StatutoryRegime.INELIGIBLE_EXCLUDED
    assert any("Title XVIII" in e for e in output.exclusion_reasons)


def test_medicaid_claim_is_statutorily_excluded(agent, sample_claim_id):
    """Scenario 4: Medicaid claims are statutory exclusions under Title XIX fee schedules."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.MEDICAID,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )

    output = agent.evaluate(req)

    assert output.is_eligible is False
    assert output.statutory_regime == StatutoryRegime.INELIGIBLE_EXCLUDED
    assert any("Title XIX" in e for e in output.exclusion_reasons)


def test_in_network_provider_is_ineligible_for_idr(agent, sample_claim_id):
    """Scenario 5: In-network contracted claims must follow contract terms, not Federal IDR."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.IN_NETWORK,
        place_of_service="23",
    )

    output = agent.evaluate(req)

    assert output.is_eligible is False
    assert output.statutory_regime == StatutoryRegime.INELIGIBLE_EXCLUDED
    assert any("active participating in-network contract" in e for e in output.exclusion_reasons)


def test_ancillary_specialist_at_in_network_facility_waiver_void(agent, sample_claim_id):
    """Scenario 6: Anesthesiology at in-network hospital cannot be waived (45 CFR § 149.420(b))."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="21",  # Inpatient hospital
        facility_network_status="IN_NETWORK",
        provider_specialty="ANESTHESIOLOGY",
        notice_and_consent_given=True,  # Payer claims patient waived
    )

    output = agent.evaluate(req)

    assert output.is_eligible is True
    assert output.service_type == ServiceType.NON_EMERGENCY_IN_FACILITY
    assert any("statutory ancillary specialty" in r for r in output.eligibility_rationale)


def test_elective_non_emergency_at_out_of_network_facility_excluded(agent, sample_claim_id):
    """Scenario 7: Elective care at an out-of-network facility chosen by patient is not protected."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="24",  # ASC
        facility_network_status="OUT_OF_NETWORK",
    )

    output = agent.evaluate(req)

    assert output.is_eligible is False
    assert any("out-of-network facility" in e for e in output.exclusion_reasons)


def test_ground_ambulance_excluded_vs_air_ambulance_included(agent, sample_claim_id):
    """Scenario 8: Air ambulance (POS 42) qualifies; ground ambulance (POS 41) is excluded."""
    # Ground ambulance
    ground_req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="41",
    )
    ground_out = agent.evaluate(ground_req)
    assert ground_out.is_eligible is False
    assert any("Ground ambulance" in e for e in ground_out.exclusion_reasons)

    # Air ambulance
    air_req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="42",
    )
    air_out = agent.evaluate(air_req)
    assert air_out.is_eligible is True
    assert air_out.service_type == ServiceType.AIR_AMBULANCE


def test_state_specified_process_routing_for_fully_insured(agent, sample_claim_id):
    """Scenario 9: Fully insured commercial in Texas routes to Texas Department of Insurance (TDI)."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_FULLY_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        state_of_service="TX",
    )

    output = agent.evaluate(req)

    assert output.is_eligible is True
    assert output.statutory_regime == StatutoryRegime.STATE_SPECIFIED_PROCESS
    assert "Texas Department of Insurance" in (output.state_specified_process_name or "")


def test_erisa_self_insured_preempts_state_process(agent, sample_claim_id):
    """Scenario 10: Self-insured ERISA claim in Texas is strictly Federal NSA due to ERISA § 514."""
    req = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        state_of_service="TX",
    )

    output = agent.evaluate(req)

    assert output.is_eligible is True
    assert output.statutory_regime == StatutoryRegime.FEDERAL_NSA
    assert any("preempted by ERISA § 514" in r for r in output.eligibility_rationale)


def test_federal_idr_api_endpoints(api_client, sample_claim_id):
    """Scenario 11: Verify FastAPI endpoints for health, evaluate, and claim routing."""
    # 1. Health
    h_res = api_client.get("/api/v1/provider-preidr/federal-idr/health")
    assert h_res.status_code == 200
    assert h_res.json()["agent"] == "A05 Federal IDR Eligibility"
    assert h_res.json()["federal_admin_fee"] == "15.00"

    # 2. Evaluate
    payload = {
        "claim_id": str(sample_claim_id),
        "coverage_type": "COMMERCIAL_SELF_INSURED",
        "network_status": "OUT_OF_NETWORK",
        "place_of_service": "23",
    }
    eval_res = api_client.post("/api/v1/provider-preidr/federal-idr/evaluate", json=payload)
    assert eval_res.status_code == 200
    data = eval_res.json()
    assert data["is_eligible"] is True
    assert data["statutory_regime"] == "FEDERAL_NSA"
    assert data["federal_admin_fee"] == "15.00"

    # 3. Claim endpoint
    claim_res = api_client.post(f"/api/v1/provider-preidr/federal-idr/claims/{sample_claim_id}", json=payload)
    assert claim_res.status_code == 200
    assert claim_res.json()["claim_id"] == str(sample_claim_id)

    # 4. Claim endpoint without payload fails closed (400 Bad Request)
    missing_payload_res = api_client.post(f"/api/v1/provider-preidr/federal-idr/claims/{sample_claim_id}")
    assert missing_payload_res.status_code == 400


def test_federal_admin_fee_effective_date_gating(agent, sample_claim_id):
    """Scenario 12: Administrative fee is $15 on/after June 11, 2026; $115 prior."""
    from datetime import date

    # Case A: Post-June 11, 2026 dispute initiation ($15 fee)
    req_2026 = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        dispute_filing_date=date(2026, 6, 11),
    )
    out_2026 = agent.evaluate(req_2026)
    assert out_2026.is_eligible is True
    assert out_2026.federal_admin_fee == Decimal("15.00")

    # Case B: Pre-June 11, 2026 dispute initiation ($115 fee)
    req_pre = A05EligibilityRequest(
        claim_id=sample_claim_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        dispute_filing_date=date(2026, 3, 1),
    )
    out_pre = agent.evaluate(req_pre)
    assert out_pre.is_eligible is True
    assert out_pre.federal_admin_fee == Decimal("115.00")

    # A service date before the cutover does not establish when IDR was initiated.
    estimate = agent.evaluate(req_pre.model_copy(update={
        "date_of_service": date(2026, 3, 1),
        "dispute_filing_date": None,
    }))
    assert estimate.federal_admin_fee == Decimal("15.00")
    assert any("Estimated administrative fee" in reason for reason in estimate.eligibility_rationale)


def test_a05_node_fails_closed_on_missing_facts(sample_claim_id):
    """Scenario 13: Workflow node fails closed when mandatory eligibility facts are missing."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a05_federal_idr_eligibility

    # Missing coverage_type and place_of_service
    state = {
        "claim_id": sample_claim_id,
        "organization_id": sample_claim_id,
        "network_status": "OUT_OF_NETWORK",
    }
    result = node_a05_federal_idr_eligibility(state)

    assert result["is_idr_eligible"] is False
    assert result["idr_statutory_regime"] == "INELIGIBLE_EXCLUDED"
    assert result["halt_reason"] == "MISSING_MANDATORY_ELIGIBILITY_FACTS"
    assert "coverage_type" in result["missing_evidence_required"]
    assert "place_of_service" in result["missing_evidence_required"]

