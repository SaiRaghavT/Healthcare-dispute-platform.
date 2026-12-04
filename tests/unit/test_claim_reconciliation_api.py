from fastapi.testclient import TestClient

from backend.app.main import app


def test_reconciliation_api_returns_review_details_and_decimal_values():
    payload = {
        "dispute": {
            "id": "PD-API-1",
            "claimId": "CLM-API-1",
            "serviceDate": "2026-10-15",
            "billedAmount": 0.3,
            "allowedAmount": 0.2,
            "paidAmount": 0.1,
            "claim": {"diagnosisCodes": ["E11.9", "I10"]},
        },
        "document_result": {
            "filename": "synthetic-eob.txt",
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {
                "claim_id": "CLM-OTHER",
                "service_date": "2026-10-15",
                "billed_amount": "0.29",
                "allowed_amount": "0.20",
                "paid_amount": "0.10",
                "diagnosis_codes": ["I10", "E11.9"],
            },
            "field_candidates": {
                "claim_id": [{
                    "raw_value": "CLM-OTHER",
                    "source_snippet": "Claim Number: CLM-OTHER",
                    "location": {"line": 2},
                }],
                "billed_amount": [{
                    "raw_value": "0.29",
                    "source_snippet": "Billed Amount: 0.29",
                    "location": {"line": 5},
                }],
            },
        },
    }

    with TestClient(app) as client:
        response = client.post(
            "/api/payer-preidr/reconciliation/run",
            json=payload,
        )

    assert response.status_code == 200
    result = response.json()["data"]
    assert result["status"] == "DISCREPANCIES_FOUND"
    claim_id = result["comparisons"]["claim_id"]
    assert claim_id["reconciliation_status"] == "MISMATCH"
    assert claim_id["source_document"] == "synthetic-eob.txt"
    assert claim_id["evidence"][0]["location"] == {"line": 2}
    billed = result["comparisons"]["billed_amount"]
    assert billed["status"] == "MISMATCH"
    assert billed["dispute_value"] == "0.30"
    assert billed["document_value"] == "0.29"
    assert any(item["field"] == "billed_amount" for item in result["discrepancies"])
