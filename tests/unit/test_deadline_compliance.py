"""Comprehensive unit tests for PY-08 Deadline & Compliance Agent."""

import asyncio
import json
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.main import app
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.agents.deadline_compliance_agent import (
    deadline_compliance_agent,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow
from backend.app.modules.payer_preidr.graph.deadline_compliance_graph import (
    deadline_compliance_graph,
)


TENANT_A = UUID("00000000-0000-0000-0000-000000000001")


def _base_dispute(**overrides):
    data = {
        "id": "PD-DL-100",
        "claimId": "CLM-DL-100",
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


def _elig_federal(**overrides):
    data = {
        "agent_id": "PY-07",
        "status": "ELIGIBLE",
        "review_required": False,
        "dispute_type": "OUT_OF_NETWORK_PAYMENT",
        "federal_idr_eligibility": "ELIGIBLE",
        "selected_pathway": "FEDERAL_IDR",
        "metadata": {"ruleset_id": "ELIG-V1", "ruleset_version": "2026.1"},
    }
    data.update(overrides)
    return data


def _configured_deadline_rules(**overrides):
    base = {
        "ruleset_id": "PAYER-DL-RULES-2026",
        "ruleset_version": "2026.3",
        "effective_date": "2026-01-01",
        "provenance": "CONFIGURED",
        "source_description": "Versioned configurable Federal IDR and alternative pathway operational deadlines",
        "timezone": "America/New_York",
        "holidays": ["2026-11-11", "2026-11-26"],
        "weekend_days": [5, 6],
        "default_due_soon_days": 5,
        "rules": [
            {
                "rule_id": "FED-OPEN-NEG-WINDOW",
                "deadline_name": "Open Negotiation Initiation Deadline",
                "stage": "OPEN_NEGOTIATION",
                "pathways": ["FEDERAL_IDR"],
                "trigger_event": "DISPUTE_OR_NOTICE_RECEIVED",
                "trigger_field": "received_date",
                "calculation_method": "BUSINESS_DAYS",
                "offset_days": 10,
                "due_soon_threshold_days": 3,
                "completion_event": "OPEN_NEGOTIATION_INITIATED",
                "effective_date": "2026-01-01",
                "rule_version": "2026.3",
                "authoritative_source": "Configured Operational Federal IDR Rule A",
                "recommended_action": "Initiate open negotiation in CRM with provider.",
            },
            {
                "rule_id": "FED-OPEN-NEG-END",
                "deadline_name": "Open Negotiation Period Close",
                "stage": "OPEN_NEGOTIATION",
                "pathways": ["FEDERAL_IDR"],
                "trigger_event": "OPEN_NEGOTIATION_INITIATED",
                "trigger_field": "open_negotiation_initiated_at",
                "calculation_method": "CALENDAR_DAYS",
                "offset_days": 30,
                "due_soon_threshold_days": 5,
                "completion_event": "NEGOTIATION_FAILED",
                "effective_date": "2026-01-01",
                "rule_version": "2026.3",
                "authoritative_source": "Configured Federal IDR Open Negotiation Period",
                "recommended_action": "Record negotiation settlement or failure upon expiration.",
            },
            {
                "rule_id": "FED-IDR-FILING-WINDOW",
                "deadline_name": "Federal IDR Submission Window",
                "stage": "FEDERAL_IDR",
                "pathways": ["FEDERAL_IDR"],
                "trigger_event": "OPEN_NEGOTIATION_PERIOD_EXPIRED",
                "trigger_field": "open_negotiation_end_date",
                "calculation_method": "BUSINESS_DAYS",
                "offset_days": 4,
                "due_soon_threshold_days": 2,
                "completion_event": "IDR_SUBMITTED",
                "effective_date": "2026-01-01",
                "rule_version": "2026.3",
                "authoritative_source": "Configured Federal IDR Initiation Rule",
                "chained_from_deadline_id": "FED-OPEN-NEG-END",
                "recommended_action": "Authorize and submit Federal IDR filing if negotiation failed.",
            },
            {
                "rule_id": "TX-STATE-FILING",
                "deadline_name": "Texas TDI Mediation Request Deadline",
                "stage": "ALTERNATIVE_PATHWAY",
                "pathways": ["TX_BENCHMARK_IDR"],
                "trigger_event": "DISPUTE_RECEIVED",
                "trigger_field": "received_date",
                "calculation_method": "CALENDAR_DAYS",
                "offset_days": 20,
                "due_soon_threshold_days": 5,
                "effective_date": "2026-01-01",
                "rule_version": "2026.3",
                "authoritative_source": "Configured State Alternative Pathway Rule",
                "recommended_action": "Submit request to Texas TDI mediation portal.",
            },
        ],
    }
    base.update(overrides)
    return base


def test_py08_calendar_and_business_day_weekend_holiday_timezone_calculation():
    # receivedDate = 2026-11-02 (Monday), 10 business days excluding weekends & 2026-11-11 (Veterans Day)
    # Business days counted: Nov 3,4,5,6 (4), skip 7-8, Nov 9,10 (6), skip 11 (holiday), Nov 12,13 (8), skip 14-15, Nov 16,17 (10) -> 2026-11-17
    # Open negotiation initiated via UTC timestamp 2026-11-04T02:00:00Z -> in America/New_York (EDT UTC-4 on Nov 3 before DST end? Nov 1 2026 is DST end, so Nov 4 is EST UTC-5 = 2026-11-03 21:00 EST -> trigger_date local = 2026-11-03!)
    # 30 calendar days from 2026-11-03 = 2026-12-03; chained 4 business days from 2026-12-03 (Thu) = Dec 4(1), skip 5-6, Dec 7(2), Dec 8(3), Dec 9(4) -> 2026-12-09.
    result = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(receivedDate="2026-11-02"),
        eligibility_pathway_result=_elig_federal(),
        crm_events=[
            {
                "event_type": "NEGOTIATION_OPENED",
                "created_at": "2026-11-04T02:00:00Z",
            }
        ],
        deadline_input={"as_of": "2026-11-29"},
        deadline_rules=_configured_deadline_rules(),
    )

    by_id = {d["deadline_id"]: d for d in result["deadlines"]}
    # First deadline COMPLETED because NEGOTIATION_OPENED recorded!
    assert by_id["FED-OPEN-NEG-WINDOW"]["due_date"] == "2026-11-17"
    assert by_id["FED-OPEN-NEG-WINDOW"]["status"] == "COMPLETED"
    assert by_id["FED-OPEN-NEG-WINDOW"]["calculation_method"] == "BUSINESS_DAYS"
    assert by_id["FED-OPEN-NEG-WINDOW"]["timezone"] == "America/New_York"

    # Second deadline converted UTC timestamp to 2026-11-03 EST, +30 calendar days -> 2026-12-03 (4 days from 2026-11-29 -> DUE_SOON)
    assert by_id["FED-OPEN-NEG-END"]["trigger_date"].startswith("2026-11-03")
    assert by_id["FED-OPEN-NEG-END"]["due_date"] == "2026-12-03"
    assert by_id["FED-OPEN-NEG-END"]["status"] == "DUE_SOON"
    assert by_id["FED-OPEN-NEG-END"]["remaining_days"] == 4

    # Chained third deadline: Dec 3 + 4 business days -> Dec 9 (10 days remaining -> UPCOMING)
    assert by_id["FED-IDR-FILING-WINDOW"]["due_date"] == "2026-12-09"
    assert by_id["FED-IDR-FILING-WINDOW"]["status"] == "UPCOMING"
    assert by_id["FED-IDR-FILING-WINDOW"]["remaining_days"] == 10

    # Alternative TX rule is NOT_APPLICABLE for FEDERAL_IDR
    assert by_id["TX-STATE-FILING"]["status"] == "NOT_APPLICABLE"

    assert result["status"] == "NEEDS_ATTENTION"
    assert result["review_required"] is True
    assert len(result["completed_deadlines"]) == 1
    assert len(result["upcoming_deadlines"]) == 2
    assert len(result["overdue_deadlines"]) == 0


def test_py08_overdue_detection_and_alerts():
    result = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(receivedDate="2026-10-01"),
        eligibility_pathway_result=_elig_federal(),
        deadline_input={"as_of": "2026-10-25", "open_negotiation_initiated_at": "2026-10-05"},
        deadline_rules=_configured_deadline_rules(),
    )
    assert result["status"] == "OVERDUE"
    assert result["review_required"] is True
    assert len(result["overdue_deadlines"]) == 1
    overdue = result["overdue_deadlines"][0]
    assert overdue["deadline_id"] == "FED-OPEN-NEG-WINDOW"
    assert overdue["overdue_days"] > 0
    assert any(f["code"] == "DEADLINE_OVERDUE" for f in result["compliance_findings"])


