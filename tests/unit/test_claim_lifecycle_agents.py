from decimal import Decimal

from backend.app.modules.claim_lifecycle.agents.cl01_claim_intake import ClaimIntakeAgent
from backend.app.modules.claim_lifecycle.agents.cl02_adjudication import ClaimAdjudicationAgent
from backend.app.modules.claim_lifecycle.agents.cl03_payment_remittance import PaymentRemittanceAgent


def test_cl01_validates_claim_and_totals_billed_lines():
    result = ClaimIntakeAgent().run({"lines": [
        {"line_id": "1", "procedure_code": "99213", "billed_amount": "100.25"},
        {"line_id": "2", "procedure_code": "99214", "billed_amount": "50.00"},
    ]})
    assert result["agent_id"] == "CL-01"
    assert result["status"] == "VALIDATED"
    assert result["total_billed"] == Decimal("150.25")


def test_cl01_rejects_duplicate_line_ids():
    line = {"line_id": "1", "procedure_code": "99213", "billed_amount": "100.00"}
    result = ClaimIntakeAgent().run({"lines": [line, line]})
    assert result["status"] == "FAILED"
    assert result["validation_errors"]


def test_cl02_calculates_explicit_allowed_member_and_payer_amounts():
    result = ClaimAdjudicationAgent().run(
        {"lines": [{"line_id": "1", "billed_amount": "100.00"}]},
        {"decisions": [{"line_id": "1", "covered": True, "allowed_amount": "80.00", "member_responsibility": "10.00"}]},
    )
    assert result["status"] == "ADJUDICATED"
    assert result["total_allowed"] == Decimal("80.00")
    assert result["member_responsibility"] == Decimal("10.00")
    assert result["payer_amount"] == Decimal("70.00")


def test_cl02_requires_denial_reason_for_noncovered_line():
    result = ClaimAdjudicationAgent().run(
        {"lines": [{"line_id": "1", "billed_amount": "100.00"}]},
        {"decisions": [{"line_id": "1", "covered": False, "allowed_amount": "0", "member_responsibility": "0"}]},
    )
    assert result["status"] == "FAILED"
    assert any("denial code" in error for error in result["validation_errors"])


def test_cl03_generates_simulation_only_payment_and_remittance():
    result = PaymentRemittanceAgent().run(
        {"claim_number": "CLM-100"},
        {"payer_amount": "70.00", "line_decisions": [{"line_id": "1", "allowed_amount": "80.00", "member_responsibility": "10.00", "payer_amount": "70.00"}]},
    )
    assert result["agent_id"] == "CL-03"
    assert result["payment_status"] == "SIMULATED"
    assert result["payment_amount"] == Decimal("70.00")
    assert result["remittance"]["simulation_only"] is True
    assert result["remittance"]["format"] == "SIMULATED_835_SUMMARY"
