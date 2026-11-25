import asyncio
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.schemas.agent_results import (
    EvidenceReadinessResult,
)


TENANT_ID = "00000000-0000-0000-0000-000000000001"
EOB_PATH = Path("tests/fixtures/integration_eob.txt")


@pytest.fixture(autouse=True)
def _mock_ai_for_five_agent(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def _workflow_state(payload, *, workflow_id=None):
    return {
        "workflow_id": workflow_id or str(uuid4()),
        "organization_id": TENANT_ID,
        "audit_actor": "authenticated-subject",
        "lease_token": str(uuid4()),
        "trace_id": str(uuid4()),
        "intake_payload": payload,
        "filename": EOB_PATH.name,
        "content": EOB_PATH.read_bytes(),
        "agent_status": {
            agent: "PENDING"
            for agent in (
                "PY-01",
                "PY-02",
                "PY-03",
                "PY-04",
                "PY-05",
                "PY-06",
                "PY-07",
                "PY-08",
                "PY-09",
                "PY-10",
                "PY-11",
                "PY-12",
                "PY-13",
                "PY-14",
                "PY-15",
                "PY-16",
            )
        },
        "errors": [],
    }


def _complete_payload():
    return {
        "claimId": "CLM-INT-1001",
        "provider": "Integration Test Provider",
        "member": "Integration Test Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "assignedUser": "Integration Test Owner",
        "deadline": "2027-01-01",
        "amount": "500.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
        "adjustments": "200.00",
        "memberResponsibility": "0.00",
    }


def _persistence_patches():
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
        patch.object(
            preidr_workflow_graph.workflow_repository,
            "checkpoint",
        ),
        patch.object(
            preidr_workflow_graph.dispute_repository,
            "find_historical_disputes",
            return_value=[],
        ),
    )


