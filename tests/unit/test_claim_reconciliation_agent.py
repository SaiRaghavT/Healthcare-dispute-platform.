import pytest

from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)


def test_agent_runs_reconciliation_workflow():
    dispute = {
        "id": "DIS-1001",
        "claimId": "CLM-3001",
        "serviceDate": "2026-10-15",
        "billedAmount": 1500,
        "allowedAmount": 1200,
        "paidAmount": 900,
        "claim": {
            "diagnosisCodes": ["E11.9", "I10"]
        },
    }

    document_result = {
        "status": "FIELDS_EXTRACTED",
        "review_required": False,
        "extracted_fields": {
            "claim_id": "CLM-3001",
            "service_date": "2026-10-15",
            "billed_amount": "1500",
            "allowed_amount": "1200",
            "paid_amount": "900",
            "diagnosis_codes": ["E11.9", "I10"],
        },
    }

    result = claim_reconciliation_agent.run(
        dispute=dispute,
        document_result=document_result,
    )

    assert result["status"] == "RECONCILED"
    assert result["summary"]["matched_fields"] == 6
    assert result["review_required"] is False


def test_agent_rejects_invalid_input():
    with pytest.raises(ValueError, match="valid dispute dictionary"):
        claim_reconciliation_agent.run(
            dispute=None,
            document_result={},
        )


def test_agent_rejects_invalid_document_input():
    with pytest.raises(ValueError, match="valid document result dictionary"):
        claim_reconciliation_agent.run(
            dispute={},
            document_result=None,
        )


def test_agent_rejects_malformed_extracted_fields():
    with pytest.raises(ValueError, match="must contain extracted_fields"):
        claim_reconciliation_agent.run(
            dispute={"claimId": "CLM-1"},
            document_result={"extracted_fields": []},
        )