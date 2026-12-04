"""Phase 2 end-to-end verification suite for the 16-agent Payer Pre-IDR workflow."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
import json
from unittest.mock import patch
from uuid import uuid4

import pytest

from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.agent_registry import (
    PAYER_PREIDR_AGENT_IDS,
    PAYER_PREIDR_NODE_BY_AGENT,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow
from backend.app.modules.payer_preidr.services import upstream_adapter_service


@pytest.fixture(autouse=True)
def _mock_ai_for_legacy_phase2(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


TENANT_A = "00000000-0000-0000-0000-0000000000a1"


def _synthetic_eob(
    claim_id: str,
    *,
    billed: str = "1500.00",
    allowed: str = "1200.00",
    paid: str = "1200.00",
    service_date: str = "2026-10-15",
    member: str = "MEM-P2-1",
    npi: str = "1234567893",
) -> bytes:
    return (
        "EXPLANATION OF BENEFITS (EOB)\n"
        f"Claim Number: {claim_id}\n"
        f"Member ID: {member}\n"
        f"Provider NPI: {npi}\n"
        f"Date of Service: {service_date}\n"
        f"Billed Amount: {billed}\n"
        f"Allowed Amount: {allowed}\n"
        f"Paid Amount: {paid}\n"
        "Diagnosis Code: J18.9\n"
        "CPT Code: 99213\n"
    ).encode("utf-8")


def _base_intake(claim_id: str, **overrides) -> dict:
    payload = {
        "claimId": claim_id,
        "provider": "Phase2 Clinic",
        "member": "MEM-P2-1",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-15",
        "assignedUser": "phase2-reviewer",
        "amount": "300.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1200.00",
        "adjustments": "300.00",
        "memberResponsibility": "0.00",
        "reason": "Provider disputes allowed amount.",
        "claimType": "PROFESSIONAL",
        "diagnosisCodes": ["J18.9"],
    }
    payload.update(overrides)
    return payload


def _synthetic_py05_qpa_valid() -> dict:
    return {
        "supplied_qpa": "1200.00",
        "plan_id": "PLAN-SYNTH-P2",
        "procedure_codes": ["99213"],
        "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
        "calculation_inputs": {
            "median_contracted_rate_2019": "1000.00",
            "cpi_u_index_factor": "1.20",
        },
    }


def _synthetic_py07_rules() -> dict:
    return {
        "ruleset_id": "SYNTHETIC-PY07-P2",
        "ruleset_version": "2026.1-synthetic",
        "effective_date": "2026-01-01",
        "provenance": "CONFIGURED",
        "source_description": "Synthetic test eligibility rules (not production legal rules)",
        "federal_idr": {
            "rule_id": "SYNTH-FED-IDR-2026",
            "rule_version": "2026.1-synthetic",
            "effective_date": "2022-01-01",
            "authoritative_source": "Synthetic Test Federal IDR Criteria",
            "eligible_dispute_types": ["OUT_OF_NETWORK_PAYMENT", "QPA_DISPUTE"],
            "eligible_plan_types": ["ERISA_SELF_FUNDED"],
            "excluded_plan_types": ["MEDICARE", "MEDICAID"],
            "min_service_date": "2022-01-01",
        },
        "alternative_pathways": [
            {
                "pathway_id": "STATE_IDR",
                "pathway_name": "Synthetic State IDR Pathway",
                "jurisdictions": ["TX", "NY"],
                "plan_types": ["FULLY_INSURED"],
                "dispute_types": ["OUT_OF_NETWORK_PAYMENT", "QPA_DISPUTE"],
                "min_service_date": "2022-01-01",
                "rule_reference": "SYNTH-STATE-IDR-2026",
            }
        ],
    }


def _synthetic_py08_rules(offset_days: int = 20, due_soon_days: int = 5) -> dict:
    return {
        "ruleset_id": "SYNTHETIC-PY08-P2",
        "ruleset_version": "2026.1-synthetic",
        "effective_date": "2026-01-01",
        "provenance": "CONFIGURED",
        "source_description": "Synthetic test deadline rules",
        "timezone": "UTC",
        "holidays": [],
        "weekend_days": [5, 6],
        "default_due_soon_days": due_soon_days,
        "rules": [
            {
                "rule_id": "SYNTH-OPEN-NEG",
                "deadline_name": "Synthetic Open Negotiation Deadline",
                "stage": "OPEN_NEGOTIATION",
                "pathways": ["FEDERAL_IDR"],
                "trigger_event": "DISPUTE_RECEIVED",
                "trigger_field": "received_date",
                "calculation_method": "CALENDAR_DAYS",
                "offset_days": offset_days,
                "due_soon_threshold_days": due_soon_days,
                "effective_date": "2026-01-01",
                "rule_version": "2026.1-synthetic",
                "authoritative_source": "Synthetic Test Deadline Policy",
            }
        ],
    }


def _synthetic_py11_config(
    min_line_count: int = 1,
    review: bool = False,
    criteria: list[dict] | None = None,
) -> dict:
    return {
        "ruleset_version": "py11-synthetic-p2-v1",
        "allow_test_fixtures": True,
        "rules": [
            {
                "rule_id": "SYNTH-BATCH-RULE",
                "name": "Synthetic test batching policy",
                "rule_version": "synthetic-1",
                "approval_status": "approved",
                "enabled": True,
                "fixture_only": True,
                "source_reference": "test-fixture://py11-synthetic",
                "source_pinpoint": "synthetic-test-only",
                "effective_from": "2022-01-01",
                "applicability_date_basis": "assessment_date",
                "grouping_criteria": criteria or [
                    {"field": "provider_id", "mode": "must_match"},
                    {"field": "service_code", "mode": "must_match"},
                ],
                "min_line_count": min_line_count,
                "max_line_count": 50,
                "human_review_required": review,
            }
        ],
    }


def _synthetic_py12_scenarios(settle_amt: str = "180.00", award_amt: str = "290.00") -> list[dict]:
    return [
        {
            "scenario_id": "synth-settle-1",
            "scenario_type": "settlement",
            "proposed_settlement_amount": settle_amt,
            "administrative_fee": "10.00",
            "idre_fee": "0.00",
            "operating_cost": "15.00",
            "legal_cost": "0.00",
            "timing_cost": "5.00",
            "currency": "USD",
            "source_references": ["synthetic-fixture://py12-settlement"],
        },
        {
            "scenario_id": "synth-idr-1",
            "scenario_type": "idr",
            "potential_award_amount": award_amt,
            "administrative_fee": "50.00",
            "idre_fee": "250.00",
            "operating_cost": "40.00",
            "legal_cost": "75.00",
            "timing_cost": "25.00",
            "currency": "USD",
            "source_references": ["synthetic-fixture://py12-idr"],
        },
    ]


def _synthetic_py13_config(
    *,
    financial_medium: str = "500.00",
    financial_high: str = "5000.00",
) -> dict:
    dims = [
        "deadline_urgency",
        "financial_exposure",
        "eligibility_pathway_risk",
        "qpa_validation_risk",
        "evidence_completeness",
        "batching_grouping_issues",
        "operational_risk",
        "dispute_age_workflow_delay",
        "data_uncertainty_conflicts",
    ]
    scores = {d: {"unknown": 20, "known_unclassified": 20, "conflict": 70} for d in dims}
    scores.update({
        "deadline_urgency": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "overdue": 95, "due": 85, "approaching": 65, "on_track": 10, "risk_flag": 70},
        "financial_exposure": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "high": 95, "medium": 60, "low": 10},
        "eligibility_pathway_risk": {"unknown": 35, "known_unclassified": 20, "conflict": 70, "pass": 10, "fail": 70},
        "qpa_validation_risk": {"unknown": 30, "known_unclassified": 20, "conflict": 75, "pass": 10, "fail": 70},
        "evidence_completeness": {"unknown": 30, "known_unclassified": 20, "conflict": 75, "incomplete": 85, "complete": 10},
        "batching_grouping_issues": {"unknown": 25, "known_unclassified": 20, "conflict": 75, "duplicate": 85, "review": 45, "clear": 10},
        "operational_risk": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "escalation_indicated": 85, "manual_review": 50, "pending_tasks": 40, "workflow_active": 10},
        "dispute_age_workflow_delay": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "high": 80, "medium": 50, "low": 10},
        "data_uncertainty_conflicts": {"unknown": 20, "known_unclassified": 20, "conflict": 80, "clear": 10},
    })
    return {
        "ruleset_version": "py13-synthetic-p2-v1",
        "allow_test_fixtures": True,
        "rules": [
            {
                "rule_id": "SYNTH-TRIAGE-RULE",
                "rule_version": "synthetic-1",
                "name": "Synthetic test triage matrix",
                "approval_status": "approved",
                "enabled": True,
                "fixture_only": True,
                "source_reference": "test-fixture://py13-synthetic",
                "effective_from": "2022-01-01",
                "weights": {
                    **{d: "1" for d in dims},
                    "deadline_urgency": "4",
                    "financial_exposure": "4",
                },
                "category_scores": scores,
                "priority_thresholds": {"CRITICAL": 75, "HIGH": 50, "MEDIUM": 25, "LOW": 0},
                "financial_currency": "USD",
                "financial_amount_basis": "remaining_disputed_amount",
                "financial_medium_threshold": financial_medium,
                "financial_high_threshold": financial_high,
                "age_medium_days": 30,
                "age_high_days": 60,
            }
        ],
    }


def _synthetic_py15_config(*, review_required: bool = True) -> dict:
    return {
        "ruleset_version": "py15-synthetic-p2-v1",
        "allow_test_fixtures": True,
        "negotiation_rules": [
            {
                "rule_id": "SYNTH-NEG-STRATEGY",
                "name": "Synthetic test negotiation rule",
                "rule_version": "synthetic-1",
                "strategy": "NEGOTIATE",
                "enabled": True,
                "approval_status": "approved",
                "fixture_only": True,
                "source_reference": "test-fixture://py15-synthetic-strategy",
                "rationale": "Synthetic test negotiation policy matched.",
                "next_action": "Submit recommended initial offer for human authorization.",
                "human_review_required": review_required,
                "required_contexts": ["PY-07", "PY-08", "PY-12"],
                "conditions": [
                    {"field": "py07_status", "any_of": ["PASS", "FAIL", "UNKNOWN"]},
                    {"field": "py12_status", "any_of": ["PASS", "NEEDS_REVIEW", "UNKNOWN"]},
                ],
            }
        ],
        "offer_range_rules": [
            {
                "rule_id": "SYNTH-OFFER-RANGE",
                "name": "Synthetic test offer band",
                "rule_version": "synthetic-1",
                "enabled": True,
                "approval_status": "approved",
                "fixture_only": True,
                "source_reference": "test-fixture://py15-synthetic-offer",
                "minimum_offer": "120.00",
                "maximum_offer": "280.00",
                "recommended_initial_offer": "180.00",
                "currency": "USD",
                "exposure_basis": "remaining_disputed_amount",
                "required_eligibility_statuses": ["PASS"],
                "required_deadline_statuses": ["ON_TRACK"],
                "financial_authority": {
                    "authority_id": "SYNTH-AUTH-1",
                    "authority_reference": "synthetic-authority://py15",
                    "approval_status": "approved",
                    "approved_by": "synthetic-finance-owner",
                    "approved_at": "2026-01-01T00:00:00+00:00",
                    "effective_from": "2026-01-01",
                    "maximum_offer_amount": "250.00",
                    "maximum_concession_amount": "70.00",
                    "currency": "USD",
                },
            }
        ],
    }


def _synthetic_py16_config(
    *,
    require_negotiation: bool = False,
    required_dimensions: list[str] | None = None,
) -> dict:
    dims = list(
        required_dimensions
        or ["qpa", "eligibility", "deadline", "batching", "financial", "triage", "negotiation", "evidence", "approval"]
    )
    # Legacy scenario subsets cannot waive canonical readiness dimensions.
    dims = list(dict.fromkeys(dims + ["qpa", "eligibility", "deadline", "batching",
        "financial", "triage", "negotiation", "evidence", "approval"]))
    if require_negotiation and "negotiation" not in dims:
        dims.append("negotiation")
    return {
        "ruleset_version": "py16-synthetic-p2-v1",
        "allow_test_fixtures": True,
        "rules": [
            {
                "rule_id": "SYNTH-IDR-READINESS",
                "rule_version": "synthetic-1",
                "source_reference": "test-fixture://py16-synthetic",
                "enabled": True,
                "approval_status": "approved",
                "fixture_only": True,
                "required_dimensions": dims,
                "critical_blocker_dimensions": ["eligibility", "deadline", "qpa", "evidence"],
                "required_approval_ids": ["human-review-lifecycle"],
            }
        ],
    }


@contextmanager
def _stub_db_for_unit_workflow(
    historical_matches: list[dict] | None = None,
    *,
    inprocess_py02: bool = True,
):
    saved_disputes: dict[str, dict] = {}

    def _save_dispute(dispute, organization_id=None, workflow_execution_id=None):
        saved_disputes[dispute["id"]] = dict(dispute)

    def _find_historical(dispute_id, organization_id):
        return list(historical_matches or [])

    async def _inline_py02(filename: str, content: bytes):
        return workflow._process_document(filename, content)

    patches = [
        patch.object(workflow, "_find_existing_with_retry", return_value=[]),
        patch.object(workflow.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
        patch.object(workflow.dispute_repository, "save_dispute", side_effect=_save_dispute),
        patch.object(workflow.dispute_repository, "find_historical_disputes", side_effect=_find_historical),
    ]
    if inprocess_py02:
        patches.append(patch.object(workflow, "_analyze_document_isolated", side_effect=_inline_py02))

    with patches[0], patches[1], patches[2], patches[3]:
        if len(patches) == 5:
            with patches[4]:
                yield saved_disputes
        else:
            yield saved_disputes


def _full_state(
    claim_id: str,
    *,
    eob_bytes: bytes | None = None,
    filename: str = "matching_eob.txt",
    intake_overrides: dict | None = None,
    historical_matches: list[dict] | None = None,
    **extra,
) -> tuple[dict, list[dict]]:
    dispute_intake = _base_intake(claim_id, **(intake_overrides or {}))
    state = {
        "workflow_id": f"wf-p2-{uuid4().hex[:8]}",
        "organization_id": TENANT_A,
        "intake_payload": dispute_intake,
        "filename": filename,
        "content": eob_bytes if eob_bytes is not None else _synthetic_eob(claim_id),
        "agent_status": {agent: "PENDING" for agent in PAYER_PREIDR_AGENT_IDS},
        "errors": [],
        **extra,
    }
    return state, (historical_matches or [])


def test_dependency_order_and_all_16_agents_execute_safely():
    assert PAYER_PREIDR_AGENT_IDS == tuple(f"PY-{i:02d}" for i in range(1, 17))
    assert set(PAYER_PREIDR_NODE_BY_AGENT) == set(PAYER_PREIDR_AGENT_IDS)

    claim_id = f"CLM-DEP-{uuid4().hex[:6]}"
    state, matches = _full_state(
        claim_id,
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "PLAN-SYNTH-P2", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_synthetic_py08_rules(),
        batching_input={"line_items": [{"line_item_id": "L1", "provider_id": {"value": "Phase2 Clinic", "availability": "available"}, "service_code": {"value": "99213", "availability": "available"}, "service_date": {"value": "2026-10-15", "availability": "available"}, "claim_reference": {"value": claim_id, "availability": "available"}}]},
        batching_config=_synthetic_py11_config(),
        financial_input={"scenarios": _synthetic_py12_scenarios()},
        triage_config=_synthetic_py13_config(),
        negotiation_config=_synthetic_py15_config(),
        readiness_config=_synthetic_py16_config(),
    )
    with _stub_db_for_unit_workflow(matches, inprocess_py02=False):
        res = asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))

    assert res["workflow_status"] == "COMPLETED"
    for agent_id in PAYER_PREIDR_AGENT_IDS:
        assert res["agent_status"][agent_id] == "COMPLETED", f"{agent_id} did not complete"

    # Verify upstream -> downstream data propagation
    assert res["reconciliation_result"]["status"] == "RECONCILED"  # PY-03
    assert res["validation_result"]["status"] == "VALID"  # PY-04
    assert res["qpa_validation_result"]["status"] == "VALIDATED"  # PY-05
    assert res["payment_validation_result"]["status"] == "PASSED"  # PY-06
    assert res["eligibility_pathway_result"]["selected_pathway"] == "FEDERAL_IDR"  # PY-07
    assert res["deadline_compliance_result"]["status"] == "COMPLETED"  # PY-08
    assert res["evidence_readiness_result"]["readiness_status"] == "READY"  # PY-09
    assert res["communication_quality_result"]["communication_status"] == "NO_DRAFT"  # PY-10
    assert res["batching_result"]["overall_status"] == "PASS"  # PY-11
    assert res["financial_exposure_result"]["status"] == "PASS"  # PY-12
    assert len(res["financial_exposure_result"]["scenarios"]) == 2
    assert res["dispute_triage_result"]["priority_status"] == "CONFIGURED"  # PY-13
    assert res["similar_dispute_result"]["status"] == "INSUFFICIENT_DATA"  # PY-14
    assert res["negotiation_strategy_result"]["offer_range"]["minimum"] == "120.00"  # PY-15
    assert res["negotiation_strategy_result"]["offer_range"]["maximum"] == "250.00"
    assert res["negotiation_strategy_result"]["offer_range"]["authorized_maximum_amount"] == "250.00"
    assert res["negotiation_strategy_result"]["initial_offer_recommendation"]["recommended_amount"] == "180.00"
    assert res["negotiation_strategy_result"]["execution_authorized"] is False
    assert res["idr_readiness_result"]["is_submission_authorization"] is False  # PY-16

    handoff = build_handoff_payload(
        handoff_id=str(uuid4()),
        dispute=res["dispute"],
        organization_id=TENANT_A,
        payer_name="Alpha Health",
        source_event="WORKFLOW_FINALIZE",
        workflow_execution_id=res["workflow_id"],
        workflow_state=res,
        agent_status=res["agent_status"],
        workflow_status=res["workflow_status"],
    )
    assert handoff.provenance.unimplemented_agent_ids == []
    assert handoff.outputs.py11_batching is not None
    assert handoff.outputs.py15_negotiation_strategy is not None
    assert handoff.outputs.py16_idr_readiness is not None


def test_missing_rule_config_yields_safe_unconfigured_human_review(monkeypatch):
    for var in (
        "PREIDR_PY11_CONFIG_JSON",
        "PREIDR_PY12_CONFIG_JSON",
        "PREIDR_PY13_CONFIG_JSON",
        "PREIDR_PY15_CONFIG_JSON",
        "PREIDR_PY16_CONFIG_JSON",
    ):
        monkeypatch.delenv(var, raising=False)

    claim_id = f"CLM-NOCFG-{uuid4().hex[:6]}"
    state, _ = _full_state(claim_id)
    with _stub_db_for_unit_workflow([]):
        res = asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))

    assert res["workflow_status"] == "COMPLETED"
    assert res["qpa_validation_result"]["status"] == "UNABLE_TO_VALIDATE"
    assert res["qpa_validation_result"]["review_required"] is True
    assert res["eligibility_pathway_result"]["status"] == "UNABLE_TO_DETERMINE"
    assert res["eligibility_pathway_result"]["review_required"] is True
    assert res["batching_result"]["overall_status"] == "UNKNOWN"
    assert res["batching_result"]["human_review_required"] is True
    assert res["dispute_triage_result"]["priority_status"] == "UNCONFIGURED"
    assert res["dispute_triage_result"]["priority"] is None
    assert res["dispute_triage_result"]["human_review_required"] is True
    assert res["negotiation_strategy_result"]["recommendation_status"] == "NO_RECOMMENDATION"
    assert res["negotiation_strategy_result"]["offer_range"]["status"] == "NOT_CONFIGURED"
    assert res["negotiation_strategy_result"]["human_review_required"] is True
    assert res["idr_readiness_result"]["overall_status"] == "UNKNOWN"
    assert res["idr_readiness_result"]["is_submission_authorization"] is False


def test_env_json_configuration_loading(monkeypatch):
    monkeypatch.setenv(
        "PREIDR_PY11_CONFIG_JSON",
        json.dumps(_synthetic_py11_config(criteria=[{"field": "provider_id", "mode": "must_match"}, {"field": "claim_reference", "mode": "must_match"}])),
    )
    monkeypatch.setenv("PREIDR_PY13_CONFIG_JSON", json.dumps(_synthetic_py13_config()))
    monkeypatch.setenv("PREIDR_PY15_CONFIG_JSON", json.dumps(_synthetic_py15_config()))
    monkeypatch.setenv("PREIDR_PY16_CONFIG_JSON", json.dumps(_synthetic_py16_config()))

    dispute_id = "PD-ENV-CFG"
    base_state = {
        "workflow_id": "wf-env-cfg",
        "organization_id": TENANT_A,
        "dispute": _base_intake("CLM-ENV-1", id=dispute_id),
        "qpa_validation_result": {"agent_id": "PY-05", "status": "VALIDATED", "validated_qpa": "1200.00", "review_required": False},
        "eligibility_pathway_result": {"agent_id": "PY-07", "status": "ELIGIBLE", "selected_pathway": "FEDERAL_IDR", "federal_idr_eligibility": "ELIGIBLE", "review_required": False},
        "deadline_compliance_result": {"agent_id": "PY-08", "status": "COMPLETED", "deadlines": [{"status": "UPCOMING", "explanation": "Env test"}], "review_required": False},
        "evidence_readiness_result": {"readiness_status": "READY", "available_evidence": [{"document_type": "EOB", "filename": "eob.txt"}], "missing_evidence": []},
        "review_lifecycle": {"human_approved": True, "decided_by": "rev-1", "decided_at": "2026-11-05T10:00:00+00:00"},
    }
    py11 = upstream_adapter_service.run_py11_for_workflow(base_state)
    py12 = upstream_adapter_service.run_py12_for_workflow({**base_state, "batching_result": py11})
    py13 = upstream_adapter_service.run_py13_for_workflow({**base_state, "batching_result": py11, "financial_exposure_result": py12})
    py15 = upstream_adapter_service.run_py15_for_workflow({**base_state, "batching_result": py11, "financial_exposure_result": py12, "dispute_triage_result": py13})
    py16 = upstream_adapter_service.run_py16_for_workflow({
        **base_state,
        "batching_result": py11,
        "financial_exposure_result": py12,
        "dispute_triage_result": py13,
        "negotiation_strategy_result": py15,
    })
    assert py11["overall_status"] == "PASS"
    assert py13["priority_status"] == "CONFIGURED"
    assert py15["strategy"] == "NEGOTIATE"
    # Missing deadline detail and unverified evidence cannot become readiness.
    assert py16["overall_status"] == "UNKNOWN"
    assert py16["blockers"] == []


def test_scenarios_1_2_3_eligibility_pathways():
    # Scenario 1: Federal IDR eligible
    s1, _ = _full_state(
        "CLM-SCEN-1",
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P1", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_synthetic_py08_rules(),
    )
    # Scenario 2: Ineligible (excluded MEDICARE)
    s2, _ = _full_state(
        "CLM-SCEN-2",
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P2", "plan_type": "MEDICARE", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
    )
    # Scenario 3: Alternative pathway (STATE_IDR)
    s3, _ = _full_state(
        "CLM-SCEN-3",
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P3", "plan_type": "FULLY_INSURED", "state": "TX", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
    )
    with _stub_db_for_unit_workflow([]):
        r1 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s1))
        r2 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s2))
        r3 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s3))

    assert r1["eligibility_pathway_result"]["status"] == "ELIGIBLE"
    assert r1["eligibility_pathway_result"]["selected_pathway"] == "FEDERAL_IDR"
    assert r2["eligibility_pathway_result"]["status"] == "INELIGIBLE"
    assert r2["eligibility_pathway_result"]["federal_idr_eligibility"] == "INELIGIBLE"
    assert r3["eligibility_pathway_result"]["status"] == "ALTERNATIVE_PATHWAY"
    assert r3["eligibility_pathway_result"]["selected_pathway"] == "STATE_IDR"


def test_scenarios_4_5_6_7_documents_discrepancies_qpa_and_deadlines():
    # Scenario 4: Missing/incomplete document
    incomplete_eob = b"EXPLANATION OF BENEFITS\nNotes: partial summary without monetary values.\n"
    s4, _ = _full_state("CLM-SCEN-4", eob_bytes=incomplete_eob, filename="partial_eob.txt")

    # Scenario 5: Claim / payment discrepancy (paid in EOB != allowed/paid in intake)
    mismatch_eob = _synthetic_eob("CLM-SCEN-5", billed="1500.00", allowed="1100.00", paid="800.00")
    s5, _ = _full_state("CLM-SCEN-5", eob_bytes=mismatch_eob)

    # Scenario 6: QPA requiring review (supplied QPA 1400 != indexed 1200)
    s6, _ = _full_state(
        "CLM-SCEN-6",
        qpa_input={**_synthetic_py05_qpa_valid(), "supplied_qpa": "1400.00"},
    )

    # Scenario 7a: Upcoming / due soon deadline vs 7b: Overdue deadline
    common = dict(
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P7", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        triage_config=_synthetic_py13_config(),
    )
    s7_upcoming, _ = _full_state(
        "CLM-SCEN-7A",
        deadline_input={"as_of": "2026-11-18"},
        deadline_rules=_synthetic_py08_rules(offset_days=20, due_soon_days=5),
        **common,
    )
    s7_overdue, _ = _full_state(
        "CLM-SCEN-7B",
        deadline_input={"as_of": "2026-11-30"},
        deadline_rules=_synthetic_py08_rules(offset_days=20, due_soon_days=5),
        **common,
    )

    with _stub_db_for_unit_workflow([]):
        r4 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s4))
        r5 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s5))
        r6 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s6))
        r7a = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s7_upcoming))
        r7b = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s7_overdue))

    assert r4["reconciliation_result"]["status"] in ("INSUFFICIENT_DATA", "DISCREPANCIES_FOUND", "DOCUMENT_REVIEW_REQUIRED")
    assert r4["validation_result"]["status"] in ("INCOMPLETE", "REVIEW_REQUIRED", "CONFLICTS_DETECTED")
    assert r5["reconciliation_result"]["status"] == "DISCREPANCIES_FOUND"
    assert r5["payment_validation_result"]["status"] in ("FAILED", "REVIEW_REQUIRED", "INCOMPLETE")
    assert r6["qpa_validation_result"]["status"] in ("FLAGGED", "NEEDS_REVIEW")
    assert r6["qpa_validation_result"]["review_required"] is True
    assert r7a["deadline_compliance_result"]["status"] == "NEEDS_ATTENTION"
    assert r7b["deadline_compliance_result"]["status"] == "OVERDUE"
    assert float(r7b["dispute_triage_result"]["overall_score"]) > float(r7a["dispute_triage_result"]["overall_score"])


def test_scenarios_8_9_10_11_batching_exposure_triage_and_similarity():
    # Scenario 8: Eligible batching vs Ineligible batching (different providers with must_match provider_id)
    batch_pass = {
        "line_items": [
            {"line_item_id": "L1", "provider_id": {"value": "PROV-1", "availability": "available"}, "service_code": {"value": "99213", "availability": "available"}, "service_date": {"value": "2026-10-15", "availability": "available"}, "claim_reference": {"value": "CLM-SCEN-8A-1", "availability": "available"}},
            {"line_item_id": "L2", "provider_id": {"value": "PROV-1", "availability": "available"}, "service_code": {"value": "99213", "availability": "available"}, "service_date": {"value": "2026-10-16", "availability": "available"}, "claim_reference": {"value": "CLM-SCEN-8A-2", "availability": "available"}},
        ]
    }
    batch_fail = {
        "line_items": [
            {"line_item_id": "L1", "provider_id": {"value": "PROV-1", "availability": "available"}, "service_code": {"value": "99213", "availability": "available"}, "service_date": {"value": "2026-10-15", "availability": "available"}, "claim_reference": {"value": "CLM-SCEN-8B", "availability": "available"}},
            {"line_item_id": "L2", "provider_id": {"value": "PROV-2", "availability": "available"}, "service_code": {"value": "99214", "availability": "available"}, "service_date": {"value": "2026-10-15", "availability": "available"}, "claim_reference": {"value": "CLM-SCEN-8B", "availability": "available"}},
        ]
    }
    s8_ok, _ = _full_state(
        "CLM-SCEN-8A",
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P8", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_synthetic_py08_rules(),
        batching_input=batch_pass,
        batching_config=_synthetic_py11_config(min_line_count=2),
    )
    s8_bad, _ = _full_state("CLM-SCEN-8B", batching_input=batch_fail, batching_config=_synthetic_py11_config(min_line_count=2))

    # Scenario 9 & 10: Low financial exposure + LOW triage vs High exposure + HIGH/CRITICAL triage
    eob_low = _synthetic_eob("CLM-SCEN-9L", billed="500.00", allowed="400.00", paid="400.00")
    s9_low, _ = _full_state(
        "CLM-SCEN-9L",
        eob_bytes=eob_low,
        intake_overrides={"amount": "100.00", "billedAmount": "500.00", "allowedAmount": "400.00", "paidAmount": "400.00", "adjustments": "100.00"},
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P9", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_synthetic_py08_rules(),
        triage_config=_synthetic_py13_config(financial_medium="500.00", financial_high="5000.00"),
    )
    eob_high = _synthetic_eob("CLM-SCEN-9H", billed="15000.00", allowed="12000.00", paid="2000.00")
    s9_high, _ = _full_state(
        "CLM-SCEN-9H",
        eob_bytes=eob_high,
        intake_overrides={"amount": "10000.00", "billedAmount": "15000.00", "allowedAmount": "12000.00", "paidAmount": "2000.00", "adjustments": "3000.00"},
        deadline_input={"as_of": "2026-11-30"},
        deadline_rules=_synthetic_py08_rules(offset_days=20),
        eligibility_input={"payer": "Alpha", "plan_id": "P9", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        triage_config=_synthetic_py13_config(financial_medium="500.00", financial_high="5000.00"),
    )

    # Scenario 11: Historical disputes present vs absent
    historical = [{
        "id": "PD-HIST-1",
        "claim_id": "CLM-HIST-1",
        "claim_type": "PROFESSIONAL",
        "provider": "Phase2 Clinic",
        "service_date": "2026-10-10",
        "billed_amount": "1500.00",
        "amount": Decimal("300.00"),
        "reason": "Provider disputes allowed amount.",
        "status": "Resolved",
        "current_stage": "Pre-IDR Review",
        "claim": {"diagnosisCodes": ["J18.9"], "procedureCodes": ["99213"]},
    }]
    s11_matches, m11 = _full_state("CLM-SCEN-11M", historical_matches=historical)

    with _stub_db_for_unit_workflow([]):
        r8_ok = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s8_ok))
        r8_bad = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s8_bad))
        r9_low = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s9_low))
        r9_high = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s9_high))
    with _stub_db_for_unit_workflow(m11):
        r11 = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s11_matches))

    assert r8_ok["batching_result"]["overall_status"] == "PASS"
    assert len(r8_ok["batching_result"]["proposed_groups"]) == 1
    assert r8_bad["batching_result"]["overall_status"] == "FAIL"
    assert Decimal(r9_high["financial_exposure_result"]["remaining_disputed_amount"]) > Decimal(r9_low["financial_exposure_result"]["remaining_disputed_amount"])
    assert Decimal(r9_high["dispute_triage_result"]["overall_score"]) > Decimal(r9_low["dispute_triage_result"]["overall_score"])
    assert r9_low["dispute_triage_result"]["priority"] in ("LOW", "MEDIUM")
    assert r9_high["dispute_triage_result"]["priority"] in ("HIGH", "CRITICAL")
    assert r9_low["similar_dispute_result"]["status"] == "INSUFFICIENT_DATA"
    assert r11["similar_dispute_result"]["status"] == "MATCHES_FOUND"
    assert len(r11["similar_dispute_result"]["similar_disputes"]) == 1


def test_scenarios_12_13_14_negotiation_and_idr_readiness_blockers_vs_ready():
    # Scenario 12 + 13: Negotiation review required + IDR readiness BLOCKED (overdue deadline & flagged QPA)
    s_blocked, _ = _full_state(
        "CLM-SCEN-13",
        qpa_input={**_synthetic_py05_qpa_valid(), "supplied_qpa": "1400.00"},
        eligibility_input={"payer": "Alpha", "plan_id": "P13", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-30"},
        deadline_rules=_synthetic_py08_rules(offset_days=20),
        batching_config=_synthetic_py11_config(),
        triage_config=_synthetic_py13_config(),
        negotiation_config=_synthetic_py15_config(review_required=True),
        readiness_config=_synthetic_py16_config(),
    )

    # Scenario 14: CRM approval metadata alone cannot establish trusted readiness.
    s_ready, _ = _full_state(
        "CLM-SCEN-14",
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P14", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_synthetic_py08_rules(offset_days=20),
        batching_input={"line_items": [{"line_item_id": "L1", "provider_id": {"value": "Phase2 Clinic", "availability": "available"}, "service_code": {"value": "99213", "availability": "available"}, "service_date": {"value": "2026-10-15", "availability": "available"}, "claim_reference": {"value": "CLM-SCEN-14", "availability": "available"}}]},
        batching_config=_synthetic_py11_config(),
        financial_input={"scenarios": _synthetic_py12_scenarios()},
        triage_config=_synthetic_py13_config(),
        negotiation_config=_synthetic_py15_config(),
        readiness_config=_synthetic_py16_config(
            required_dimensions=["qpa", "eligibility", "deadline", "batching", "evidence", "approval"]
        ),
        readiness_input={"assessment_timestamp": "2026-12-04T12:00:00+00:00"},
        review_lifecycle={"human_approved": True, "decided_by": "senior-reviewer", "decided_at": "2026-11-05T10:00:00+00:00"},
    )

    with _stub_db_for_unit_workflow([]):
        r_blocked = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s_blocked))
        r_ready = asyncio.run(workflow.preidr_workflow_graph.ainvoke(s_ready))

    assert r_blocked["negotiation_strategy_result"]["human_review_required"] is True
    assert r_blocked["negotiation_strategy_result"]["is_settlement_approved"] is False
    assert r_blocked["idr_readiness_result"]["overall_status"] == "BLOCKED"
    assert len(r_blocked["idr_readiness_result"]["blockers"]) >= 1

    # This November fixture reports ON_TRACK for a due date before its December assessment.
    # Human approval does not override the canonical contradiction check.
    assert r_ready["idr_readiness_result"]["overall_status"] == "BLOCKED"
    assert any(d["dimension"] == "deadline" and d["status"] == "CONFLICT"
        for d in r_ready["idr_readiness_result"]["dimensions"])
    assert r_ready["idr_readiness_result"]["human_review_requirements"]
    assert r_ready["idr_readiness_result"]["is_submission_authorization"] is False


def test_scenario_15_checkpoint_recovery_without_duplicate_agent_execution():
    claim_id = f"CLM-SCEN-15-{uuid4().hex[:6]}"
    state, _ = _full_state(
        claim_id,
        qpa_input=_synthetic_py05_qpa_valid(),
        eligibility_input={"payer": "Alpha", "plan_id": "P15", "plan_type": "ERISA_SELF_FUNDED", "network_status": "OUT_OF_NETWORK"},
        eligibility_rules=_synthetic_py07_rules(),
        deadline_input={"as_of": "2026-11-05"},
        deadline_rules=_synthetic_py08_rules(),
        batching_input={"line_items": [{"line_item_id": "L1", "provider_id": {"value": "Phase2 Clinic", "availability": "available"}, "service_code": {"value": "99213", "availability": "available"}, "service_date": {"value": "2026-10-15", "availability": "available"}, "claim_reference": {"value": claim_id, "availability": "available"}}]},
        batching_config=_synthetic_py11_config(),
        financial_input={"scenarios": _synthetic_py12_scenarios()},
        triage_config=_synthetic_py13_config(),
        negotiation_config=_synthetic_py15_config(),
        readiness_config=_synthetic_py16_config(),
    )

    state["readiness_input"] = {"assessment_timestamp": "2026-12-04T12:00:00+00:00"}
    checkpoints: list[dict] = []

    def _capture_checkpoint(
        execution_id,
        organization_id,
        lease_token,
        stage,
        agent_status,
        errors,
        workflow_state,
        overall_status,
        dispute_id=None,
    ):
        checkpoints.append({
            "stage": stage,
            "overall_status": overall_status,
            "agent_status": deepcopy(agent_status),
            "errors": deepcopy(errors),
            "workflow_state": deepcopy(workflow_state),
            "dispute_id": dispute_id,
        })

    # First run fails cleanly at PY-12, simulating mid-workflow crash/interruption after PY-11 completed.
    with (
        _stub_db_for_unit_workflow([]),
        patch.object(workflow.workflow_repository, "checkpoint", side_effect=_capture_checkpoint),
        patch.object(workflow, "run_py12_for_workflow", side_effect=RuntimeError("Simulated PY-12 outage")),
    ):
        interrupted = asyncio.run(
            workflow.preidr_workflow_graph.ainvoke({**state, "lease_token": "lease-1"})
        )

    assert interrupted["workflow_status"] == "PARTIAL"
    assert interrupted["agent_status"]["PY-11"] == "COMPLETED"
    assert interrupted["agent_status"]["PY-12"] == "FAILED"
    for skipped_agent in ("PY-13", "PY-14", "PY-15", "PY-16"):
        assert interrupted["agent_status"][skipped_agent] == "SKIPPED"

    # Find last durable checkpoint before FINALIZE / right after PY-12 failure and resume.
    py11_cp = next(cp for cp in checkpoints if cp["stage"] == "PY-11")
    resumed_statuses = dict(interrupted["agent_status"])
    for aid in ("PY-12", "PY-13", "PY-14", "PY-15", "PY-16"):
        resumed_statuses[aid] = "PENDING"
    resume_state = {
        **py11_cp["workflow_state"],
        "workflow_id": state["workflow_id"],
        "organization_id": TENANT_A,
        "lease_token": "lease-2",
        "filename": state["filename"],
        "content": state["content"],
        "agent_status": resumed_statuses,
        "errors": [],
    }

    already_completed = [f"PY-{i:02d}" for i in range(1, 12)]
    with (
        _stub_db_for_unit_workflow([]),
        patch.object(workflow.workflow_repository, "checkpoint", side_effect=_capture_checkpoint),
        patch.object(workflow, "run_py01", side_effect=AssertionError("PY-01 must not re-run")),
        patch.object(workflow, "run_py03", side_effect=AssertionError("PY-03 must not re-run")),
        patch.object(workflow, "run_py05", side_effect=AssertionError("PY-05 must not re-run")),
        patch.object(workflow, "run_py08", side_effect=AssertionError("PY-08 must not re-run")),
        patch.object(workflow, "run_py11_for_workflow", side_effect=AssertionError("PY-11 must not re-run")),
    ):
        resumed = asyncio.run(workflow.preidr_workflow_graph.ainvoke(resume_state))

    assert resumed["workflow_status"] == "COMPLETED"
    for aid in PAYER_PREIDR_AGENT_IDS:
        assert resumed["agent_status"][aid] == "COMPLETED"
    for aid in already_completed:
        assert resumed["agent_status"][aid] == "COMPLETED"
    assert resumed["idr_readiness_result"]["overall_status"] == "BLOCKED"
    assert resumed["idr_readiness_result"]["is_submission_authorization"] is False
