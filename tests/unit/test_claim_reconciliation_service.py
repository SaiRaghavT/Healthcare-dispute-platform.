from decimal import Decimal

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
    assert (
        result["comparisons"]["claim_id"]["reconciliation_status"]
        == "MISMATCH"
    )
    assert result["discrepancies"][0]["field"] == "claim_id"
    assert "CLM-3001" in result["discrepancies"][0]["explanation"]
    assert result["review_required"] is True


def test_service_date_mismatch_is_explained(dispute, document_result):
    document_result["extracted_fields"]["service_date"] = "2026-10-16"

    result = reconcile_claim(dispute, document_result)

    comparison = result["comparisons"]["service_date"]
    assert comparison["status"] == "MISMATCH"
    assert comparison["reconciliation_status"] == "MISMATCH"
    assert "2026-10-15" in comparison["explanation"]
    assert "2026-10-16" in comparison["explanation"]
    assert result["review_required"] is True


def test_malformed_claim_identifier_is_invalid_not_stringified(
    dispute,
    document_result,
):
    dispute["claimId"] = {"value": "CLM-3001"}

    result = reconcile_claim(dispute, document_result)

    comparison = result["comparisons"]["claim_id"]
    assert comparison["status"] == "INVALID_VALUE"
    assert comparison["reconciliation_status"] == "INVALID_VALUE"
    assert result["status"] == "INVALID_DATA"
    assert result["review_required"] is True


def test_malformed_nested_claim_data_is_rejected(dispute, document_result):
    dispute["claim"] = ["not", "a", "claim mapping"]

    with pytest.raises(ValueError, match="claim must be a mapping"):
        reconcile_claim(dispute, document_result)


@pytest.mark.parametrize(
    ("field", "claim_key", "document_value"),
    [
        ("billed_amount", "billedAmount", "1400.00"),
        ("allowed_amount", "allowedAmount", "1100.00"),
        ("paid_amount", "paidAmount", "800.00"),
    ],
)
def test_financial_mismatches_are_reported_for_human_review(
    dispute,
    document_result,
    field,
    claim_key,
    document_value,
):
    dispute[claim_key] = "1500.00" if field == "billed_amount" else "1200.00"
    document_result["extracted_fields"][field] = document_value

    result = reconcile_claim(dispute, document_result)

    assert result["comparisons"][field]["status"] == "MISMATCH"
    assert result["comparisons"][field]["reconciliation_status"] == "MISMATCH"
    assert result["status"] == "DISCREPANCIES_FOUND"
    assert result["review_required"] is True


def test_missing_document_value_is_not_a_mismatch(dispute, document_result):
    document_result["extracted_fields"]["paid_amount"] = None

    result = reconcile_claim(dispute, document_result)

    assert result["comparisons"]["paid_amount"]["status"] == "NOT_AVAILABLE"
    assert (
        result["comparisons"]["paid_amount"]["reconciliation_status"]
        == "MISSING_IN_DOCUMENT"
    )
    assert result["discrepancies"][0]["status"] == "MISSING_IN_DOCUMENT"
    assert result["summary"]["mismatched_fields"] == 0


def test_missing_claim_value_is_distinguished_from_missing_document_value(
    dispute,
    document_result,
):
    dispute["claimId"] = ""

    result = reconcile_claim(dispute, document_result)

    comparison = result["comparisons"]["claim_id"]
    assert comparison["status"] == "NOT_AVAILABLE"
    assert comparison["reconciliation_status"] == "MISSING_IN_CLAIM"
    assert comparison["claim_value"] == ""