def test_actual_eight_agent_workflow_checkpoints_and_resumes_after_py04():
    workflow_id = str(uuid4())
    persistence_patches = _persistence_patches()
    with (
        persistence_patches[0],
        persistence_patches[1],
        persistence_patches[2] as save_dispute,
        persistence_patches[3] as checkpoint,
        persistence_patches[4],
    ):
        result = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(
                _workflow_state(_complete_payload(), workflow_id=workflow_id)
            )
        )

        assert result["workflow_status"] == "COMPLETED"
        assert result["agent_status"] == {
            "PY-01": "COMPLETED",
            "PY-02": "COMPLETED",
            "PY-03": "COMPLETED",
            "PY-04": "COMPLETED",
            "PY-05": "COMPLETED",
            "PY-06": "COMPLETED",
            "PY-07": "COMPLETED",
            "PY-08": "COMPLETED",
            "PY-09": "COMPLETED",
            "PY-10": "COMPLETED",
            "PY-11": "COMPLETED",
            "PY-12": "COMPLETED",
            "PY-13": "COMPLETED",
            "PY-14": "COMPLETED",
            "PY-15": "COMPLETED",
            "PY-16": "COMPLETED",
        }
        assert result["dispute"]["id"].startswith("PD-")
        assert result["dispute"]["auditHistory"][0]["user"] == "authenticated-subject"
        assert result["duplicate_check_status"] == "COMPLETED"
        assert result["duplicate_check_review_required"] is False
        assert result["dispute"]["amount"] == Decimal("500.00")
        assert result["dispute"]["billedAmount"] == Decimal("1500.00")
        assert result["document_result"]["extracted_fields"]["billed_amount"] == Decimal("1500.00")
        assert result["document_result"]["normalized_values"]["billed_amount"] == Decimal("1500.00")
        assert result["reconciliation_result"]["comparisons"]["billed_amount"]["status"] == "MATCH"
        assert result["reconciliation_result"]["comparisons"]["billed_amount"]["dispute_value"] == Decimal("1500.00")
        assert result["reconciliation_result"]["comparisons"]["billed_amount"]["document_value"] == Decimal("1500.00")
        assert "summary" in result["validation_result"]
        assert result["validation_result"]["summary"]["total_rules_checked"] == result["validation_result"]["summary"]["evaluated_rules"]
        assert result["validation_result"]["rule_results"]
        assert result["payment_validation_result"]["agent_id"] == "PY-06"
        assert result["payment_validation_result"]["status"] == "REVIEW_REQUIRED"
        assert result["payment_validation_result"]["review_required"] is True
        assert result["payment_validation_result"]["validated_amounts"]["billed_amount"]["dispute"]["decimal_value"] == "1500.00"
        assert result["payment_validation_result"]["validated_amounts"]["billed_amount"]["document"]["decimal_value"] == "1500.00"
        assert result["evidence_readiness_result"]["agent_id"] == "PY-09"
        assert result["evidence_readiness_result"]["readiness_status"] == "REVIEW_REQUIRED"
        assert result["communication_quality_result"]["agent_id"] == "PY-10"
        assert result["communication_quality_result"]["communication_status"] == "NO_DRAFT"
        assert result["similar_dispute_result"]["agent_id"] == "PY-14"
        assert result["similar_dispute_result"]["status"] == "INSUFFICIENT_DATA"
        assert (
            result["similar_dispute_result"]["analysis_context"][
                "communication_quality"
            ]["status"]
            == result["communication_quality_result"]["communication_status"]
        )
        save_dispute.assert_called_once()
        assert save_dispute.call_args.args[0]["id"] == result["dispute"]["id"]

        stages = [call.kwargs["stage"] for call in checkpoint.call_args_list]
        assert stages == [
            "PY-01",
            "PY-02",
            "PY-03",
            "PY-04",
            "PY-05",
            "PY-06",
            "PY-07",
            "PY-08",
            "PY-09",
            "PY-10",
            "PY-11",
            "PY-12",
            "PY-13",
            "PY-14",
            "PY-15",
            "PY-16",
            "FINALIZE",
        ]
        py05_checkpoint = checkpoint.call_args_list[4].kwargs["workflow_state"]
        assert py05_checkpoint["agent_status"]["PY-05"] == "COMPLETED"
        assert "qpa_validation_result" in py05_checkpoint
        py04_checkpoint = checkpoint.call_args_list[3].kwargs["workflow_state"]
        assert py04_checkpoint["agent_status"]["PY-04"] == "COMPLETED"
        assert "reconciliation_result" in py04_checkpoint
        assert "validation_result" in py04_checkpoint
        with (
            patch.object(
                workflow_repository,
                "encrypt_workflow_value",
                side_effect=lambda value: value,
            ),
            patch.object(
                workflow_repository,
                "decrypt_workflow_value",
                side_effect=lambda value: value,
            ),
        ):
            py04_checkpoint = workflow_repository._open_json(
                workflow_repository._seal_json(py04_checkpoint)
            )
        assert isinstance(py04_checkpoint["dispute"]["amount"], Decimal)
        assert isinstance(
            py04_checkpoint["document_result"]["extracted_fields"]["billed_amount"],
            Decimal,
        )

        resumed_state = {
            **py04_checkpoint,
            "workflow_id": str(uuid4()),
            "organization_id": TENANT_ID,
            "lease_token": str(uuid4()),
            "trace_id": str(uuid4()),
            "agent_status": {
                **py04_checkpoint["agent_status"],
                "PY-05": "PENDING",
                "PY-06": "PENDING",
                "PY-07": "PENDING",
                "PY-08": "PENDING",
            },
            "errors": [],
        }
        resumed = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(resumed_state)
        )
        assert resumed["workflow_status"] == "COMPLETED"
        assert resumed["agent_status"]["PY-06"] == "COMPLETED"
        assert resumed["payment_validation_result"]["status"] == "REVIEW_REQUIRED"
        assert resumed["agent_status"]["PY-07"] == "COMPLETED"
        assert resumed["eligibility_pathway_result"]["agent_id"] == "PY-07"
        assert resumed["agent_status"]["PY-08"] == "COMPLETED"
        assert resumed["deadline_compliance_result"]["agent_id"] == "PY-08"
        assert resumed["agent_status"]["PY-09"] == "COMPLETED"
        assert resumed["agent_status"]["PY-10"] == "COMPLETED"
        assert resumed["evidence_readiness_result"]["readiness_status"] == "REVIEW_REQUIRED"
        assert resumed["business_status"] == "INCOMPLETE"
        assert resumed["dispute"] == result["dispute"]


