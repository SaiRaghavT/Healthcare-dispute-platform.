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
    from backend.app.modules.provider_preidr.agents.a08_document_intake import agent as a08_mod
    from backend.app.modules.provider_preidr.agents.a09_document_intelligence import agent as a09_mod
    from backend.app.modules.provider_preidr.agents.a10_evidence_readiness import agent as a10_mod
    monkeypatch.setattr(a08_mod, "DocumentService", lambda: fake_service)
    monkeypatch.setattr(a09_mod, "DocumentService", lambda: fake_service)
    monkeypatch.setattr(a10_mod, "DocumentService", lambda: fake_service)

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
    from backend.app.modules.provider_preidr.agents.a08_document_intake import agent as a08_mod
    from backend.app.modules.provider_preidr.agents.a09_document_intelligence import agent as a09_mod
    from backend.app.modules.provider_preidr.agents.a10_evidence_readiness import agent as a10_mod
    monkeypatch.setattr(a08_mod, "DocumentService", lambda: fake_service)
    monkeypatch.setattr(a09_mod, "DocumentService", lambda: fake_service)
    monkeypatch.setattr(a10_mod, "DocumentService", lambda: fake_service)

    analysis_id = uuid4()
    snapshot_hash = "sha256_mock_snapshot_hash_1234567890abcdef"

    initial_state: ProviderPreIdrState = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "is_claim_registered": True,
        "run_deadline_intelligence": True,
        "input_files": [
            {
                "content": fake_eob_pdf,
                "file_name": "eob_remittance.pdf",
                "category": "EOB",
            }
        ],
        "has_active_remittance": True,
        "run_claim_analysis": True,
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
        "run_underpayment_detection": True,
        "coverage_type": "COMMERCIAL_SELF_INSURED",
        "network_status": "OUT_OF_NETWORK",
        "place_of_service": "23",
        "verified_payment_receipt_date": "2026-06-01",
        "payment_receipt_evidence_ref": "synthetic-receipt",
        "deadline_reviewed_facts": {
            "remittance_date": {
                "event_id": str(uuid4()), "event_date": "2026-06-01", "document_id": str(uuid4()),
                "document_version": 1, "document_sha256": "a" * 64,
                "reviewer_id": str(uuid4()), "source_reference": "synthetic receipt", "scope_key": "claim",
            },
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

    from types import SimpleNamespace
    from backend.app.core.database import get_db
    from backend.app.modules.provider_preidr.api import workflow
    from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context
    monkeypatch.setitem(app.dependency_overrides, get_provider_context, lambda: ProviderContext(uuid4(), uuid4()))
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: SimpleNamespace(
        scalar=lambda statement: SimpleNamespace(normalized_claim={}),
    ))
    reviewed_facts = {
        "verified_payment_receipt_date": "2026-06-01",
        "payment_receipt_evidence_ref": str(uuid4()),
    }
    monkeypatch.setattr(workflow, "resolve_workflow_events", lambda *args: reviewed_facts)

    def invoke(initial_state):
        assert all(initial_state[key] == value for key, value in reviewed_facts.items())
        return {**initial_state, "current_step": "a06_deadline_intelligence"}

    monkeypatch.setattr(workflow, "build_provider_preidr_graph", lambda: SimpleNamespace(invoke=invoke))

    client = TestClient(app)
    response = client.post(f"/api/v1/provider-preidr/workflow/claims/{test_claim_id}/run?run_deadline_intelligence=true")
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





def test_deadline_workflow_requires_opt_in():
    from backend.app.modules.provider_preidr.graph.workflow import route_after_a05, route_after_remittance_bridge

    assert route_after_a05({}) == "a10_evidence_readiness"
    assert route_after_a05({"run_deadline_intelligence": True}) == "a06_deadline_intelligence"
    evidence = {"verified_payment_receipt_date": "2026-11-02"}
    assert route_after_remittance_bridge(evidence) != "a05_federal_idr_eligibility"
    assert route_after_remittance_bridge({**evidence, "run_deadline_intelligence": True}) == "a05_federal_idr_eligibility"


