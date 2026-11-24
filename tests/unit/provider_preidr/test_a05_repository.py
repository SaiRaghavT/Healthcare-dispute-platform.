"""Unit tests for Agent A05 (Federal IDR Eligibility Engine) persistence and repository layer."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility import (
    A05EligibilityRequest,
    A05Output,
    CoverageType,
    FederalIdrEligibilityAgent,
    IdrEligibilityRepository,
    NetworkStatus,
    SavedIdrEligibilityDetermination,
    ServiceType,
    StatutoryRegime,
    compute_eligibility_input_hash,
)


@pytest.fixture
def repo():
    return IdrEligibilityRepository()


@pytest.fixture
def org_a():
    return uuid4()


@pytest.fixture
def org_b():
    return uuid4()


@pytest.fixture
def claim_id():
    return uuid4()


def test_eligibility_hash_determinism_and_sensitivity(org_a, claim_id):
    """Input hash must be strictly deterministic across fact ordering and sensitive to fact changes."""
    req1 = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        state_of_service="TX",
        procedure_codes=["99285", "71045"],
    )

    # Identical facts with inverted procedure codes produce identical hash
    req2 = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        state_of_service="TX",
        procedure_codes=["71045", "99285"],
    )
    assert compute_eligibility_input_hash(req1) == compute_eligibility_input_hash(req2)

    # Changed waiver status produces distinct hash
    req3 = req1.model_copy(update={"notice_and_consent_given": True})
    assert compute_eligibility_input_hash(req1) != compute_eligibility_input_hash(req3)

    # Changed coverage type produces distinct hash
    req4 = req1.model_copy(update={"coverage_type": CoverageType.MEDICARE})
    assert compute_eligibility_input_hash(req1) != compute_eligibility_input_hash(req4)


def test_save_and_retrieve_determination(repo, org_a, claim_id):
    """Save determination in repository and verify full retrieval with statutory facts."""
    agent = FederalIdrEligibilityAgent(repository=repo)
    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )

    output = agent.evaluate(req, persist=True)
    assert output.determination_id is not None
    assert output.is_eligible is True
    assert output.status == "ELIGIBLE"

    # Retrieve by determination ID
    saved = repo.get_by_id(org_a, output.determination_id)
    assert saved is not None
    assert saved.determination_id == output.determination_id
    assert saved.claim_id == claim_id
    assert saved.provider_organization_id == org_a
    assert saved.result.statutory_regime == StatutoryRegime.FEDERAL_NSA
    assert saved.result.service_type == ServiceType.EMERGENCY
    assert saved.result.federal_admin_fee == Decimal("15.00")
    assert saved.result.evaluated_facts["place_of_service"] == "23"
    assert saved.result.rule_version == "45CFR149_2026_V1"


def test_deduplication_on_identical_eligibility_facts(repo, org_a, claim_id):
    """Re-evaluating identical claim facts returns the existing determination without duplicates."""
    agent = FederalIdrEligibilityAgent(repository=repo)
    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )

    out1 = agent.evaluate(req, persist=True)
    out2 = agent.evaluate(req, persist=True)

    saved1 = repo.get_by_id(org_a, out1.determination_id)
    assert saved1 is not None

    hist = repo.list_for_claim(org_a, claim_id)
    assert len(hist) == 1
    assert hist[0].input_hash == compute_eligibility_input_hash(req)


def test_historical_preservation_on_updated_facts(repo, org_a, claim_id):
    """When clinical/legal facts evolve (e.g. waiver signed or facility status clarified), all versions persist."""
    agent = FederalIdrEligibilityAgent(repository=repo)

    # Version 1: Emergency surgery (Eligible)
    req_v1 = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )
    agent.evaluate(req_v1, persist=True)

    # Version 2: Post-stabilization waiver signed by patient (Disqualified)
    req_v2 = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="22",  # Hospital outpatient
        facility_network_status="IN_NETWORK",
        provider_specialty="ORTHOPEDIC_SURGERY",
        notice_and_consent_given=True,
    )
    agent.evaluate(req_v2, persist=True)

    hist = repo.list_for_claim(org_a, claim_id)
    assert len(hist) == 2
    hashes = {h.input_hash for h in hist}
    assert compute_eligibility_input_hash(req_v1) in hashes
    assert compute_eligibility_input_hash(req_v2) in hashes

    # Latest determination reflects the waiver disqualification
    latest = repo.get_latest_for_claim(org_a, claim_id)
    assert latest is not None
    assert latest.result.is_eligible is False
    assert any("Notice" in e and "Consent" in e for e in latest.result.exclusion_reasons)


def test_tenant_isolation(repo, org_a, org_b, claim_id):
    """Tenant A cannot retrieve or see determinations belonging to Tenant B."""
    agent = FederalIdrEligibilityAgent(repository=repo)
    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )
    output = agent.evaluate(req, persist=True)

    # Tenant A accesses successfully
    assert repo.get_by_id(org_a, output.determination_id) is not None
    assert len(repo.list_for_claim(org_a, claim_id)) == 1

    # Tenant B is blocked by organization boundary
    assert repo.get_by_id(org_b, output.determination_id) is None
    assert len(repo.list_for_claim(org_b, claim_id)) == 0
    assert repo.get_latest_for_claim(org_b, claim_id) is None
