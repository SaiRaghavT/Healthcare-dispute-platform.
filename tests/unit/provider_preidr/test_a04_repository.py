"""Unit tests for Agent A04 (CARC/RARC Intelligence) persistence and repository layer."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence import (
    A04CodeInterpretation,
    A04Output,
    CarcRarcAssessmentRepository,
    CarcRarcIntelligenceAgent,
    CarcRarcInterpretationRequest,
    SavedCarcRarcAssessment,
    compute_carc_rarc_input_hash,
)


@pytest.fixture
def repo():
    return CarcRarcAssessmentRepository()


@pytest.fixture
def org_a():
    return uuid4()


@pytest.fixture
def org_b():
    return uuid4()


@pytest.fixture
def claim_id():
    return uuid4()


def test_input_hash_determinism_and_change_sensitivity(org_a, claim_id):
    """Input hash must be strictly deterministic and sensitive to any modification."""
    req1 = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-150", "CO-45"],
        rarc_codes=["MA01"],
        procedure_code="99285",
        billed_amount=Decimal("12500.00"),
        allowed_amount=Decimal("1800.00"),
        paid_amount=Decimal("1200.00"),
        clinical_summary="Patient presented with severe polytrauma.",
    )

    # Identical request with different code ordering produces identical hash
    req2 = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-45", "CO-150"],
        rarc_codes=["MA01"],
        procedure_code="99285",
        billed_amount=Decimal("12500.00"),
        allowed_amount=Decimal("1800.00"),
        paid_amount=Decimal("1200.00"),
        clinical_summary="Patient presented with severe polytrauma.",
    )
    assert compute_carc_rarc_input_hash(req1) == compute_carc_rarc_input_hash(req2)

    # Different clinical summary produces distinct hash
    req3 = req1.model_copy(update={"clinical_summary": "Routine checkup without complications."})
    assert compute_carc_rarc_input_hash(req1) != compute_carc_rarc_input_hash(req3)

    # Different CARC codes produce distinct hash
    req4 = req1.model_copy(update={"carc_codes": ["CO-16"]})
    assert compute_carc_rarc_input_hash(req1) != compute_carc_rarc_input_hash(req4)


def test_save_and_retrieve_assessment(repo, org_a, claim_id):
    """Save assessment in repository and verify full retrieval with provenance."""
    agent = CarcRarcIntelligenceAgent(repository=repo)
    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-150"],
        rarc_codes=["MA01"],
        procedure_code="99285",
        billed_amount=Decimal("9400.00"),
        allowed_amount=Decimal("1200.00"),
        paid_amount=Decimal("800.00"),
    )

    output = agent.interpret(req, persist=True)
    assert output.assessment_id is not None
    assert output.is_downcoded is True

    # Retrieve by assessment ID
    saved = repo.get_by_id(org_a, output.assessment_id)
    assert saved is not None
    assert saved.assessment_id == output.assessment_id
    assert saved.claim_id == claim_id
    assert saved.provider_organization_id == org_a
    assert saved.result.overall_denial_category == "IMPROPER_DOWNCODING"
    assert saved.result.primary_disallowance_reason is not None
    assert saved.result.clinical_rebuttal is not None
    assert saved.result.rule_or_model_version == "CMS_X12_835_2026_V1"


def test_deduplication_on_identical_inputs(repo, org_a, claim_id):
    """Replaying identical inputs must return existing assessment without duplicates."""
    agent = CarcRarcIntelligenceAgent(repository=repo)
    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-50"],
        procedure_code="99214",
    )

    out1 = agent.interpret(req, persist=True)
    out2 = agent.interpret(req, persist=True)

    # Both runs produce identical hash and point to the initial saved assessment
    saved1 = repo.get_by_id(org_a, out1.assessment_id)
    assert saved1 is not None

    hist = repo.list_for_claim(org_a, claim_id)
    assert len(hist) == 1
    assert hist[0].input_hash == compute_carc_rarc_input_hash(req)


def test_historical_preservation_on_changed_codes(repo, org_a, claim_id):
    """Modifying codes or evidence for a claim preserves all versions in history."""
    agent = CarcRarcIntelligenceAgent(repository=repo)
    
    # Version 1: Missing documentation
    req_v1 = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-16"],
        rarc_codes=["N56"],
    )
    agent.interpret(req_v1, persist=True)

    # Version 2: Payer downcoding added on secondary remittance
    req_v2 = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-16", "CO-150"],
        rarc_codes=["N56", "MA01"],
    )
    agent.interpret(req_v2, persist=True)

    hist = repo.list_for_claim(org_a, claim_id)
    assert len(hist) == 2
    hashes = {h.input_hash for h in hist}
    assert compute_carc_rarc_input_hash(req_v1) in hashes
    assert compute_carc_rarc_input_hash(req_v2) in hashes

    # Latest assessment reflects the newer downcoding evaluation
    latest = repo.get_latest_for_claim(org_a, claim_id)
    assert latest is not None
    assert latest.result.is_downcoded is True


def test_tenant_isolation(repo, org_a, org_b, claim_id):
    """Tenant A cannot retrieve or see assessments belonging to Tenant B."""
    agent = CarcRarcIntelligenceAgent(repository=repo)
    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-45"],
    )
    output = agent.interpret(req, persist=True)

    # Tenant A accesses successfully
    assert repo.get_by_id(org_a, output.assessment_id) is not None
    assert len(repo.list_for_claim(org_a, claim_id)) == 1

    # Tenant B is blocked by organization boundary
    assert repo.get_by_id(org_b, output.assessment_id) is None
    assert len(repo.list_for_claim(org_b, claim_id)) == 0
    assert repo.get_latest_for_claim(org_b, claim_id) is None