def test_a03_workflow_requires_explicit_opt_in():
    """A03 is an explicitly invoked specialist agent and must not run automatically."""
    from backend.app.modules.provider_preidr.graph.workflow import route_after_a02

    # Even with snapshot_hash and contractual_benchmark, A03 does not run unless run_underpayment_detection is True
    assert route_after_a02({
        "snapshot_hash": "hash_123",
        "contractual_benchmark": {"rate_amount": "5000.00"},
    }) == "a04_carc_rarc"

    assert route_after_a02({
        "snapshot_hash": "hash_123",
        "contractual_benchmark": {"rate_amount": "5000.00"},
        "run_underpayment_detection": False,
    }) == "a04_carc_rarc"

    assert route_after_a02({
        "snapshot_hash": "hash_123",
        "contractual_benchmark": {"rate_amount": "5000.00"},
        "run_underpayment_detection": True,
    }) == "a03_underpayment_detection"


def test_a02_workflow_requires_explicit_opt_in(test_org_id, test_claim_id, monkeypatch):
    """A01 -> A08 -> A09 -> bridge_remittance must NOT invoke A02 unless run_claim_analysis=True."""
    graph = build_provider_preidr_graph()
    fake_pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF"

    from tests.unit.provider_preidr.test_a08_document_intake import FakeDocumentService
    from backend.app.modules.provider_preidr.agents.document_intake import agent as a08_mod
    from backend.app.modules.provider_preidr.agents.document_intelligence import agent as a09_mod
    from backend.app.modules.provider_preidr.services.A02_claim_analysis import canonical_analysis_service

    fake_service = FakeDocumentService()
    monkeypatch.setattr(a08_mod, "DocumentService", lambda: fake_service)
    monkeypatch.setattr(a09_mod, "DocumentService", lambda: fake_service)

    called = []
    monkeypatch.setattr(
        canonical_analysis_service,
        "analyze_registered_claim",
        lambda *args, **kwargs: called.append(True),
    )

    result = graph.invoke({
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "is_claim_registered": True,
        "input_files": [{"content": fake_pdf, "file_name": "eob.pdf", "category": "EOB"}],
        "has_active_remittance": True,
    })

    assert result["current_step"] == "bridge_remittance"
    assert called == []
    assert "analysis_id" not in result


