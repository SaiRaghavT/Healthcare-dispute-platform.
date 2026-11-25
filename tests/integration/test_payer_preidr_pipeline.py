
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.modules.payer_preidr.agents.dispute_intake_agent import (
    DisputeIntakeAgent,
)


@pytest.fixture(autouse=True)
def _mock_ai_for_pipeline(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    document_intelligence_agent,
)
from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)
from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
)
from tests.unit.test_claim_reconciliation_service import dispute


def create_dispute():
    """Create a deterministic dispute for integration testing."""

    payload = {
        "claimId": "CLM-INT-1001",
        "provider": "Integration Test Provider",
        "member": "Integration Test Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "assignedUser": "Integration Test Owner",
        "deadline": "2027-01-01",
        "amount": "500.00",
        "reason": "Payment discrepancy",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
    }

    agent = DisputeIntakeAgent(
        id_generator=lambda: "INTEGRATION001",
        clock=lambda: datetime(2026, 11, 5, tzinfo=timezone.utc),
    )

    result = agent.register(payload, [])

    assert result.dispute is not None, result.validation_errors

    return result.dispute


def test_complete_payer_preidr_four_agent_pipeline():
    """
    Verify the complete data flow across:
    PY-01 Dispute Intake
    PY-02 Document Intelligence
    PY-03 Claim Reconciliation
    PY-04 Data Validation
    """

    # --------------------------------------------------
    # PY-01: Dispute Intake
    # --------------------------------------------------

    dispute = create_dispute()

    assert dispute["id"] == "PD-INTEGRATION001"
    assert dispute["claimId"] == "CLM-INT-1001"

    # --------------------------------------------------
    # PY-02: Document Intelligence
    # --------------------------------------------------

    fixture = Path("tests/fixtures/integration_eob.txt")

    assert fixture.exists(), "Integration EOB fixture is missing"

    document = document_intelligence_agent.process_document(
        filename=fixture.name,
        content=fixture.read_bytes(),
    )

    assert document["document_type"] == "EOB"
    assert document["status"] == "FIELDS_EXTRACTED"
    assert document["review_required"] is False

    extracted_fields = document["extracted_fields"]

    assert extracted_fields["claim_id"] == "CLM-INT-1001"
    assert extracted_fields["member_id"] == "MEM-1001"
    assert extracted_fields["provider_id"] == "1234567893"
    assert extracted_fields["service_date"] == "2026-10-15"

    assert extracted_fields["billed_amount"] == 1500.0
    assert extracted_fields["allowed_amount"] == 1200.0
    assert extracted_fields["paid_amount"] == 1000.0

    assert extracted_fields["diagnosis_codes"] == ["J18.9"]
    assert extracted_fields["procedure_codes"] == ["99213"]

    assert 0 <= document["classification_confidence"] <= 1

    assert isinstance(document["field_confidences"], dict)
    assert isinstance(document["field_evidence"], dict)
    assert isinstance(document["validation_errors"], list)
    assert isinstance(document["conflicts"], list)

    # --------------------------------------------------
    # PY-03: Claim Reconciliation
    # --------------------------------------------------

    reconciliation = claim_reconciliation_agent.run(
        dispute,
        document,
    )

    assert reconciliation["claim_id"] == "CLM-INT-1001"

    comparisons = reconciliation["comparisons"]
    assert comparisons["billed_amount"]["reconciliation_status"] == "MATCH"
    assert comparisons["billed_amount"]["source_document"] == fixture.name
    assert comparisons["diagnosis_codes"]["reconciliation_status"] == "MISSING_IN_CLAIM"
    assert reconciliation["non_comparable_fields"]["procedure_codes"]["status"] == "NOT_COMPARABLE"

    # Expected matching fields
    for field in [
        "claim_id",
        "billed_amount",
        "allowed_amount",
        "paid_amount",
        "service_date",
    ]:
        assert comparisons[field]["status"] == "MATCH"

    # Diagnosis codes are not populated by PY-01 currently, so the
    # comparison is unavailable rather than invalid input.
    assert comparisons["diagnosis_codes"]["status"] == "NOT_AVAILABLE"

    summary = reconciliation["summary"]

    assert summary["matched_fields"] == 5
    assert summary["invalid_fields"] == 0
    assert summary["mismatched_fields"] == 0
    assert summary["unavailable_fields"] == 1

    assert reconciliation["status"] == "INSUFFICIENT_DATA"
    assert reconciliation["review_required"] is True

    # --------------------------------------------------
    # PY-04: Data Validation
    # --------------------------------------------------

    validation = data_validation_agent.validate(
        dispute,
        document,
        reconciliation,
    )

    assert validation["status"] == "REVIEW_REQUIRED"
    assert validation["is_valid"] is True
    assert validation["review_required"] is True

    validation_summary = validation["summary"]

    assert validation_summary["failed_rules"] == 0
    assert validation_summary["warning_rules"] == 2

    # Preserve the aggregate review status and the specific missing-field finding.
    reconciliation_issues = [
        issue
        for issue in validation["issues"]
        if issue["rule_id"].startswith("conflict.reconciliation")
    ]

    assert len(reconciliation_issues) == 2

    aggregate_issue = next(
        issue for issue in reconciliation_issues if issue["field"] == "reconciliation"
    )

    assert aggregate_issue["category"] == "CONFLICT"
    assert aggregate_issue["severity"] == "WARNING"
    assert aggregate_issue["dispute_value"] == "INSUFFICIENT_DATA"
    missing_finding = next(
        issue
        for issue in reconciliation_issues
        if issue["field"] == "reconciliation.diagnosis_codes"
    )
    assert missing_finding["outcome"] == "WARNING"
    assert missing_finding["details"]["reconciliation_status"] == "MISSING_IN_CLAIM"

    assert validation["recommended_actions"]