def test_document_manual_review_is_required(dispute, document_result):
    document_result["status"] = "NEEDS_MANUAL_REVIEW"
    document_result["review_required"] = True

    result = reconcile_claim(dispute, document_result)

    assert result["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert result["review_required"] is True


def test_nonempty_document_conflicts_require_review_even_if_flag_is_false(
    dispute,
    document_result,
):
    document_result["conflicts"] = ["EOB and ERA paid amounts conflict."]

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


def test_financial_amounts_reject_bad_grouping_and_unsupported_precision(
    dispute,
    document_result,
):
    for value in ("1,2.00", "500.001"):
        dispute["billedAmount"] = value
        result = reconcile_claim(dispute, document_result)
        assert result["comparisons"]["billed_amount"]["status"] == "INVALID_VALUE"

    dispute["billedAmount"] = "$1,500.00"
    result = reconcile_claim(dispute, document_result)
    assert result["comparisons"]["billed_amount"]["status"] == "MATCH"


def test_equivalent_decimal_formats_match_without_float_rounding(
    dispute,
    document_result,
):
    dispute["billedAmount"] = Decimal("0.30")
    document_result["extracted_fields"]["billed_amount"] = "$0.30"

    result = reconcile_claim(dispute, document_result)

    comparison = result["comparisons"]["billed_amount"]
    assert comparison["status"] == "MATCH"
    assert comparison["dispute_value"] == Decimal("0.30")
    assert comparison["document_value"] == "$0.30"


def test_empty_claim_and_document_data_are_incomplete_not_reconciled():
    result = reconcile_claim(
        dispute={},
        document_result={
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {},
        },
    )

    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["review_required"] is True
    assert all(
        comparison["reconciliation_status"] == "MISSING_IN_BOTH"
        for comparison in result["comparisons"].values()
    )


@pytest.mark.parametrize(
    ("field_name", "first_value", "second_value"),
    [
        ("claim_id", "CLM-OTHER", "CLM-3002"),
        ("service_date", "2026-10-14", "2026-10-16"),
        ("paid_amount", "850.00", "900.00"),
    ],
)
def test_document_conflicts_are_explicit_and_keep_candidate_provenance(
    dispute,
    document_result,
    field_name,
    first_value,
    second_value,
):
    document_result["extracted_fields"][field_name] = None
    document_result["field_conflicts"] = [{
        "field_name": field_name,
        "candidate_values": [first_value, second_value],
        "candidates": [
            {
                "raw_value": first_value,
                "source_snippet": f"{field_name}: {first_value}",
                "location": {"page": 1, "line": 2},
            },
            {
                "raw_value": second_value,
                "source_snippet": f"{field_name}: {second_value}",
                "location": {"page": 2, "line": 3},
            },
        ],
    }]
    document_result["filename"] = "two-page-eob.pdf"

    result = reconcile_claim(dispute, document_result)

    comparison = result["comparisons"][field_name]
    assert comparison["status"] == "NOT_AVAILABLE"
    assert comparison["reconciliation_status"] == "CONFLICTING_DOCUMENT_VALUES"
    assert comparison["document_value"] is None
    assert comparison["document_candidates"] == [first_value, second_value]
    assert comparison["source_document"] == "two-page-eob.pdf"
    assert comparison["evidence"][1]["location"] == {"page": 2, "line": 3}
    assert result["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert result["review_required"] is True


def test_comparison_includes_document_evidence_when_values_match(
    dispute,
    document_result,
):
    document_result["filename"] = "claim.pdf"
    document_result["field_candidates"] = {
        "claim_id": [{
            "raw_value": "CLM-3001",
            "normalized_value": "CLM-3001",
            "source_snippet": "Claim Number: CLM-3001",
            "location": {"page": 1, "line": 4},
        }]
    }

    result = reconcile_claim(dispute, document_result)

    comparison = result["comparisons"]["claim_id"]
    assert comparison["reconciliation_status"] == "MATCH"
    assert comparison["source_document"] == "claim.pdf"
    assert comparison["evidence"] == [{
        "value": "CLM-3001",
        "snippet": "Claim Number: CLM-3001",
        "location": {"page": 1, "line": 4},
    }]
    assert result["discrepancies"] == []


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


def test_code_order_is_normalized_and_procedure_codes_compare_when_claim_has_them(
    dispute,
    document_result,
):
    dispute["claim"]["diagnosisCodes"] = ["I10", "E11.9"]
    dispute["claim"]["procedureCodes"] = ["99214", "99213"]
    document_result["extracted_fields"]["diagnosis_codes"] = ["E11.9", "I10"]
    document_result["extracted_fields"]["procedure_codes"] = ["99213", "99214"]

    result = reconcile_claim(dispute, document_result)

    assert result["comparisons"]["diagnosis_codes"]["status"] == "MATCH"
    assert result["comparisons"]["procedure_codes"]["status"] == "MATCH"
    assert "procedure_codes" not in result["non_comparable_fields"]


def test_procedure_codes_are_not_compared_when_claim_contract_omits_them(
    dispute,
    document_result,
):
    result = reconcile_claim(dispute, document_result)

    assert "procedure_codes" not in result["comparisons"]
    assert (
        result["non_comparable_fields"]["procedure_codes"]["status"]
        == "NOT_COMPARABLE"
    )
    assert (
        result["non_comparable_fields"]["procedure_codes"]["document_value"]
        == ["99213"]
    )


def test_multiple_documents_reconcile_shared_values_and_keep_provenance(
    dispute,
    document_result,
):
    first = {
        **document_result,
        "document_id": "doc-1",
        "filename": "eob.pdf",
    }
    second = {
        **document_result,
        "document_id": "doc-2",
        "filename": "era.pdf",
        "extracted_fields": dict(document_result["extracted_fields"]),
    }

    result = reconcile_claim(
        dispute,
        first,
        document_results=[first, second],
    )

    assert result["status"] == "RECONCILED"
    assert result["comparisons"]["paid_amount"]["status"] == "MATCH"
    assert result["comparisons"]["paid_amount"]["source_documents"] == [
        "eob.pdf",
        "era.pdf",
    ]
    assert result["aggregated_document_result"]["extracted_fields"]["paid_amount"] == "900"
    assert [item["document_id"] for item in result["document_results"]] == [
        "doc-1",
        "doc-2",
    ]


def test_conflicting_values_across_documents_remain_unconfirmed(
    dispute,
    document_result,
):
    first = {
        **document_result,
        "document_id": "doc-1",
        "filename": "eob.pdf",
    }
    second = {
        **document_result,
        "document_id": "doc-2",
        "filename": "era.pdf",
        "extracted_fields": {
            **document_result["extracted_fields"],
            "paid_amount": "850.00",
        },
    }

    result = reconcile_claim(
        dispute,
        first,
        document_results=[first, second],
    )

    comparison = result["comparisons"]["paid_amount"]
    assert result["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert comparison["reconciliation_status"] == "CONFLICTING_DOCUMENT_VALUES"
    assert comparison["document_value"] is None
    assert comparison["document_candidates"] == ["900", "850.00"]
    assert {
        evidence["document_id"] for evidence in comparison["evidence"]
    } == {"doc-1", "doc-2"}
    assert result["aggregated_document_result"]["extracted_fields"]["paid_amount"] is None


def test_low_confidence_document_value_is_not_treated_as_confirmed(
    dispute,
    document_result,
):
    first = {
        **document_result,
        "document_id": "doc-1",
        "field_confidences": {"claim_id": 0.38},
    }
    second = {
        **document_result,
        "document_id": "doc-2",
        "extracted_fields": dict(document_result["extracted_fields"]),
    }

    result = reconcile_claim(
        dispute,
        first,
        document_results=[first, second],
    )

    assert result["status"] == "DOCUMENT_REVIEW_REQUIRED"
    assert result["review_required"] is True
    assert result["low_confidence_fields"] == ["claim_id"]
    assert result["aggregated_document_result"]["extracted_fields"]["claim_id"] is None
