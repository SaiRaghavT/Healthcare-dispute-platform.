"""Unit tests for PY-05 QPA Validation agent, graph, API, and CRM handoff."""

import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.main import app
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.agents.qpa_validation_agent import (
    qpa_validation_agent,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow
from backend.app.modules.payer_preidr.graph.qpa_validation_graph import (
    qpa_validation_graph,
)


TENANT_A = UUID("00000000-0000-0000-0000-000000000001")


def _base_dispute():
    return {
        "id": "PD-QPA-1",
        "claimId": "CLM-QPA-1",
        "provider": "Metro Surgical Center",
        "member": "MEM-QPA-1",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-01",
        "claimType": "PROFESSIONAL",
        "pos": "11",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
        "claim": {
            "planId": "PLAN-PPO-2026",
            "procedureCodes": ["99213"],
            "diagnosisCodes": ["J18.9"],
        },
    }


def _eob_doc():
    return {
        "filename": "eob.txt",
        "document_type": "EOB",
        "status": "FIELDS_EXTRACTED",
        "review_required": False,
        "extracted_fields": {
            "claim_id": "CLM-QPA-1",
            "service_date": "2026-10-15",
            "billed_amount": "1500.00",
            "allowed_amount": "1200.00",
            "paid_amount": "1000.00",
            "procedure_codes": ["99213"],
        },
    }


def test_valid_qpa_input_and_contracted_median_calculation_validated():
    result = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        reconciliation_result={"status": "RECONCILED", "review_required": False, "comparisons": {}},
        validation_result={"status": "VALID", "is_valid": True, "review_required": False},
        qpa_input={
            "supplied_qpa": "1200.00",
            "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
            "methodology_id": "NSA-2019-MEDIAN",
            "calculation_inputs": {
                "median_contracted_rate_2019": "1000.00",
                "cpi_u_index_factor": "1.20",
            },
        },
    )
    assert result["agent_id"] == "PY-05"
    assert result["agent_name"] == "QPA Validation"
    assert result["status"] == "VALIDATED"
    assert result["review_required"] is False
    assert result["supplied_qpa"] == "1200.00"
    assert result["validated_qpa"] == "1200.00"
    assert result["discrepancies"] == []
    assert result["missing_evidence"] == []
    assert result["methodology_reference"]["verified"] is True
    assert result["confidence"] == 1.0


def test_eligible_database_fee_schedule_and_line_item_sum_methodologies():
    db_res = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        qpa_input={
            "supplied_qpa": "330.00",
            "methodology_type": "ELIGIBLE_DATABASE_RATE",
            "calculation_inputs": {
                "database_benchmark_rate": "150.00",
                "geographic_adjustment_applied": True,
                "geographic_adjustment_factor": "1.10",
                "units": "2",
            },
        },
    )
    assert db_res["status"] == "VALIDATED"
    assert db_res["validated_qpa"] == "330.00"

    fee_res = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        qpa_input={
            "supplied_qpa": "625.00",
            "methodology_type": "FEE_SCHEDULE_PERCENTAGE",
            "calculation_inputs": {
                "base_schedule_rate": "500.00",
                "percentage_factor": "1.25",
                "units": "1",
            },
        },
    )
    assert fee_res["status"] == "VALIDATED"
    assert fee_res["validated_qpa"] == "625.00"

    line_res = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        qpa_input={
            "supplied_qpa": "450.00",
            "methodology_type": "LINE_ITEM_SUM",
            "calculation_inputs": {
                "line_items": [
                    {"procedure_code": "99213", "units": "2", "unit_qpa": "150.00"},
                    {"procedure_code": "93000", "units": "1", "unit_qpa": "150.00"},
                ]
            },
        },
    )
    assert line_res["status"] == "VALIDATED"
    assert line_res["validated_qpa"] == "450.00"


def test_calculation_discrepancy_detected_and_flagged():
    result = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        qpa_input={
            "supplied_qpa": "950.00",
            "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
            "calculation_inputs": {
                "median_contracted_rate_2019": "1000.00",
                "cpi_u_index_factor": "1.20",
            },
        },
    )
    assert result["status"] == "FLAGGED"
    assert result["review_required"] is True
    assert result["supplied_qpa"] == "950.00"
    assert result["validated_qpa"] == "1200.00"
    assert result["discrepancies"][0]["code"] == "QPA_CALCULATION_MISMATCH"
    assert result["discrepancies"][0]["difference"] == "250.00"


