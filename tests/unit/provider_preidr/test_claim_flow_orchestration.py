"""Unit tests for the integrated Provider Pre-IDR agent workflow."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState
from backend.app.modules.provider_preidr.graph.workflow import (
    build_provider_preidr_graph,
)


@pytest.fixture
def test_org_id() -> UUID:
    return UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def test_claim_id() -> UUID:
    return UUID("99999999-9999-4999-8999-999999999999")


def test_workflow_halts_if_claim_not_registered(test_org_id):
    """If claim_id is missing, the workflow halts immediately at A01."""
    graph = build_provider_preidr_graph()
    
    initial_state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "is_claim_registered": False,
    }

    result = graph.invoke(initial_state)

    assert result["current_step"] == "a01_intake"
    assert result["is_claim_registered"] is False
    assert result["halt_reason"] == "CLAIM_NOT_REGISTERED"
    assert "ingested_documents" not in result
    assert "analysis_id" not in result


def test_workflow_halts_before_a02_when_remittance_absent(test_org_id, test_claim_id, monkeypatch):
    """A02 requires accepted active payer remittance evidence."""
    graph = build_provider_preidr_graph()

    # Provide a synthetic PDF for A08
    fake_pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF"

    from tests.unit.provider_preidr.test_a08_document_intake import FakeDocumentService

    fake_service = FakeDocumentService()
    from backend.app.modules.provider_preidr.agents.document_intake import agent as a08_mod
    monkeypatch.setattr(a08_mod, "DocumentService", lambda: fake_service)

    initial_state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "is_claim_registered": True,
        "input_files": [
            {
                "content": fake_pdf,
                "file_name": "clinical_note.pdf",
                "category": "CLINICAL",
            }
        ],
        "has_active_remittance": False,
    }

    result = graph.invoke(initial_state)

    # Reached bridge_remittance, but halted before A02
    assert result["current_step"] == "bridge_remittance"
    assert result["has_active_remittance"] is False
    assert "analysis_id" not in result


def test_workflow_executes_full_spine_to_underpayment(test_org_id, test_claim_id, monkeypatch):
    """Full execution: A01 -> A08 -> A09 -> A10 -> Remittance -> A02 -> A03."""
    graph = build_provider_preidr_graph()

    fake_eob_pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF"

    from tests.unit.provider_preidr.test_a08_document_intake import FakeDocumentService

    fake_service = FakeDocumentService()
    from backend.app.modules.provider_preidr.agents.document_intake import agent as a08_mod
    monkeypatch.setattr(a08_mod, "DocumentService", lambda: fake_service)

    analysis_id = uuid4()
    snapshot_hash = "sha256_mock_snapshot_hash_1234567890abcdef"

    initial_state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "is_claim_registered": True,
        "input_files": [
            {
                "content": fake_eob_pdf,
                "file_name": "eob_remittance.pdf",
                "category": "EOB",
            }
        ],
        "has_active_remittance": True,
        "analysis_id": analysis_id,
        "snapshot_hash": snapshot_hash,
        "financial_analysis": {
            "total_billed": "12500.00",
            "total_allowed": "1800.00",
            "total_paid": "1200.00",
        },
        "contractual_benchmark": {
            "benchmark_id": str(uuid4()),
            "rate_amount": "4850.00",
            "source": "CONTRACT_FEE_SCHEDULE",
        },
    }

    result = graph.invoke(initial_state)

    # Assert all nodes executed cleanly
    assert result["is_claim_registered"] is True
    assert len(result["ingested_documents"]) == 1
    assert result["has_active_remittance"] is True
    assert result["analysis_id"] == analysis_id
    assert result["snapshot_hash"] == snapshot_hash

    # Assert A03 deterministic underpayment calculation
    assert result["underpayment_status"] == "POTENTIAL_UNDERPAYMENT_DETECTED"
    # 4850.00 - 1800.00 = 3050.00
    assert result["potential_underpayment_amount"] == "3050.00"
    assert len(result["underpayment_findings"]) == 1
    assert result["underpayment_findings"][0]["provenance_snapshot_hash"] == snapshot_hash

    # Assert A04 CARC/RARC Intelligence executed
    assert "carc_rarc_analysis" in result
    assert result["clinical_rebuttal"] is not None

    # Assert A05 Federal IDR Eligibility executed cleanly
    assert result["is_idr_eligible"] is True
    assert result["idr_statutory_regime"] == "FEDERAL_NSA"
    assert result["idr_federal_admin_fee"] == "15.00"
    assert "idr_eligibility_analysis" in result

    # Assert A06 Deadline Intelligence executed in Phase 3
    assert result["next_deadline_name"] is not None
    assert result["business_days_to_next_deadline"] is not None
    assert len(result["deadline_milestones"]) == 5
    assert result["overall_deadline_urgency"] in ("HEALTHY", "WARNING", "CRITICAL", "EXPIRED")
    assert "deadline_analysis" in result

    # Assert A10 Evidence Readiness evaluated in Phase 3
    assert result["current_step"] == "a10_evidence_readiness"
    assert "readiness_status" in result


def test_workflow_route_claim_execution(test_claim_id, monkeypatch):
    """Test the FastAPI route invoking the connected agent workflow."""
    from fastapi.testclient import TestClient
    from backend.app.modules.provider_preidr.api.application import app

    client = TestClient(app)
    response = client.post(f"/api/v1/provider-preidr/workflow/claims/{test_claim_id}/run")
    assert response.status_code == 200
    data = response.json()
    assert data["claim_id"] == str(test_claim_id)
    assert data["is_claim_registered"] is True
    assert "current_step" in data


def test_a01_promotes_statutory_routing_fields(test_org_id, test_claim_id):
    """A01 must promote POS, specialty, state, and claim type to top-level state."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a01_intake

    state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "canonical_claim": {
            "service_lines": [
                {"line_number": 1, "place_of_service": "21"},
            ],
            "provider_specialty": "EMERGENCY_MEDICINE",
            "state_of_service": "TX",
            "claim_type": "PROFESSIONAL",
        },
        "raw_payload": {
            "coverage_type": "COMMERCIAL_SELF_INSURED",
            "network_status": "OUT_OF_NETWORK",
        },
    }

    result = node_a01_intake(state)
    assert result["is_claim_registered"] is True
    assert result["place_of_service"] == "21"
    assert result["provider_specialty"] == "EMERGENCY_MEDICINE"
    assert result["state_of_service"] == "TX"
    assert result["claim_type"] == "PROFESSIONAL"
    assert result["coverage_type"] == "COMMERCIAL_SELF_INSURED"
    assert result["network_status"] == "OUT_OF_NETWORK"