def test_document_intelligence_rejects_unsupported_file():
    """Verify that unsupported document formats fail safely."""

    with pytest.raises(
        DocumentExtractionError,
        match="Unsupported file type",
    ):
        document_intelligence_agent.process_document(
            filename="unsupported.exe",
            content=b"test document content",
        )


def test_incomplete_py02_result_requires_py03_review_and_preserves_fields():
    dispute = create_dispute()
    document = document_intelligence_agent.process_document(
        filename="incomplete-eob.txt",
        content=(
            b"Explanation of Benefits\n"
            b"Claim Number: CLM-INT-1001\n"
            b"Date of Service: 2026-10-15\n"
            b"Billed Amount: $1,500.00\n"
            b"Allowed Amount: $1,200.00\n"
        ),
    )

    reconciliation = claim_reconciliation_agent.run(
        dispute=dispute,
        document_result=document,
    )

    assert document["extracted_fields"]["claim_id"] == "CLM-INT-1001"
    assert document["extracted_fields"]["billed_amount"] == 1500.0
    assert document["status"] == "NEEDS_MANUAL_REVIEW"
    assert document["review_required"] is True
    assert any("Paid Amount" in reason for reason in document["review_reasons"])
    assert reconciliation["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert reconciliation["review_required"] is True


def test_py02_conflicting_payment_values_are_not_confirmed_by_py03():
    dispute = create_dispute()
    document = document_intelligence_agent.process_document(
        filename="conflicting-eob.txt",
        content=(
            b"Explanation of Benefits\n"
            b"Claim Number: CLM-INT-1001\n"
            b"Date of Service: 2026-10-15\n"
            b"Billed Amount: $1,500.00\n"
            b"Allowed Amount: $1,200.00\n"
            b"Paid Amount: $1,000.00\n"
            b"Paid Amount: $900.00\n"
        ),
    )

    reconciliation = claim_reconciliation_agent.run(
        dispute=dispute,
        document_result=document,
    )

    assert document["extracted_fields"]["paid_amount"] is None
    assert document["review_required"] is True
    assert reconciliation["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert reconciliation["comparisons"]["paid_amount"]["status"] == "NOT_AVAILABLE"
    assert (
        reconciliation["comparisons"]["paid_amount"]["reconciliation_status"]
        == "CONFLICTING_DOCUMENT_VALUES"
    )
    assert reconciliation["comparisons"]["paid_amount"]["document_value"] is None
    assert reconciliation["document_conflicts"]["fields"][0]["field_name"] == "paid_amount"
    assert reconciliation["document_conflicts"]["fields"][0]["candidate_values"] == [
        "$1,000.00",
        "$900.00",
    ]
    validation = data_validation_agent.validate(
        dispute=dispute,
        document_result=document,
        reconciliation_result=reconciliation,
    )
    assert validation["review_required"] is True
    assert any(
        issue["field"] == "reconciliation"
        for issue in validation["issues"]
    )