def test_py08_alternative_pathway_ineligible_and_py07_indeterminate():
    # Alternative pathway applies TX rule and marks Federal IDR rules NOT_APPLICABLE
    tx_res = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(receivedDate="2026-11-01"),
        eligibility_pathway_result={
            "agent_id": "PY-07",
            "status": "ALTERNATIVE_PATHWAY",
            "federal_idr_eligibility": "INELIGIBLE",
            "selected_pathway": "TX_BENCHMARK_IDR",
        },
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_configured_deadline_rules(),
    )
    assert tx_res["status"] == "COMPLETED"
    tx_by_id = {d["deadline_id"]: d for d in tx_res["deadlines"]}
    assert tx_by_id["TX-STATE-FILING"]["status"] == "UPCOMING"
    assert tx_by_id["TX-STATE-FILING"]["due_date"] == "2026-11-21"
    assert tx_by_id["FED-OPEN-NEG-WINDOW"]["status"] == "NOT_APPLICABLE"

    # Ineligible dispute skips Federal IDR rules cleanly without fabricating deadlines
    inelig_res = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_pathway_result={
            "agent_id": "PY-07",
            "status": "INELIGIBLE",
            "federal_idr_eligibility": "INELIGIBLE",
            "selected_pathway": "NOT_ELIGIBLE_FOR_IDR",
        },
        deadline_rules=_configured_deadline_rules(),
    )
    assert inelig_res["status"] == "COMPLETED"
    assert all(d["status"] == "NOT_APPLICABLE" for d in inelig_res["deadlines"])

    # PY-07 UNABLE_TO_DETERMINE pauses pathway calculation and avoids unsupported Federal IDR deadlines
    indet_res = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_pathway_result={
            "agent_id": "PY-07",
            "status": "UNABLE_TO_DETERMINE",
            "federal_idr_eligibility": "INDETERMINATE",
            "selected_pathway": "INDETERMINATE",
        },
        deadline_rules=_configured_deadline_rules(),
    )
    assert indet_res["status"] == "UNABLE_TO_CALCULATE"
    assert indet_res["deadlines"] == []
    assert indet_res["review_required"] is True

    # PY-07 NEEDS_REVIEW yields NEEDS_REVIEW
    review_res = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_pathway_result={
            "agent_id": "PY-07",
            "status": "NEEDS_REVIEW",
            "federal_idr_eligibility": "PENDING_REVIEW",
            "selected_pathway": "REVIEW_REQUIRED",
        },
        deadline_rules=_configured_deadline_rules(),
    )
    assert review_res["status"] == "NEEDS_REVIEW"
    assert review_res["review_required"] is True


