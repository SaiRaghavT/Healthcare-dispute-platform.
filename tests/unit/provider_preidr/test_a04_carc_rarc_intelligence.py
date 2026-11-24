"""Unit and integration test suite for Agent A04: CARC/RARC Intelligence."""

import os
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence import (
    CarcRarcIntelligenceAgent,
    CarcRarcInterpretationRequest,
    DenialCategory,
    detect_downcoding,
    lookup_carc,
    lookup_rarc,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.llm_rebuttal import (
    CarcRarcLLMRebuttalService,
)
from backend.app.modules.provider_preidr.api.application import app


@pytest.fixture
def api_client():
    return TestClient(app)


@pytest.fixture
def sample_claim_id():
    return uuid4()


@pytest.fixture
def sample_org_id():
    return uuid4()


def test_code_catalog_carc_lookups():
    """Verify standard ASC X12 / CMS CARC lookups and categorization."""
    # CARC 45 (Contractual disallowance / fee schedule reduction)
    c45 = lookup_carc("CO-45")
    assert c45 is not None
    assert c45.code == "45"
    assert c45.denial_category == DenialCategory.CONTRACTUAL_DISALLOWANCE.value
    assert "fee schedule" in c45.official_description.lower()

    # CARC 50 (Medical necessity)
    c50 = lookup_carc("50")
    assert c50 is not None
    assert c50.denial_category == DenialCategory.MEDICAL_NECESSITY.value

    # CARC 16 (Missing documentation)
    c16 = lookup_carc("16")
    assert c16 is not None
    assert c16.denial_category == DenialCategory.MISSING_DOCUMENTATION.value

    # CARC 197 (Prior auth missing)
    c197 = lookup_carc("197")
    assert c197 is not None
    assert c197.denial_category == DenialCategory.PRIOR_AUTH_MISSING.value

    # Unknown code returns None
    assert lookup_carc("UNKNOWN_999") is None


def test_code_catalog_rarc_lookups():
    """Verify standard ASC X12 / CMS RARC lookups and downcoding flags."""
    # RARC N56 (Invalid/unsupported procedure code or date mismatch)
    n56 = lookup_rarc("N56")
    assert n56 is not None
    assert n56.code == "N56"
    assert n56.is_downcoding is False
    assert n56.denial_category == DenialCategory.BILLING_DISCREPANCY.value

    # CARC 150 (Statutory downcoding trigger: info does not support level of service)
    c150 = lookup_carc("150")
    assert c150 is not None
    assert c150.code == "150"
    assert c150.is_downcoding is True
    assert c150.denial_category == DenialCategory.IMPROPER_DOWNCODING.value

    # RARC MA01 (Appeal rights)
    ma01 = lookup_rarc("MA01")
    assert ma01 is not None
    assert ma01.is_downcoding is False
    assert ma01.denial_category == DenialCategory.ADMINISTRATIVE.value

    # Unknown code returns None
    assert lookup_rarc("ZZ999") is None


def test_downcoding_detection_logic():
    """Verify combination detection for improper downcoding using CARC 150."""
    # CARC 150 with CARC 45
    is_downcoded, reason = detect_downcoding(["CO-150", "CO-45"], [])
    assert is_downcoded is True
    assert "CARC 150 with CARC 45" in reason

    # Direct CARC 150 alone
    is_downcoded, reason = detect_downcoding(["CO-150"], [])
    assert is_downcoded is True
    assert "CARC 150:" in reason

    # N56 alone or with CARC 45 is a billing discrepancy, NOT downcoding
    is_downcoded, _ = detect_downcoding(["CO-45"], ["N56"])
    assert is_downcoded is False

    # Alone without downcoding codes
    is_downcoded, _ = detect_downcoding(["CO-45"], ["MA01"])
    assert is_downcoded is False


def test_deterministic_rebuttal_engine():
    """Verify deterministic statutory rebuttal generation when LLM is unavailable."""
    service = CarcRarcLLMRebuttalService(llm_caller=None)
    # Force is_available to False
    service.is_available = lambda: False

    rebuttal, args, conf, llm_enhanced = service.generate_rebuttal(
        carc_codes=["CO-150", "CO-45"],
        rarc_codes=["MA01"],
        denial_category="IMPROPER_DOWNCODING",
        procedure_code="99285",
        billed_amount=Decimal("12500.00"),
        allowed_amount=Decimal("1800.00"),
        paid_amount=Decimal("1200.00"),
        clinical_summary="Patient presented with acute intracranial hemorrhage requiring emergency stabilization.",
        is_downcoded=True,
    )

    assert not llm_enhanced
    assert conf == Decimal("0.90")
    assert "unilateral downcoding of CPT 99285" in rebuttal
    assert "acute intracranial hemorrhage" in rebuttal
    assert len(args) >= 2


def test_mock_llm_rebuttal_generation():
    """Verify LLM structured output parsing and confidence handling."""
    mock_response = """{
      "rebuttal_text": "Contemporaneous medical records establish that Emergency Severity Index (ESI) Level 2 was met. The payer's unilateral downcoding from 99285 to 99284 violates CMS clinical guidelines.",
      "dispute_arguments": [
        "Patient acuity index verified at Level 2 with active emergency resuscitation.",
        "Downcoding automated edit failed clinical review under AMA CPT guidelines.",
        "No Surprises Act requires statutory benchmark consideration."
      ],
      "confidence": 0.98
    }"""

    service = CarcRarcLLMRebuttalService(llm_caller=lambda prompt: mock_response)
    rebuttal, args, conf, llm_enhanced = service.generate_rebuttal(
        carc_codes=["150", "45"],
        rarc_codes=["MA01"],
        denial_category="IMPROPER_DOWNCODING",
        procedure_code="99285",
        is_downcoded=True,
    )

    assert llm_enhanced is True
    assert conf == Decimal("0.98")
    assert "Emergency Severity Index (ESI) Level 2" in rebuttal
    assert len(args) == 3


def test_carc_rarc_agent_interpret(sample_claim_id, sample_org_id):
    """Test full agent orchestration of codes, category assignment, and output schema."""
    agent = CarcRarcIntelligenceAgent()
    req = CarcRarcInterpretationRequest(
        claim_id=sample_claim_id,
        organization_id=sample_org_id,
        carc_codes=["CO-150", "CO-45", "PR-16"],
        rarc_codes=["N56", "MA01"],
        billed_amount=Decimal("8500.00"),
        allowed_amount=Decimal("1400.00"),
        paid_amount=Decimal("1000.00"),
        procedure_code="99285",
        clinical_summary="High-complexity emergency trauma resuscitation.",
        line_items=[
            {
                "line_number": 1,
                "carc_codes": ["150", "45"],
                "rarc_codes": ["N56"],
            }
        ],
    )

    output = agent.interpret(req)

    assert output.claim_id == sample_claim_id
    assert output.agent_id == "A04_CARC_RARC_INTELLIGENCE"
    assert output.execution_status == "COMPLETED"
    assert output.is_downcoded is True
    assert output.overall_denial_category == DenialCategory.IMPROPER_DOWNCODING.value
    assert len(output.claim_level_codes) == 5
    assert "1" in output.line_level_codes
    assert output.clinical_rebuttal is not None
    assert len(output.recommended_dispute_arguments) >= 2


def test_carc_rarc_api_endpoints(api_client, sample_claim_id):
    """Test FastAPI router endpoints for A04."""
    # 1. Health endpoint
    health_resp = api_client.get("/api/v1/provider-preidr/carc-rarc/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["agent"] == "A04 CARC/RARC Intelligence"
    assert health_resp.json()["status"] == "healthy"

    # 2. Interpret endpoint
    payload = {
        "claim_id": str(sample_claim_id),
        "carc_codes": ["CO-150", "CO-45"],
        "rarc_codes": ["MA01"],
        "procedure_code": "99285",
        "billed_amount": "12500.00",
        "allowed_amount": "1800.00",
        "paid_amount": "1200.00",
    }
    interp_resp = api_client.post("/api/v1/provider-preidr/carc-rarc/interpret", json=payload)
    assert interp_resp.status_code == 200
    data = interp_resp.json()
    assert data["claim_id"] == str(sample_claim_id)
    assert data["is_downcoded"] is True
    assert data["overall_denial_category"] == "IMPROPER_DOWNCODING"
    assert len(data["claim_level_codes"]) == 3

    # 3. Claim endpoint
    claim_resp = api_client.post(f"/api/v1/provider-preidr/carc-rarc/claims/{sample_claim_id}", json=payload)
    assert claim_resp.status_code == 200
    assert claim_resp.json()["claim_id"] == str(sample_claim_id)


def test_live_llm_rebuttal_if_configured():
    """Live LLM test using configured environment API key if available."""
    agent = CarcRarcIntelligenceAgent()
    if not agent.rebuttal_service.is_available():
        pytest.skip("No live LLM key configured in environment.")

    req = CarcRarcInterpretationRequest(
        claim_id=uuid4(),
        carc_codes=["CO-150", "CO-45"],
        rarc_codes=["MA01"],
        procedure_code="99285",
        billed_amount=Decimal("9400.00"),
        allowed_amount=Decimal("1200.00"),
        paid_amount=Decimal("800.00"),
        clinical_summary="Emergency department operative record. Patient presented with unstable acute polytrauma requiring urgent bilateral chest decompression.",
    )

    output = agent.interpret(req)
    assert output.is_downcoded is True
    assert output.clinical_rebuttal is not None
    assert len(output.recommended_dispute_arguments) >= 2
    print(f"\n[LIVE A04 REBUTTAL OUTPUT]:\n{output.clinical_rebuttal}")


def test_n56_classified_as_billing_discrepancy_not_downcoding(sample_claim_id, sample_org_id):
    """Verify RARC N56 is classified as BILLING_DISCREPANCY, not downcoding."""
    agent = CarcRarcIntelligenceAgent()
    req = CarcRarcInterpretationRequest(
        claim_id=sample_claim_id,
        organization_id=sample_org_id,
        carc_codes=["CO-16"],  # Claim lacks information
        rarc_codes=["N56"],    # Procedure code invalid or inconsistent with date of service
        billed_amount=Decimal("3500.00"),
        allowed_amount=Decimal("0.00"),
        paid_amount=Decimal("0.00"),
        procedure_code="99214",
    )

    output = agent.interpret(req)
    assert output.is_downcoded is False
    assert output.overall_denial_category in (
        DenialCategory.BILLING_DISCREPANCY.value,
        DenialCategory.MISSING_DOCUMENTATION.value,
    )
    n56_interp = [c for c in output.claim_level_codes if c.code == "N56"][0]
    assert n56_interp.is_downcoding is False
    assert n56_interp.denial_category == DenialCategory.BILLING_DISCREPANCY.value