def test_actual_workflow_handles_invalid_and_incomplete_financial_inputs():
    invalid_payload = {**_complete_payload(), "amount": "1,2.00"}
    persistence_patches = _persistence_patches()
    with (
        persistence_patches[0],
        persistence_patches[1],
        persistence_patches[2],
        persistence_patches[3],
        persistence_patches[4],
    ):
        invalid = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(
                _workflow_state(invalid_payload)
            )
        )
    assert invalid["workflow_status"] == "FAILED"
    assert invalid["agent_status"]["PY-01"] == "FAILED"
    assert invalid["agent_status"]["PY-02"] == "SKIPPED"
    assert invalid["agent_status"]["PY-06"] == "SKIPPED"
    assert invalid["agent_status"]["PY-09"] == "SKIPPED"
    assert invalid["agent_status"]["PY-10"] == "SKIPPED"
    assert invalid["agent_status"]["PY-14"] == "SKIPPED"
    assert invalid["errors"][0]["failure_category"] == "INVALID_INPUT"
    assert invalid["errors"][0]["retryable"] is False

    incomplete_payload = {
        **_complete_payload(),
        "allowedAmount": None,
        "paidAmount": None,
        "adjustments": None,
        "memberResponsibility": None,
    }
    persistence_patches = _persistence_patches()
    with (
        persistence_patches[0],
        persistence_patches[1],
        persistence_patches[2],
        persistence_patches[3],
        persistence_patches[4],
    ):
        incomplete = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(
                _workflow_state(incomplete_payload)
            )
        )
    assert incomplete["workflow_status"] == "COMPLETED"
    assert incomplete["payment_validation_result"]["status"] == "REVIEW_REQUIRED"
    assert incomplete["agent_status"]["PY-06"] == "COMPLETED"
    assert incomplete["agent_status"]["PY-09"] == "COMPLETED"
    assert incomplete["agent_status"]["PY-10"] == "COMPLETED"
    assert incomplete["agent_status"]["PY-14"] == "COMPLETED"


def test_actual_workflow_marks_incomplete_duplicate_identity_for_review():
    payload = {**_complete_payload(), "provider": ""}
    persistence_patches = _persistence_patches()
    with (
        persistence_patches[0],
        persistence_patches[1],
        persistence_patches[2],
        persistence_patches[3],
        persistence_patches[4],
    ):
        result = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(
                _workflow_state(payload)
            )
        )

    assert result["workflow_status"] == "COMPLETED"
    assert result["duplicate_check_status"] == "INDETERMINATE"
    assert result["duplicate_check_review_required"] is True