def test_py08_missing_rules_missing_trigger_dates_and_rule_effective_date(monkeypatch):
    monkeypatch.delenv("PREIDR_DEADLINE_RULES_JSON", raising=False)
    no_rules = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(),
        eligibility_pathway_result=_elig_federal(),
    )
    assert no_rules["status"] == "UNABLE_TO_CALCULATE"
    assert no_rules["metadata"]["rule_provenance"] == "NOT_CONFIGURED"

    # Missing open_negotiation_initiated_at trigger date marks open negotiation close UNABLE_TO_CALCULATE
    missing_trigger = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(receivedDate="2026-11-01"),
        eligibility_pathway_result=_elig_federal(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_configured_deadline_rules(),
    )
    assert missing_trigger["status"] == "UNABLE_TO_CALCULATE"
    by_id = {d["deadline_id"]: d for d in missing_trigger["deadlines"]}
    assert by_id["FED-OPEN-NEG-WINDOW"]["status"] == "UPCOMING"
    assert by_id["FED-OPEN-NEG-END"]["status"] == "UNABLE_TO_CALCULATE"
    assert by_id["FED-IDR-FILING-WINDOW"]["status"] == "UNABLE_TO_CALCULATE"

    # Rule whose effective_date is after trigger_date is NOT_APPLICABLE
    future_effective = _configured_deadline_rules(
        rules=[
            {
                "rule_id": "FUTURE-RULE",
                "deadline_name": "Future Compliance Rule",
                "stage": "INTERNAL_COMPLIANCE",
                "pathways": ["FEDERAL_IDR"],
                "trigger_event": "DISPUTE_RECEIVED",
                "trigger_field": "received_date",
                "calculation_method": "CALENDAR_DAYS",
                "offset_days": 15,
                "effective_date": "2027-01-01",
                "rule_version": "2027.0",
                "authoritative_source": "Future Rule",
            }
        ]
    )
    monkeypatch.setenv("PREIDR_DEADLINE_RULES_JSON", json.dumps(future_effective))
    eff_res = deadline_compliance_agent.evaluate(
        dispute=_base_dispute(receivedDate="2026-11-01"),
        eligibility_pathway_result=_elig_federal(),
        deadline_input={"as_of": "2026-11-05"},
    )
    assert eff_res["deadlines"][0]["status"] == "NOT_APPLICABLE"