def test_missing_fields_and_unavailable_methodology_return_unable_to_validate():
    result = qpa_validation_agent.validate(
        dispute={"id": "PD-MIN", "claimId": "CLM-MIN", "serviceDate": "2026-10-15"},
    )
    assert result["status"] == "UNABLE_TO_VALIDATE"
    assert result["review_required"] is True
    assert result["validated_qpa"] is None
    assert result["confidence"] is None
    assert result["limitations"]
    assert "Supplied Qualifying Payment Amount (QPA) figure" in result["missing_evidence"]

    unavail = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        qpa_input={
            "supplied_qpa": "1200.00",
            "methodology_id": "UNSUPPORTED_PROPRIETARY_MODEL",
        },
    )
    assert unavail["status"] == "UNABLE_TO_VALIDATE"
    assert unavail["validated_qpa"] is None
    assert unavail["methodology_reference"]["verified"] is False


def test_invalid_data_types_flagged():
    for bad_qpa in (True, "not-a-number", "-50.00", "100.123", "NaN"):
        res = qpa_validation_agent.validate(
            dispute=_base_dispute(),
            document_result=_eob_doc(),
            qpa_input={
                "supplied_qpa": bad_qpa,
                "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                "calculation_inputs": {
                    "median_contracted_rate_2019": "1000.00",
                    "cpi_u_index_factor": "1.20",
                },
            },
        )
        assert res["status"] == "FLAGGED"
        assert res["discrepancies"][0]["code"] == "INVALID_QPA_INPUT"


def test_missing_supporting_evidence_distinguished_from_calculation_discrepancy():
    dispute = _base_dispute()
    dispute["claim"] = {"procedureCodes": ["99213"]}  # Missing planId
    result = qpa_validation_agent.validate(
        dispute=dispute,
        document_result={"filename": "note.txt", "document_type": "CLINICAL_NOTES", "extracted_fields": {}},
        qpa_input={
            "supplied_qpa": "1200.00",
            "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
            "calculation_inputs": {
                "median_contracted_rate_2019": "1000.00",
                "cpi_u_index_factor": "1.20",
            },
        },
    )
    assert result["status"] == "NEEDS_REVIEW"
    assert result["validated_qpa"] == "1200.00"
    assert result["discrepancies"] == []
    assert "Applicable health plan identifier or plan type" in result["missing_evidence"]
    assert "EOB/ERA or QPA rate determination document" in result["missing_evidence"]


def test_py03_py04_and_py06_consistency_checks_without_overwriting_upstream():
    reconciliation = {
        "status": "DISCREPANCIES_FOUND",
        "review_required": True,
        "comparisons": {
            "allowed_amount": {"status": "MISMATCH", "dispute_value": "1200.00", "document_value": "1100.00"}
        },
    }
    validation = {"status": "REVIEW_REQUIRED", "is_valid": False}
    payment_val = {"status": "REVIEW_REQUIRED", "review_required": True}

    res = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        reconciliation_result=reconciliation,
        validation_result=validation,
        payment_validation_result=payment_val,
        qpa_input={
            "supplied_qpa": "900.00",
            "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
            "calculation_inputs": {
                "median_contracted_rate_2019": "750.00",
                "cpi_u_index_factor": "1.20",
            },
        },
    )
    assert res["status"] == "FLAGGED"
    codes = {d["code"] for d in res["discrepancies"]}
    assert "UPSTREAM_PY03_ALLOWED_AMOUNT_MISMATCH" in codes
    assert "PAID_EXCEEDS_SUPPLIED_QPA" in codes
    assert "ALLOWED_DIFFERS_FROM_VERIFIED_QPA" in codes
    # Upstream dicts must never be mutated
    assert reconciliation["status"] == "DISCREPANCIES_FOUND"
    assert payment_val["status"] == "REVIEW_REQUIRED"