def test_py09_incomplete_evidence_is_serialized_and_consumed_by_py10():
    state = {
        "dispute": {"id": "PD-PY09-SYNTHETIC", "claimType": "professional"},
        "document_result": {
            "filename": "synthetic-eob.txt",
            "document_type": "EOB",
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {},
            "field_evidence": {},
            "review_reasons": [],
            "validation_errors": [],
            "conflicts": [],
            "recommended_actions": [],
        },
        "document_results": [
            {
                "document_id": "doc-claim-form",
                "filename": "synthetic-claim-form.txt",
                "document_type": "CLAIM_FORM",
                "status": "FIELDS_EXTRACTED",
                "review_required": False,
                "extracted_fields": {"claim_id": "CLM-SYNTHETIC"},
                "field_evidence": {},
                "field_conflicts": [],
                "conflicts": [],
            },
            {
                "document_id": "doc-unknown",
                "filename": "synthetic-unknown.txt",
                "document_type": "UNKNOWN",
                "status": "NEEDS_MANUAL_REVIEW",
                "review_required": True,
                "extracted_fields": {},
                "field_evidence": {},
                "field_conflicts": [],
                "conflicts": [],
            },
        ],
        "reconciliation_result": {"status": "RECONCILED", "comparisons": {}},
        "validation_result": {"status": "VALID"},
        "payment_validation_result": {"status": "PASSED"},
        "agent_status": {},
    }

    with patch.dict(
        "os.environ",
        {"PREIDR_EVIDENCE_RULES_JSON": '{"professional":["EOB","CLAIM_FORM"]}'},
    ):
        py09_result = preidr_workflow_graph.run_py09(state)

    serialized_result = py09_result["evidence_readiness_result"]
    assert py09_result["agent_status"]["PY-09"] == "COMPLETED"
    assert serialized_result["readiness_status"] == "INCOMPLETE"
    assert serialized_result["missing_evidence"] == ["EOB"]
    assert len(serialized_result["available_evidence"]) == 2
    assert {
        reference["document_id"]
        for reference in serialized_result["source_references"]
        if reference.get("document_id")
    } == {"doc-claim-form", "doc-unknown"}
    EvidenceReadinessResult.model_validate(serialized_result)

    py10_state = {
        **state,
        **py09_result,
        "communication_draft": None,
        "generate_communication_draft": True,
        "communication_template": "EVIDENCE_CLARIFICATION",
        "organization_id": TENANT_ID,
    }
    py10_result = preidr_workflow_graph.run_py10(py10_state)
    assert py10_result["agent_status"]["PY-10"] == "COMPLETED"
    quality_result = py10_result["communication_quality_result"]
    assert quality_result["communication_status"] == "REVIEW_REQUIRED"
    assert quality_result["human_review_required"] is True
    assert "EOB" in quality_result["generated_draft"]
    assert any(
        finding.get("source_agent") == "PY-09"
        for finding in quality_result["upstream_findings"]
    )

    with patch.object(
        preidr_workflow_graph.dispute_repository,
        "find_historical_disputes",
        return_value=[],
    ):
        py14_result = preidr_workflow_graph.run_py14(
            {**py10_state, **py10_result}
        )
    communication_context = py14_result["similar_dispute_result"][
        "analysis_context"
    ]["communication_quality"]
    assert {
        finding["category"] for finding in communication_context["findings"]
    } >= {"upstream_findings"}
    assert "generated_draft" not in communication_context
    assert "original_draft" not in communication_context


def test_central_workflow_generates_reviewer_draft_and_hands_findings_to_py14():
    state = _workflow_state(_complete_payload())
    state.update(
        {
            "communication_draft": "You failed to review review this claim.",
            "generate_communication_draft": True,
            "communication_template": "INTERNAL_REVIEWER_SUMMARY",
        }
    )
    persistence_patches = _persistence_patches()
    with (
        persistence_patches[0],
        persistence_patches[1],
        persistence_patches[2],
        persistence_patches[3],
        persistence_patches[4],
    ):
        result = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(state)
        )

    quality_result = result["communication_quality_result"]
    assert result["workflow_status"] == "COMPLETED"
    assert quality_result["template_used"] == "INTERNAL_REVIEWER_SUMMARY"
    assert quality_result["original_draft"] == state["communication_draft"]
    assert quality_result["generated_draft"] is not None
    assert quality_result["human_review_required"] is True
    assert any(
        finding["kind"] == "REPEATED_WORD"
        for finding in quality_result["grammar_findings"]
    )
    py14_context = result["similar_dispute_result"]["analysis_context"][
        "communication_quality"
    ]
    assert any(
        finding.get("kind") == "REPEATED_WORD"
        for finding in py14_context["findings"]
    )
    assert any(
        finding.get("kind") == "AGGRESSIVE_OR_ACCUSATORY"
        for finding in py14_context["findings"]
    )
    assert "generated_draft" not in py14_context
    assert "original_draft" not in py14_context
