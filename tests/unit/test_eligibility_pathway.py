"""Comprehensive unit tests for PY-07 Eligibility & Pathway Agent."""

import asyncio
import json
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.main import app
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.agents.eligibility_pathway_agent import (
    eligibility_pathway_agent,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow
from backend.app.modules.payer_preidr.graph.eligibility_pathway_graph import (
    eligibility_pathway_graph,
)


TENANT_A = UUID("00000000-0000-0000-0000-000000000001")


def _base_dispute(**overrides):
    data = {
        "id": "PD-ELIG-100",
        "claimId": "CLM-ELIG-100",
        "provider": "Metro Emergency Group",
        "member": "MEM-100",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-01",
        "amount": "500.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
    }
    data.update(overrides)
    return data


def _configured_rules():
    return {
        "ruleset_id": "PAYER-ELIG-RULES-2026",
        "ruleset_version": "2026.2",
        "effective_date": "2026-01-01",
        "provenance": "CONFIGURED",
        "source_description": "Versioned Federal IDR and configured state pathway rules",
        "federal_idr": {
            "rule_id": "FED-IDR-NSA-V2",
            "rule_version": "2026.2",
            "effective_date": "2022-01-01",
            "authoritative_source": "45 CFR Part 149 Federal IDR Eligibility",
            "eligible_dispute_types": ["OUT_OF_NETWORK_PAYMENT", "QPA_DISPUTE"],
            "eligible_plan_types": ["ERISA_SELF_FUNDED", "FEHB"],
            "excluded_plan_types": ["MEDICARE", "MEDICAID", "TRICARE"],
            "excluded_service_categories": ["WORKERS_COMP"],
            "min_service_date": "2022-01-01",
            "require_non_zero_dispute_amount": True,
        },
        "alternative_pathways": [
            {
                "pathway_id": "TX_BENCHMARK_IDR",
                "pathway_name": "Texas TDI Out-of-Network IDR",
                "jurisdictions": ["TX"],
                "plan_types": ["STATE_REGULATED"],
                "dispute_types": ["OUT_OF_NETWORK_PAYMENT", "PAYMENT_DISAGREEMENT"],
                "min_service_date": "2020-01-01",
                "rule_reference": "Tex. Ins. Code Ch. 1467",
                "priority": 10,
            }
        ],
    }


def test_py07_eligible_federal_idr_dispute():
    result = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_id": "PLAN-ERISA-01",
            "plan_type": "ERISA_SELF_FUNDED",
            "network_status": "OUT_OF_NETWORK",
        },
        eligibility_rules=_configured_rules(),
    )

    assert result["agent_id"] == "PY-07"
    assert result["agent_name"] == "Eligibility & Pathway"
    assert result["status"] == "ELIGIBLE"
    assert result["review_required"] is False
    assert result["dispute_type"] == "OUT_OF_NETWORK_PAYMENT"
    assert result["is_payment_disagreement"] is True
    assert result["federal_idr_eligibility"] == "ELIGIBLE"
    assert result["selected_pathway"] == "FEDERAL_IDR"
    assert result["failed_conditions"] == []
    assert result["missing_information"] == []
    assert result["applicable_exclusions"] == []
    assert result["metadata"]["ruleset_id"] == "PAYER-ELIG-RULES-2026"
    assert result["metadata"]["ruleset_version"] == "2026.2"
    assert result["metadata"]["rule_provenance"] == "CONFIGURED"
    assert result["rule_references"][0]["rule_id"] == "FED-IDR-NSA-V2"