def test_py08_langgraph_recovery_and_crm_handoff():
    direct = deadline_compliance_graph.invoke(
        {
            "dispute": _base_dispute(receivedDate="2026-11-02"),
            "eligibility_pathway_result": _elig_federal(),
            "deadline_input": {
                "as_of": "2026-11-05",
                "open_negotiation_initiated_at": "2026-11-03",
            },
            "deadline_rules": _configured_deadline_rules(),
        }
    )
    dl_out = direct["deadline_compliance_result"]
    assert dl_out["status"] == "COMPLETED"

    state = {
        "workflow_id": "wf-recover-py08",
        "organization_id": str(TENANT_A),
        "dispute": _base_dispute(),
        "document_result": {"document_type": "EOB", "status": "FIELDS_EXTRACTED", "review_required": False},
        "reconciliation_result": {"status": "RECONCILED", "review_required": False, "comparisons": {}, "summary": {}},
        "validation_result": {"status": "VALID", "is_valid": True, "review_required": False, "summary": {}, "issues": []},
        "qpa_validation_result": {"agent_id": "PY-05", "status": "VALIDATED", "review_required": False},
        "payment_validation_result": {"agent_id": "PY-06", "status": "PASSED", "review_required": False},
        "eligibility_pathway_result": _elig_federal(),
        "deadline_compliance_result": dl_out,
        "agent_status": {
            "PY-01": "COMPLETED",
            "PY-02": "COMPLETED",
            "PY-03": "COMPLETED",
            "PY-04": "COMPLETED",
            "PY-05": "COMPLETED",
            "PY-06": "COMPLETED",
            "PY-07": "COMPLETED",
            "PY-08": "COMPLETED",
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
        patch.object(workflow, "run_py08", side_effect=AssertionError("PY-08 must not rerun")),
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
    assert resumed["agent_status"]["PY-08"] == "COMPLETED"

    assert "PY-08" in PAYER_PREIDR_AGENT_IDS
    handoff = build_handoff_payload(
        handoff_id=str(uuid4()),
        dispute=_base_dispute(),
        organization_id=str(TENANT_A),
        payer_name="Alpha Health Plan",
        source_event="WORKFLOW_FINALIZE",
        workflow_execution_id=str(uuid4()),
        workflow_state={"dispute": _base_dispute(), "deadline_compliance_result": dl_out},
        agent_status={agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS},
        workflow_status="COMPLETED",
    )
    assert handoff.outputs.py08_deadline_compliance["status"] == "COMPLETED"
    by_id = {entry.agent_id: entry for entry in handoff.agent_catalog}
    assert by_id["PY-08"].implemented is True
    assert by_id["PY-08"].available is True
    assert by_id["PY-11"].implemented is True
    assert by_id["PY-16"].implemented is True


def test_py08_api_endpoint_and_rbac():
    app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
        issuer="https://test.example",
        subject="auditor-1",
        organization_id=TENANT_A,
        role=Role.READ_ONLY_AUDITOR,
    )
    try:
        forbidden = TestClient(app).post(
            "/api/payer-preidr/deadlines/run",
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
            "/api/payer-preidr/deadlines/run",
            json={
                "dispute": _base_dispute(receivedDate="2026-11-02"),
                "eligibility_pathway_result": _elig_federal(),
                "deadline_input": {
                    "as_of": "2026-11-05",
                    "open_negotiation_initiated_at": "2026-11-03",
                },
                "deadline_rules": _configured_deadline_rules(),
            },
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["success"] is True
        assert body["data"]["agent_id"] == "PY-08"
        assert body["data"]["status"] == "COMPLETED"
        assert len(body["data"]["deadlines"]) == 4
    finally:
        app.dependency_overrides.pop(get_current_actor, None)
