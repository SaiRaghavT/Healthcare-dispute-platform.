"""End-to-end integration demonstration tests for Payer Pre-IDR Engine.

Demonstrates:
1. Dispute intake (PY-01)
2. Upload of multiple synthetic documents
3. Document extraction and classification (PY-02)
4. Mock OCR for synthetic scanned documents
5. Claim reconciliation across documents (PY-03)
6. Data validation (PY-04)
7. Payment validation with CARC/RARC interpretation (PY-06)
8. Evidence readiness (PY-09)
9. Communication drafting (PY-10)
10. Similar dispute identification (PY-14)
11. Human review and approval lifecycle
12. Final workflow result
"""

import asyncio
import base64
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
import pytest

from backend.app.core.authorization import AuthenticatedActor, Role
from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.core.llm.llm_config import LLMConfig
from backend.app.core.llm.llm_service import SharedLLMService
from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    document_intelligence_agent,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.services.carc_rarc_service import interpret_code
from backend.app.modules.payer_preidr.services.mock_ocr_adapter import (
    FIXTURES_BY_ID,
    MockOCRAdapter,
    fixture_marker,
)
from backend.app.modules.payer_preidr.services.payer_config_service import (
    RuleProvenance,
    load_payer_policy_config,
)
from backend.app.modules.payer_preidr.services.reviewer_lifecycle_service import (
    ReviewStatus,
    apply_review_action,
    initialize_review_lifecycle,
)
from tests.unit.test_mock_ocr_adapter import _fixture_content


TENANT_ID = "00000000-0000-0000-0000-000000000001"
EOB_PATH = Path("tests/fixtures/integration_eob.txt")