def test_py07_ineligible_excluded_plan_and_non_payment_benefit_denial():
    # Excluded plan type -> INELIGIBLE with exclusion captured
    medicare_res = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_type": "MEDICARE",
            "network_status": "OUT_OF_NETWORK",
        },
        eligibility_rules=_configured_rules(),
    )
    assert medicare_res["status"] == "INELIGIBLE"
    assert medicare_res["federal_idr_eligibility"] == "INELIGIBLE"
    assert medicare_res["selected_pathway"] == "NOT_ELIGIBLE_FOR_IDR"
    assert any(e["code"] == "EXCLUDED_PLAN_TYPE" for e in medicare_res["applicable_exclusions"])

    # Benefit denial classified as non-payment disagreement -> NON_IDR_DISPUTE
    denial_res = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(
            claim={
                "adjudication": {
                    "line_decisions": [{"line_id": "1", "covered": False}],
                }
            }
        ),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_type": "ERISA_SELF_FUNDED",
        },
        eligibility_rules=_configured_rules(),
    )
    assert denial_res["status"] == "INELIGIBLE"
    assert denial_res["dispute_type"] == "COVERAGE_OR_BENEFIT_DENIAL"
    assert denial_res["is_payment_disagreement"] is False
    assert denial_res["selected_pathway"] == "NON_IDR_DISPUTE"


def test_py07_alternative_pathway_only_when_jurisdiction_and_rules_match():
    matched_tx = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_type": "STATE_REGULATED",
            "network_status": "OUT_OF_NETWORK",
            "jurisdiction": "TX",
        },
        eligibility_rules=_configured_rules(),
    )
    assert matched_tx["status"] == "ALTERNATIVE_PATHWAY"
    assert matched_tx["federal_idr_eligibility"] == "INELIGIBLE"
    assert matched_tx["selected_pathway"] == "TX_BENCHMARK_IDR"
    assert any(r["rule_id"] == "TX_BENCHMARK_IDR" for r in matched_tx["rule_references"])

    # Unconfigured state jurisdiction ("WA") must NOT invent a Washington pathway
    unmatched_wa = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_type": "STATE_REGULATED",
            "network_status": "OUT_OF_NETWORK",
            "jurisdiction": "WA",
        },
        eligibility_rules=_configured_rules(),
    )
    assert unmatched_wa["status"] == "INELIGIBLE"
    assert unmatched_wa["selected_pathway"] == "NOT_ELIGIBLE_FOR_IDR"


def test_py07_unconfigured_rules_or_missing_information_returns_unable_to_determine(monkeypatch):
    monkeypatch.delenv("PREIDR_ELIGIBILITY_RULES_JSON", raising=False)
    no_rules = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_type": "ERISA_SELF_FUNDED",
            "network_status": "OUT_OF_NETWORK",
        },
    )
    assert no_rules["status"] == "UNABLE_TO_DETERMINE"
    assert no_rules["review_required"] is True
    assert no_rules["federal_idr_eligibility"] == "INDETERMINATE"
    assert no_rules["selected_pathway"] == "INDETERMINATE"
    assert no_rules["metadata"]["rule_provenance"] == "NOT_CONFIGURED"

    # Missing required coverage/party/serviceDate even when rules ARE configured
    incomplete = eligibility_pathway_agent.evaluate(
        dispute={"id": "PD-EMPTY", "claimId": "CLM-EMPTY", "amount": "200.00"},
        eligibility_rules=_configured_rules(),
    )
    assert incomplete["status"] == "UNABLE_TO_DETERMINE"
    assert incomplete["federal_idr_eligibility"] == "INDETERMINATE"
    assert len(incomplete["missing_information"]) >= 4


def test_py07_loads_rules_from_env_and_respects_upstream_review_flags(monkeypatch):
    monkeypatch.setenv("PREIDR_ELIGIBILITY_RULES_JSON", json.dumps(_configured_rules()))
    flagged_upstream = eligibility_pathway_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_input={
            "payer": "Alpha Health Plan",
            "plan_type": "ERISA_SELF_FUNDED",
            "network_status": "OUT_OF_NETWORK",
        },
        reconciliation_result={"status": "RECONCILED"},
        validation_result={"status": "VALID", "is_valid": True},
        qpa_validation_result={"status": "FLAGGED"},
        payment_validation_result={"status": "PASSED"},
    )
    assert flagged_upstream["status"] == "NEEDS_REVIEW"
    assert flagged_upstream["review_required"] is True
    assert flagged_upstream["selected_pathway"] == "REVIEW_REQUIRED"
    assert flagged_upstream["upstream_references"]["py05_status"] == "FLAGGED"


