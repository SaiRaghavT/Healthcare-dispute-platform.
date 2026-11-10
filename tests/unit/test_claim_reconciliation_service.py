import pytest

from backend.app.modules.payer_preidr.services.claim_reconciliation_service import (
    reconcile_claim,
)


@pytest.fixture
def dispute():
    return {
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


@pytest.fixture
def document_result():
    return {
        "status": "FIELDS_EXTRACTED",
        "review_required": False,
        "extracted_fields": {
            "claim_id": "CLM-3001",
            "member_id": "MEM-4001",
            "provider_id": "1234567890",
            "service_date": "10/15/2026",
            "billed_amount": "1500.00",
            "allowed_amount": "1200",
            "paid_amount": "900",
            "diagnosis_codes": ["E11.9", "I10"],
            "procedure_codes": ["99213"],
        },
    }


def test_all_matching_fields_are_reconciled(dispute, document_result):
    result = reconcile_claim(dispute, document_result)

    assert result["status"] == "RECONCILED"
    assert result["summary"]["matched_fields"] == 6
    assert result["summary"]["mismatched_fields"] == 0
    assert result["review_required"] is False


def test_claim_id_mismatch_is_detected(dispute, document_result):
    document_result["extracted_fields"]["claim_id"] = "CLM-9999"

    result = reconcile_claim(dispute, document_result)

    assert result["status"] == "DISCREPANCIES_FOUND"
    assert result["comparisons"]["claim_id"]["status"] == "MISMATCH"
    assert result["review_required"] is True


def test_missing_document_value_is_not_a_mismatch(dispute, document_result):
    document_result["extracted_fields"]["paid_amount"] = None

    result = reconcile_claim(dispute, document_result)

    assert result["comparisons"]["paid_amount"]["status"] == "NOT_AVAILABLE"
    assert result["summary"]["mismatched_fields"] == 0


def test_document_manual_review_is_required(dispute, document_result):
    document_result["status"] = "NEEDS_MANUAL_REVIEW"
    document_result["review_required"] = True

    result = reconcile_claim(dispute, document_result)

    assert result["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert result["review_required"] is True


def test_member_and_provider_ids_are_not_directly_compared(
    dispute,
    document_result,
):
    result = reconcile_claim(dispute, document_result)

    assert (
        result["non_comparable_fields"]["member_id"]["status"]
        == "NOT_COMPARABLE"
    )
    assert (
        result["non_comparable_fields"]["provider_id"]["status"]
        == "NOT_COMPARABLE"
    )


def test_invalid_amount_is_detected(dispute, document_result):
    document_result["extracted_fields"]["billed_amount"] = "invalid"

    result = reconcile_claim(dispute, document_result)

    assert result["status"] == "INVALID_DATA"
    assert result["comparisons"]["billed_amount"]["status"] == "INVALID_VALUE"


def test_missing_comparison_values_return_insufficient_data(
    dispute,
    document_result,
):
    dispute["claimId"] = None
    dispute["serviceDate"] = None
    dispute["billedAmount"] = None
    dispute["allowedAmount"] = None
    dispute["paidAmount"] = None
    dispute["claim"]["diagnosisCodes"] = None

    result = reconcile_claim(dispute, document_result)

    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["summary"]["matched_fields"] == 0


def test_empty_unprovided_diagnosis_codes_are_unavailable_not_invalid(
    dispute,
    document_result,
):
    dispute["claim"]["diagnosisCodes"] = []

    result = reconcile_claim(dispute, document_result)

    assert result["comparisons"]["diagnosis_codes"]["status"] == "NOT_AVAILABLE"
    assert result["summary"]["invalid_fields"] == 0
    assert result["summary"]["unavailable_fields"] == 1
    assert result["status"] == "INSUFFICIENT_DATA"