def test_a07_partitions_ineligible_claims_with_statutory_citation():
    """A07 must pre-filter and partition ineligible claims without rejecting the entire batch."""
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.service import BatchingIntelligenceService
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
        BatchGenerationRequest,
        BatchCandidateClaim,
        BatchCandidateClaimLine,
    )
    from datetime import date

    eligible_claim = BatchCandidateClaim(
        claim_id="claim-eligible",
        provider_npi="1992837465",
        payer_id="PAYER-001",
        patient_id="patient-1",
        encounter_id="enc-1",
        open_negotiation_start_date=date(2026, 11, 10),
        open_negotiation_end_date=date(2026, 12, 24),
        is_idr_eligible=True,
        statutory_regime="FEDERAL_NSA",
        lines=[
            BatchCandidateClaimLine(
                line_id="line-e1",
                claim_id="claim-eligible",
                line_number=1,
                service_code="99285",
                service_date=date(2026, 11, 10),
            )
        ],
    )

    ineligible_claim = BatchCandidateClaim(
        claim_id="claim-ineligible",
        provider_npi="1992837465",
        payer_id="PAYER-001",
        patient_id="patient-2",
        encounter_id="enc-2",
        open_negotiation_start_date=date(2026, 11, 10),
        open_negotiation_end_date=date(2026, 12, 24),
        is_idr_eligible=False,
        statutory_regime="STATE_BIFURCATED_TX",
        ineligibility_reason="Bifurcated under Texas State IDR regime",
        lines=[
            BatchCandidateClaimLine(
                line_id="line-ie1",
                claim_id="claim-ineligible",
                line_number=1,
                service_code="99285",
                service_date=date(2026, 11, 10),
            )
        ],
    )

    unassessed_claim = BatchCandidateClaim(
        claim_id="claim-unassessed",
        provider_npi="1992837465",
        payer_id="PAYER-001",
        patient_id="patient-3",
        encounter_id="enc-3",
        open_negotiation_start_date=date(2026, 11, 10),
        open_negotiation_end_date=date(2026, 12, 24),
        is_idr_eligible=None,  # Missing A05 assessment
        lines=[
            BatchCandidateClaimLine(
                line_id="line-ua1",
                claim_id="claim-unassessed",
                line_number=1,
                service_code="99285",
                service_date=date(2026, 11, 10),
            )
        ],
    )

    service = BatchingIntelligenceService()
    req = BatchGenerationRequest(
        tenant_id="tenant-123",
        claims=[eligible_claim, ineligible_claim, unassessed_claim],
        use_llm_assist=False,
    )

    result = service.generate_and_validate_batches(req)
    incompatible_ids = {c.claim_id for c in result.incompatible_claims}
    unresolved_ids = {c.claim_id for c in result.unresolved_claims}

    assert "claim-ineligible" in incompatible_ids
    assert "claim-unassessed" not in incompatible_ids  # UNASSESSED must never be marked INELIGIBLE
    assert "claim-unassessed" in unresolved_ids

    unresolved_rec = next(c for c in result.unresolved_claims if c.claim_id == "claim-unassessed")
    assert unresolved_rec.status == "UNASSESSED"
    assert "Required Federal IDR eligibility assessment or evidence is unavailable" in unresolved_rec.reason
    assert "Execute A05 Federal IDR Eligibility Assessment" in unresolved_rec.required_action

    # The eligible claim forms a proposed batch successfully
    assert len(result.proposed_batches) == 1
    assert "claim-eligible" in result.proposed_batches[0].claim_ids

    # Ineligible claims carry proper statutory citations
    inelig_record = next(c for c in result.incompatible_claims if c.claim_id == "claim-ineligible")
    assert "Regime Mismatch" in inelig_record.statutory_violation
    assert "Texas" in inelig_record.reason


def test_a07_node_consumes_a06_timing_and_cooling_off(test_org_id, test_claim_id):
    """A07 node extracts cooling-off lockout and milestones directly from A06 output."""
    from backend.app.modules.provider_preidr.graph.nodes import node_a07_batching_intelligence

    state = {
        "organization_id": test_org_id,
        "claim_id": test_claim_id,
        "run_batching_intelligence": True,
        "is_idr_eligible": True,
        "idr_statutory_regime": "FEDERAL_NSA",
        "deadline_analysis": {
            "agent_id": "a06-assessment-001",
            "cooling_off_assessment": {
                "is_prohibited": True,
                "determination_date": "2026-10-01",
                "prohibition_end_date": "2026-12-30",
                "prohibition_basis": "90_CALENDAR_DAYS",
                "statutory_citation": "45 CFR § 149.510(c)(4)(vi)",
            },
            "milestones": [
                {
                    "stage": "OPEN_NEGOTIATION",
                    "milestone_name": "Open Negotiation Period",
                    "trigger_date": "2026-11-05",
                    "due_date": "2026-12-18",
                }
            ],
        },
    }

    result = node_a07_batching_intelligence(state)
    assert result["current_step"] == "a07_batching_intelligence"
    assert len(result["incompatible_batch_claims"]) == 1
    assert "active statutory cooling-off" in result["incompatible_batch_claims"][0]["reason"]
    assert "45 CFR § 149.510(c)(4)(vi)" in result["incompatible_batch_claims"][0]["statutory_violation"]