def test_a03_treats_cms_puf_strictly_as_reference_signal(test_org_id, test_claim_id):
    """A03 must never treat CMS PUF or peer averages as proof of underpayment."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a03_underpayment_detection

    state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "analysis_id": uuid4(),
        "snapshot_hash": "hash_123456",
        "financial_analysis": {
            "total_allowed": "1500.00",
        },
        "contractual_benchmark": {
            "benchmark_id": "puf_ref_1",
            "rate_amount": "2800.00",
            "source": "CMS_PUF",
        },
    }

    result = node_a03_underpayment_detection(state)
    assert result["underpayment_status"] == "REFERENCE_SIGNAL_ONLY"
    assert result["potential_underpayment_amount"] == "0.00"
    assert len(result["underpayment_findings"]) == 1
    assert result["underpayment_findings"][0]["finding_type"] == "REFERENCE_SIGNAL"
    assert "CMS PUF and peer averages are reference signals" in result["underpayment_findings"][0]["note"]


def test_a04_receives_clinical_narrative_from_a09(test_org_id, test_claim_id):
    """A04 combines operative notes, acuity, and clinical summaries from A09."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a04_carc_rarc

    state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "carc_codes": ["CO-45"],
        "rarc_codes": ["N130"],
        "extracted_entities": [
            {
                "field_name": "CLINICAL_SUMMARY",
                "extracted_value": "Patient presented with acute trauma requiring emergency surgery.",
            },
            {
                "field_name": "PATIENT_ACUITY",
                "extracted_value": "Level 5 critical trauma.",
            },
        ],
    }

    result = node_a04_carc_rarc(state)
    assert "carc_rarc_analysis" in result
    assert result["clinical_rebuttal"] is not None