@pytest.fixture(autouse=True)
def _mock_ai_for_demo(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def _persistence_patches():
    async def analyze(filename: str, content: bytes):
        doc_id = "DOC-SCAN-001" if "eob" in filename.lower() else "DOC-ERA-002"
        return document_intelligence_agent.process_document(
            filename,
            content,
            document_id=doc_id,
        )

    return (
        patch.object(
            preidr_workflow_graph.dispute_repository,
            "find_dispute_by_workflow_execution_id",
            return_value=None,
        ),
        patch.object(
            preidr_workflow_graph.dispute_repository,
            "find_existing_disputes",
            return_value=[],
        ),
        patch.object(preidr_workflow_graph.dispute_repository, "save_dispute"),
        patch.object(preidr_workflow_graph.workflow_repository, "checkpoint"),
        patch.object(
            preidr_workflow_graph.dispute_repository,
            "find_historical_disputes",
            return_value=[
                {
                    "dispute_id": "HIST-DISP-001",
                    "claim_id": "CLM-HIST-101",
                    "claim_type": "EMERGENCY",
                    "billed_amount": Decimal("1500.00"),
                    "allowed_amount": Decimal("1200.00"),
                    "paid_amount": Decimal("1000.00"),
                    "reason_code": "45",
                    "similarity_score": Decimal("0.85"),
                }
            ],
        ),
        patch.object(preidr_workflow_graph, "_analyze_document_isolated", side_effect=analyze),
    )


def test_e2e_twelve_step_happy_path_with_all_eight_agents_and_human_approval():
    """Verify complete 12-step dispute flow across all 8 agents and reviewer approval."""
    workflow_id = str(uuid4())
    scanned_pdf_content = _fixture_content("scanned-eob")
    era_png_content = _fixture_content("era-remittance")

    state = {
        "workflow_id": workflow_id,
        "organization_id": TENANT_ID,
        "audit_actor": "admin-reviewer-01",
        "lease_token": str(uuid4()),
        "trace_id": str(uuid4()),
        "intake_payload": {
            "claimId": "CLM-DEMO-2026",
            "provider": "Metropolitan Health System",
            "member": "Jane Doe",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-11-01",
            "assignedUser": "Lead Analyst",
            "deadline": "2027-01-01",
            "amount": "500.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "1000.00",
            "adjustments": "200.00",
            "memberResponsibility": "0.00",
        },
        "filename": "mock-ocr-eob.pdf",
        "content": scanned_pdf_content,
        "document_id": "DOC-SCAN-001",
        "uploaded_documents": [
            {
                "document_id": "DOC-ERA-002",
                "filename": "mock-ocr-era.png",
                "content_base64": base64.b64encode(era_png_content).decode("ascii"),
            },
        ],
        "agent_status": {
            f"PY-{idx:02d}": "PENDING"
            for idx in range(1, 17)
        },
        "errors": [],
    }

    patches = _persistence_patches()
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        final_state = asyncio.run(preidr_workflow_graph.preidr_workflow_graph.ainvoke(state))

    # 1. Dispute Intake (PY-01)
    assert final_state["agent_status"]["PY-01"] == "COMPLETED"
    assert final_state["dispute"]["claimId"] == "CLM-DEMO-2026"

    # 2 & 3. Document Intelligence & Multi-Document Extraction (PY-02)
    assert final_state["agent_status"]["PY-02"] == "COMPLETED"
    assert final_state["document_result"] is not None

    # 4. Mock OCR Verification (extracted from synthetic scanned document)
    doc_results = final_state.get("document_results", [])
    assert len(doc_results) == 2
    assert doc_results[0]["document_type"] == "EOB"
    assert str(doc_results[0]["extracted_fields"]["billed_amount"]) == "1500.00"
    assert doc_results[1]["document_type"] == "ERA"
    assert doc_results[1]["extracted_fields"]["carc_codes"] == ["1"]

    # 5. Claim Reconciliation (PY-03)
    assert final_state["agent_status"]["PY-03"] == "COMPLETED"
    assert "reconciliation_result" in final_state

    # 6. Data Validation (PY-04)
    assert final_state["agent_status"]["PY-04"] == "COMPLETED"
    assert final_state["validation_result"]["status"] in ("VALID", "WARNING", "REVIEW_REQUIRED")

    # 7. Payment Validation (PY-06)
    assert final_state["agent_status"]["PY-06"] == "COMPLETED"
    assert "payment_validation_result" in final_state

    # 7b. Eligibility & Pathway (PY-07)
    assert final_state["agent_status"]["PY-07"] == "COMPLETED"
    assert "eligibility_pathway_result" in final_state

    # 7c. Deadline & Compliance (PY-08)
    assert final_state["agent_status"]["PY-08"] == "COMPLETED"
    assert "deadline_compliance_result" in final_state

    # 8. Evidence Readiness (PY-09)
    assert final_state["agent_status"]["PY-09"] == "COMPLETED"
    assert "evidence_readiness_result" in final_state

    # 9. Communication Quality (PY-10)
    assert final_state["agent_status"]["PY-10"] == "COMPLETED"
    assert "communication_quality_result" in final_state

    # 10. Similar Dispute & Pattern Analysis (PY-14)
    assert final_state["agent_status"]["PY-14"] == "COMPLETED"
    assert "similar_dispute_result" in final_state

    # 10b. Source Agents (PY-11, PY-12, PY-13, PY-15, PY-16)
    for aid, key in (
        ("PY-11", "batching_result"),
        ("PY-12", "financial_exposure_result"),
        ("PY-13", "dispute_triage_result"),
        ("PY-15", "negotiation_strategy_result"),
        ("PY-16", "idr_readiness_result"),
    ):
        assert final_state["agent_status"][aid] == "COMPLETED"
        assert key in final_state

    # 11. Initial Reviewer Lifecycle Setup
    review_lifecycle = final_state.get("review_lifecycle")
    assert review_lifecycle is not None
    assert review_lifecycle["status"] == ReviewStatus.PENDING_REVIEW.value
    assert review_lifecycle["human_approved"] is False

    # 11b. Human Review and Approval Process
    reviewer_actor = AuthenticatedActor(
        issuer="https://auth.example.com",
        subject="lead-medical-reviewer",
        organization_id=UUID(TENANT_ID),
        role=Role.PAYER_ADMINISTRATOR,
    )
    analyst_actor = AuthenticatedActor(
        issuer="https://auth.example.com",
        subject="senior-dispute-analyst",
        organization_id=UUID(TENANT_ID),
        role=Role.DISPUTE_ANALYST,
    )

    clean_saved_state = {k: v for k, v in final_state.items() if k != "content"}
    mock_record = {
        "id": workflow_id,
        "dispute_id": final_state["dispute"]["id"],
        "workflow_state": clean_saved_state,
    }

    with (
        patch("backend.app.modules.payer_preidr.repositories.workflow_repository.get_execution", return_value=mock_record),
        patch("backend.app.modules.payer_preidr.services.reviewer_lifecycle_service.get_db_connection"),
    ):
        # Step A: Reviewer requests clarifications
        r1 = apply_review_action(
            workflow_id=workflow_id,
            organization_id=TENANT_ID,
            actor=reviewer_actor,
            action="REQUEST_CHANGES",
            reason="Verify out-of-network provider consent form.",
        )
        assert r1.status == ReviewStatus.CHANGES_REQUESTED
        mock_record["workflow_state"]["review_lifecycle"] = r1.model_dump()

        # Step B: Analyst resubmits with additional notes
        r2 = apply_review_action(
            workflow_id=workflow_id,
            organization_id=TENANT_ID,
            actor=analyst_actor,
            action="RESUBMIT",
            reason="Provider consent form attached and verified against state balance billing database.",
        )
        assert r2.status == ReviewStatus.RESUBMITTED
        mock_record["workflow_state"]["review_lifecycle"] = r2.model_dump()

        # Step C: Reviewer grants final human approval
        r3 = apply_review_action(
            workflow_id=workflow_id,
            organization_id=TENANT_ID,
            actor=reviewer_actor,
            action="APPROVE",
            reason="Documentation complete and validated against QPA threshold.",
        )
        assert r3.status == ReviewStatus.APPROVED
        assert r3.human_approved is True
        mock_record["workflow_state"]["review_lifecycle"] = r3.model_dump()

        # Step D: Resolution
        r4 = apply_review_action(
            workflow_id=workflow_id,
            organization_id=TENANT_ID,
            actor=reviewer_actor,
            action="RESOLVE",
            reason="Pre-IDR dispute package finalized and archived.",
        )
        assert r4.status == ReviewStatus.RESOLVED

    # 12. Final Workflow Result Verification
    assert len(r4.history) == 5  # Initial + 4 actions
    assert r4.history[-1].action == "RESOLVE"


def test_edge_case_missing_evidence_detection():
    """Verify PY-09 correctly flags missing mandatory evidence items."""
    workflow_id = str(uuid4())
    state = {
        "workflow_id": workflow_id,
        "organization_id": TENANT_ID,
        "audit_actor": "test-user",
        "lease_token": str(uuid4()),
        "trace_id": str(uuid4()),
        "intake_payload": {
            "claimId": "CLM-MISSING-EV",
            "provider": "Dr. Smith",
            "member": "Patient A",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-11-01",
            "assignedUser": "Analyst 1",
            "deadline": "2027-01-01",
            "amount": "500.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "1000.00",
        },
        "filename": "integration_eob.txt",
        "content": EOB_PATH.read_bytes(),
        "agent_status": {f"PY-{idx:02d}": "PENDING" for idx in range(1, 17)},
        "errors": [],
    }

    patches = _persistence_patches()
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        result = asyncio.run(preidr_workflow_graph.preidr_workflow_graph.ainvoke(state))

    assert result["agent_status"]["PY-09"] == "COMPLETED"
    ev_result = result["evidence_readiness_result"]
    assert "readiness_status" in ev_result
    assert "missing_evidence" in ev_result


def test_edge_case_unknown_carc_rarc_code_handling():
    """Verify unknown CARC/RARC codes are flagged for review and never hallucinated."""
    # Official code 45 is known
    known = interpret_code("CARC", "45")
    assert known.interpreted is True
    assert "charge exceeds fee schedule" in known.description.lower()

    # Synthetic unknown code 999
    unknown = interpret_code("CARC", "999")
    assert unknown.interpreted is False
    assert unknown.review_required is True
    assert unknown.status == "UNKNOWN_CODE"
    assert "X12" in unknown.reference_source

    # Synthetic invalid format code 99999
    invalid = interpret_code("CARC", "99999")
    assert invalid.interpreted is False
    assert invalid.review_required is True
    assert invalid.status == "INVALID_FORMAT"


def test_edge_case_llm_unavailable_deterministic_fallback():
    """Verify workflow succeeds gracefully when external LLM provider is unavailable."""
    workflow_id = str(uuid4())

    failing_provider = MagicMock()
    failing_provider.generate_structured.side_effect = TimeoutError("Simulated LLM API Gateway Timeout")
    failing_provider.generate_structured_sync.side_effect = TimeoutError("Simulated LLM API Gateway Timeout")
    failing_provider.provider_type = "mock"

    fallback_service = SharedLLMService(
        config=LLMConfig(provider="mock", enabled=True),
        provider=failing_provider,
    )

    state = {
        "workflow_id": workflow_id,
        "organization_id": TENANT_ID,
        "audit_actor": "test-user",
        "lease_token": str(uuid4()),
        "trace_id": str(uuid4()),
        "intake_payload": {
            "claimId": "CLM-FALLBACK-TEST",
            "provider": "Provider X",
            "member": "Member Y",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-11-01",
            "assignedUser": "Analyst 1",
            "deadline": "2027-01-01",
            "amount": "500.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "1000.00",
        },
        "filename": "integration_eob.txt",
        "content": EOB_PATH.read_bytes(),
        "agent_status": {f"PY-{idx:02d}": "PENDING" for idx in range(1, 17)},
        "errors": [],
    }

    patches = _persistence_patches()
    with (
        patches[0], patches[1], patches[2], patches[3], patches[4], patches[5],
        patch("backend.app.modules.payer_preidr.graph.preidr_workflow_graph.get_shared_llm_service", return_value=fallback_service),
    ):
        result = asyncio.run(preidr_workflow_graph.preidr_workflow_graph.ainvoke(state))

    # All registered agents should still succeed using deterministic fallbacks
    for agent_id in tuple(f"PY-{idx:02d}" for idx in range(1, 17)):
        assert result["agent_status"][agent_id] == "COMPLETED"

    # Workflow status should be COMPLETED
    assert result["workflow_status"] == "COMPLETED"
    assert result.get("review_lifecycle") is not None