def test_qpa_validation_graph_and_workflow_recovery_skip_completed_py05():
    graph_out = qpa_validation_graph.invoke(
        {
            "dispute": _base_dispute(),
            "document_result": _eob_doc(),
            "qpa_input": {
                "supplied_qpa": "1200.00",
                "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                "calculation_inputs": {
                    "median_contracted_rate_2019": "1000.00",
                    "cpi_u_index_factor": "1.20",
                },
            },
        }
    )
    assert graph_out["qpa_validation_result"]["status"] == "VALIDATED"

    # Recovery after PY-05 completed must resume at PY-06 without re-running PY-05
    state = {
        "workflow_id": "wf-recover-py05",
        "organization_id": str(TENANT_A),
        "dispute": _base_dispute(),
        "document_result": _eob_doc(),
        "reconciliation_result": {"status": "RECONCILED", "review_required": False, "comparisons": {}, "summary": {}},
        "validation_result": {"status": "VALID", "is_valid": True, "review_required": False, "summary": {}, "issues": []},
        "qpa_validation_result": graph_out["qpa_validation_result"],
        "agent_status": {
            "PY-01": "COMPLETED",
            "PY-02": "COMPLETED",
            "PY-03": "COMPLETED",
            "PY-04": "COMPLETED",
            "PY-05": "COMPLETED",
            "PY-06": "PENDING",
            "PY-07": "PENDING",
            "PY-08": "PENDING",
            "PY-09": "PENDING",
            "PY-10": "PENDING",
            "PY-11": "PENDING",
            "PY-12": "PENDING",
            "PY-13": "PENDING",
            "PY-14": "PENDING",
            "PY-15": "PENDING",
            "PY-16": "PENDING",
        },
        "errors": [],
    }
    with (
        patch.object(workflow, "run_py05", side_effect=AssertionError("PY-05 must not rerun")),
        patch.object(
            workflow.payment_validation_graph,
            "invoke",
            return_value={
                "payment_validation_result": {
                    "agent_id": "PY-06", "status": "PASSED", "review_required": False,
                    "summary": {}, "comparisons": {}, "issues": [],
                }
            },
        ),
        patch.object(
            workflow.eligibility_pathway_agent,
            "evaluate",
            return_value={
                "agent_id": "PY-07", "agent_name": "Eligibility & Pathway", "status": "ELIGIBLE", "review_required": False,
                "dispute_type": "OUT_OF_NETWORK_PAYMENT", "selected_pathway": "FEDERAL_IDR",
                "eligibility_conditions": [], "failed_conditions": [], "missing_information": [],
                "explanation": "Eligible for Federal IDR.",
            },
        ),
        patch.object(
            workflow.evidence_readiness_agent,
            "assess",
            return_value={"agent_id": "PY-09", "readiness_status": "READY", "review_required": False, "findings": [], "missing_evidence": []},
        ),
        patch.object(
            workflow.communication_quality_agent,
            "evaluate",
            return_value={"agent_id": "PY-10", "communication_status": "NO_DRAFT", "human_review_required": False, "contradictions": [], "unsupported_statements": [], "ambiguous_statements": [], "missing_information": []},
        ),
        patch.object(
            workflow.similar_dispute_agent,
            "analyze",
            return_value={"agent_id": "PY-14", "status": "INSUFFICIENT_DATA", "similar_disputes": [], "similarity_scores": [], "matching_attributes": []},
        ),
    ):
        resumed = asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))
    assert resumed["workflow_status"] == "COMPLETED"
    assert resumed["agent_status"]["PY-05"] == "COMPLETED"
    assert resumed["agent_status"]["PY-06"] == "COMPLETED"
    assert resumed["agent_status"]["PY-07"] == "COMPLETED"


def test_qpa_validation_api_and_rbac():
    app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
        issuer="https://test.example",
        subject="auditor-1",
        organization_id=TENANT_A,
        role=Role.READ_ONLY_AUDITOR,
    )
    try:
        resp_forbidden = TestClient(app).post(
            "/api/payer-preidr/qpa-validation/run",
            json={"dispute": _base_dispute()},
        )
        assert resp_forbidden.status_code == 403

        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            issuer="https://test.example",
            subject="reviewer-1",
            organization_id=TENANT_A,
            role=Role.REVIEWER,
        )
        resp_ok = TestClient(app).post(
            "/api/payer-preidr/qpa-validation/run",
            json={
                "dispute": _base_dispute(),
                "document_result": _eob_doc(),
                "qpa_input": {
                    "supplied_qpa": "1200.00",
                    "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                    "calculation_inputs": {
                        "median_contracted_rate_2019": "1000.00",
                        "cpi_u_index_factor": "1.20",
                    },
                },
            },
        )
        assert resp_ok.status_code == 200
        body = resp_ok.json()
        assert body["success"] is True
        assert body["data"]["agent_id"] == "PY-05"
        assert body["data"]["status"] == "VALIDATED"
        assert body["data"]["validated_qpa"] == "1200.00"
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_handoff_carries_py05_and_marks_py05_implemented():
    qpa_out = qpa_validation_agent.validate(
        dispute=_base_dispute(),
        document_result=_eob_doc(),
        qpa_input={
            "supplied_qpa": "1200.00",
            "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
            "calculation_inputs": {
                "median_contracted_rate_2019": "1000.00",
                "cpi_u_index_factor": "1.20",
            },
        },
    )
    assert "PY-05" in PAYER_PREIDR_AGENT_IDS
    handoff = build_handoff_payload(
        handoff_id=str(uuid4()),
        dispute=_base_dispute(),
        organization_id=str(TENANT_A),
        payer_name="Alpha Health",
        source_event="WORKFLOW_FINALIZE",
        workflow_execution_id=str(uuid4()),
        workflow_state={"dispute": _base_dispute(), "qpa_validation_result": qpa_out},
        agent_status={agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS},
        workflow_status="COMPLETED",
    )
    assert handoff.outputs.py05_qpa_validation["status"] == "VALIDATED"
    by_id = {e.agent_id: e for e in handoff.agent_catalog}
    assert by_id["PY-05"].implemented is True
    assert by_id["PY-05"].available is True
    assert by_id["PY-07"].implemented is True
    assert by_id["PY-08"].implemented is True
    assert by_id["PY-11"].implemented is True
    assert by_id["PY-16"].implemented is True