def test_py07_graph_recovery_and_crm_handoff():
    direct = eligibility_pathway_graph.invoke(
        {
            "dispute": _base_dispute(),
            "eligibility_input": {
                "payer": "Alpha Health Plan",
                "plan_type": "ERISA_SELF_FUNDED",
                "network_status": "OUT_OF_NETWORK",
            },
            "eligibility_rules": _configured_rules(),
        }
    )
    elig_out = direct["eligibility_pathway_result"]
    assert elig_out["status"] == "ELIGIBLE"

    # Central workflow recovery skipping already-completed PY-07
    state = {
        "workflow_id": "wf-recover-py07",
        "organization_id": str(TENANT_A),
        "dispute": _base_dispute(),
        "document_result": {"document_type": "EOB", "status": "FIELDS_EXTRACTED", "review_required": False},
        "reconciliation_result": {"status": "RECONCILED", "review_required": False, "comparisons": {}, "summary": {}},
        "validation_result": {"status": "VALID", "is_valid": True, "review_required": False, "summary": {}, "issues": []},
        "qpa_validation_result": {"agent_id": "PY-05", "status": "VALIDATED", "review_required": False},
        "payment_validation_result": {"agent_id": "PY-06", "status": "PASSED", "review_required": False},
        "eligibility_pathway_result": elig_out,
        "agent_status": {
            "PY-01": "COMPLETED",
            "PY-02": "COMPLETED",
            "PY-03": "COMPLETED",
            "PY-04": "COMPLETED",
            "PY-05": "COMPLETED",
            "PY-06": "COMPLETED",
            "PY-07": "COMPLETED",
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
        patch.object(workflow, "run_py07", side_effect=AssertionError("PY-07 must not rerun")),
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
    assert resumed["agent_status"]["PY-07"] == "COMPLETED"

    # CRM handoff exposes PY-07 and keeps unimplemented agents marked NOT_IMPLEMENTED
    assert "PY-07" in PAYER_PREIDR_AGENT_IDS
    handoff = build_handoff_payload(
        handoff_id=str(uuid4()),
        dispute=_base_dispute(),
        organization_id=str(TENANT_A),
        payer_name="Alpha Health Plan",
        source_event="WORKFLOW_FINALIZE",
        workflow_execution_id=str(uuid4()),
        workflow_state={"dispute": _base_dispute(), "eligibility_pathway_result": elig_out},
        agent_status={agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS},
        workflow_status="COMPLETED",
    )
    assert handoff.outputs.py07_eligibility_pathway["status"] == "ELIGIBLE"
    assert handoff.outputs.py07_eligibility_pathway["selected_pathway"] == "FEDERAL_IDR"
    by_id = {entry.agent_id: entry for entry in handoff.agent_catalog}
    assert by_id["PY-07"].implemented is True
    assert by_id["PY-07"].available is True
    assert by_id["PY-08"].implemented is True
    assert by_id["PY-11"].implemented is True
    assert by_id["PY-16"].implemented is True


def test_py07_api_endpoint_and_rbac():
    app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
        issuer="https://test.example",
        subject="auditor-1",
        organization_id=TENANT_A,
        role=Role.READ_ONLY_AUDITOR,
    )
    try:
        forbidden = TestClient(app).post(
            "/api/payer-preidr/eligibility/run",
            json={"dispute": _base_dispute()},
        )
        assert forbidden.status_code == 403

        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            issuer="https://test.example",
            subject="reviewer-1",
            organization_id=TENANT_A,
            role=Role.REVIEWER,
        )
        ok = TestClient(app).post(
            "/api/payer-preidr/eligibility/run",
            json={
                "dispute": _base_dispute(),
                "eligibility_input": {
                    "payer": "Alpha Health Plan",
                    "plan_type": "ERISA_SELF_FUNDED",
                    "network_status": "OUT_OF_NETWORK",
                },
                "eligibility_rules": _configured_rules(),
            },
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["success"] is True
        assert body["data"]["agent_id"] == "PY-07"
        assert body["data"]["status"] == "ELIGIBLE"
        assert body["data"]["selected_pathway"] == "FEDERAL_IDR"
    finally:
        app.dependency_overrides.pop(get_current_actor, None)
