"""Phase 5 tests: 10-agent tenant onboarding, authority discipline, and configured simulation scenarios."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.main import app
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow_mod
from backend.app.modules.payer_preidr.graph.preidr_workflow_graph import (
    preidr_workflow_graph,
)
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    CONFIGURABLE_AGENT_IDS,
    extract_crm_case_governance,
    get_configuration_inventory,
    get_rule_template,
    get_synthetic_demo_onboarding_bundle,
    validate_agent_configuration_payload,
)


@pytest.fixture(autouse=True)
def _isolated_ai(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def _demo_config_map() -> dict[str, dict]:
    bundle = get_synthetic_demo_onboarding_bundle()
    return {entry["agent_id"]: entry["payload"] for entry in bundle["entries"]}


def test_synthetic_demo_bundle_json_in_sync_and_strictly_valid():
    bundle = get_synthetic_demo_onboarding_bundle()
    bundle_path = Path("backend/config/rules/synthetic_demo_bundle.json")
    assert bundle_path.exists()
    on_disk = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert on_disk == bundle
    assert bundle["rule_origin"] == "SYNTHETIC_DEMO"
    assert [entry["agent_id"] for entry in bundle["entries"]] == list(CONFIGURABLE_AGENT_IDS)

    for entry in bundle["entries"]:
        assert entry["rule_origin"] == "SYNTHETIC_DEMO"
        assert entry["required_reviewer_role"]
        validated = validate_agent_configuration_payload(
            entry["agent_id"],
            {**entry["payload"], "rule_origin": "SYNTHETIC_DEMO"},
        )
        assert validated["valid"] is True
        assert validated["effective_window_active"] is True
        assert validated["rule_origin"] == "SYNTHETIC_DEMO"


def test_onboarding_authority_discipline_and_rbac_enforcement():
    # Every template validates cleanly & defines an explicit required reviewer role
    for agent_id in CONFIGURABLE_AGENT_IDS:
        tpl = get_rule_template(agent_id)
        assert tpl["required_reviewer_role"]
        res = validate_agent_configuration_payload(agent_id, tpl["template_payload"])
        assert res["valid"] is True
        assert res["approval_status"] == "PENDING_APPROVAL"

    # Non-admins cannot call demo onboarding or PUT/approve endpoints
    org_id = UUID("00000000-0000-0000-0000-0000000000d5")
    original = app.dependency_overrides.get(get_current_actor)
    try:
        for non_admin_role in (
            Role.DISPUTE_ANALYST,
            Role.REVIEWER,
            Role.READ_ONLY_AUDITOR,
        ):
            actor = AuthenticatedActor(
                issuer="https://phase5-rbac.invalid",
                subject=f"user-{non_admin_role.value}",
                organization_id=org_id,
                role=non_admin_role,
            )
            app.dependency_overrides[get_current_actor] = lambda a=actor: a
            with TestClient(app) as client:
                assert (
                    client.post("/api/payer-crm/rule-configurations/onboarding/demo-bundle").status_code
                    == 403
                )
                py05_tpl = get_rule_template("PY-05")["template_payload"]
                assert (
                    client.put(
                        "/api/payer-crm/rule-configurations/PY-05",
                        json={"approval_status": "PENDING_APPROVAL", "activate": False, "config_payload": py05_tpl},
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        "/api/payer-crm/rule-configurations/PY-05/approve",
                        json={"rule_version": "2026.1-TEMPLATE", "approving_authority": "Unauthorized", "activate": True},
                    ).status_code
                    == 403
                )

        # Even admin cannot save APPROVED PRODUCTION rule with PENDING placeholder authority
        admin = AuthenticatedActor(
            issuer="https://phase5-rbac.invalid",
            subject="admin-p5",
            organization_id=org_id,
            role=Role.PAYER_ADMINISTRATOR,
        )
        app.dependency_overrides[get_current_actor] = lambda: admin
        py05_tpl = get_rule_template("PY-05")["template_payload"]
        with TestClient(app) as client:
            bad_resp = client.put(
                "/api/payer-crm/rule-configurations/PY-05",
                json={
                    "approval_status": "APPROVED",
                    "approving_authority": "PENDING_COMPLIANCE_AND_ACTUARIAL_APPROVAL",
                    "rule_origin": "PRODUCTION",
                    "activate": False,
                    "config_payload": py05_tpl,
                },
            )
            assert bad_resp.status_code == 400
            assert "PENDING" in bad_resp.json()["detail"]
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original

    # Inventory reports all 10 configurable agents when unconfigured
    inv = get_configuration_inventory()
    assert len(inv["configurable_agents"]) == 10
    assert {item["agent_id"] for item in inv["configurable_agents"]} == set(CONFIGURABLE_AGENT_IDS)


def _base_workflow_inputs(demo: dict[str, dict]) -> dict:
    return {
        "qpa_rules": demo["PY-05"],
        "payment_rules": demo["PY-06"],
        "eligibility_rules": demo["PY-07"],
        "deadline_rules": demo["PY-08"],
        "evidence_rules": demo["PY-09"],
        "batching_config": demo["PY-11"],
        "financial_config": demo["PY-12"],
        "triage_config": demo["PY-13"],
        "negotiation_config": demo["PY-15"],
        "readiness_config": demo["PY-16"],
    }


def test_configured_end_to_end_simulation_all_16_agents_and_pathways():
    demo = _demo_config_map()
    rules = _base_workflow_inputs(demo)

    with (
        patch.object(workflow_mod.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
        patch.object(workflow_mod.dispute_repository, "find_existing_disputes", return_value=[]),
        patch.object(workflow_mod.dispute_repository, "save_dispute", return_value=None),
        patch.object(workflow_mod.dispute_repository, "find_historical_disputes", return_value=[]),
        patch.object(workflow_mod.dispute_repository, "get_dispute_embeddings", return_value={}),
        patch.object(workflow_mod.dispute_repository, "upsert_dispute_embeddings", return_value=None),
        patch.object(workflow_repository, "checkpoint", return_value=None),
    ):
        # Scenario 1: Eligible Federal IDR with matching EOB, verified QPA & Payment, Complete Evidence
        eob_valid = (
            "EXPLANATION OF BENEFITS (EOB)\n"
            "Claim Number: CLM-SIM-ELIG-01\n"
            "Member ID: MEM-SIM-01\n"
            "Provider NPI: 1234567893\n"
            "Date of Service: 2026-10-10\n"
            "Billed Amount: $1800.00\n"
            "Allowed Amount: $1200.00\n"
            "Paid Amount: $1200.00\n"
            "Diagnosis Code: J18.9\n"
            "Procedure Code: 99285\n"
        ).encode("utf-8")

        state_elig = asyncio.run(preidr_workflow_graph.ainvoke(
            {
                "workflow_id": str(uuid4()),
                "organization_id": "00000000-0000-0000-0000-0000000000e1",
                "lease_token": "lease-sim-1",
                "trace_id": "trace-sim-1",
                "intake_payload": {
                    "claimId": "CLM-SIM-ELIG-01",
                    "provider": "Metro Emergency Group",
                    "member": "MEM-SIM-01",
                    "serviceDate": "2026-10-10",
                    "receivedDate": "2026-11-01",
                    "assignedUser": "Reviewer-One",
                    "deadline": "2027-01-15",
                    "amount": "600.00",
                    "billedAmount": "1800.00",
                    "allowedAmount": "1200.00",
                    "paidAmount": "1200.00",
                    "reason": "Provider disputes QPA and OON emergency reimbursement.",
                    "claimType": "PROFESSIONAL",
                },
                "filename": "eob_elig.txt",
                "content": eob_valid,
                "qpa_input": {
                    "supplied_qpa": "1200.00",
                    "plan_id": "PLAN-ERISA-01",
                    "procedure_codes": ["99285"],
                    "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                    "calculation_inputs": {"median_contracted_rate_2019": "1000.00", "cpi_u_index_factor": "1.20"},
                },
                "eligibility_input": {
                    "payer": "Horizon Synthetic Health",
                    "plan_type": "ERISA_SELF_FUNDED",
                    "dispute_type": "OUT_OF_NETWORK_PAYMENT",
                    "network_status": "OUT_OF_NETWORK",
                },
                "deadline_input": {"as_of": "2026-11-05"},
                "batching_input": {
                    "line_items": [
                        {
                            "line_item_id": "L1",
                            "provider_id": {"value": "Metro Emergency Group", "availability": "available"},
                            "service_code": {"value": "99285", "availability": "available"},
                            "service_date": {"value": "2026-10-10", "availability": "available"},
                            "claim_reference": {"value": "CLM-SIM-ELIG-01", "availability": "available"},
                        }
                    ]
                },
                "financial_input": {
                    "scenarios": [
                        {
                            "scenario_id": "settle-demo",
                            "scenario_type": "settlement",
                            "proposed_settlement_amount": "450.00",
                            "administrative_fee": "115.00",
                            "idre_fee": "0.00",
                            "operating_cost": "15.00",
                            "legal_cost": "0.00",
                            "timing_cost": "5.00",
                            "currency": "USD",
                            "source_references": ["SYNTHETIC_DEMO://PY12"],
                        }
                    ]
                },
                "communication_draft": "Our review of Claim CLM-SIM-ELIG-01 indicates billed $1800.00 and allowed $1200.00 under QPA methodology.",
                "review_lifecycle": {"status": "APPROVED", "reviewer": "Senior Compliance Reviewer"},
                **rules,
            }
        ))

        assert all(state_elig["agent_status"][aid] == "COMPLETED" for aid in PAYER_PREIDR_AGENT_IDS)
        assert state_elig["qpa_validation_result"]["status"] in ("VALIDATED", "NEEDS_REVIEW")
        assert state_elig["qpa_validation_result"]["validated_qpa"] == "1200.00"
        assert state_elig["qpa_validation_result"]["discrepancies"] == []
        assert state_elig["qpa_validation_result"]["configuration_governance"]["rule_origin"] == "SYNTHETIC_DEMO"
        assert state_elig["payment_validation_result"]["status"] in ("PASSED", "REVIEW_REQUIRED")
        assert state_elig["payment_validation_result"]["configuration_governance"]["rule_origin"] == "SYNTHETIC_DEMO"
        assert state_elig["eligibility_pathway_result"]["status"] == "ELIGIBLE"
        assert state_elig["eligibility_pathway_result"]["selected_pathway"] == "FEDERAL_IDR"
        assert len(state_elig["deadline_compliance_result"]["upcoming_deadlines"]) >= 1
        assert state_elig["evidence_readiness_result"]["readiness_status"] in ("READY", "REVIEW_REQUIRED")
        assert state_elig["evidence_readiness_result"]["missing_evidence"] == []
        assert state_elig["evidence_readiness_result"]["configuration_governance"]["rule_origin"] == "SYNTHETIC_DEMO"
        assert state_elig["batching_result"]["overall_status"] in ("PASS", "NEEDS_REVIEW")
        assert len(state_elig["batching_result"]["proposed_groups"]) >= 1
        assert state_elig["financial_exposure_result"]["status"] in ("PASS", "NEEDS_REVIEW")
        assert state_elig["dispute_triage_result"]["priority_status"] == "CONFIGURED"
        # Synthetic onboarding cannot override unresolved upstream safety gates.
        assert state_elig["negotiation_strategy_result"]["strategy"] == "HOLD_FOR_REVIEW"
        assert "negotiation_blocked_by_upstream_safety_gate" in state_elig["negotiation_strategy_result"]["human_review_reasons"]
        assert state_elig["negotiation_strategy_result"]["execution_authorized"] is False
        assert state_elig["idr_readiness_result"]["is_submission_authorization"] is False

        handoff = build_handoff_payload(
            handoff_id="hoff-sim-1",
            dispute=state_elig["dispute"],
            organization_id="00000000-0000-0000-0000-0000000000e1",
            payer_name="Horizon Synthetic Health",
            source_event="PREIDR_COMPLETED",
            workflow_execution_id=state_elig["workflow_id"],
            workflow_state=state_elig,
            agent_status=state_elig["agent_status"],
            workflow_status="COMPLETED",
        )
        gov_items = extract_crm_case_governance(handoff.outputs.model_dump())
        assert {g["agent_id"] for g in gov_items} == set(CONFIGURABLE_AGENT_IDS)
        assert all(g["rule_origin"] == "SYNTHETIC_DEMO" for g in gov_items)

        # Scenario 2: Ineligible Medicare claim
        state_medicare = asyncio.run(preidr_workflow_graph.ainvoke(
            {
                "workflow_id": str(uuid4()),
                "organization_id": "00000000-0000-0000-0000-0000000000e1",
                "lease_token": "lease-sim-2",
                "trace_id": "trace-sim-2",
                "intake_payload": {
                    "claimId": "CLM-SIM-ELIG-01",
                    "provider": "Metro Emergency Group",
                    "member": "MEM-SIM-02",
                    "serviceDate": "2026-10-10",
                    "receivedDate": "2026-11-01",
                    "assignedUser": "Reviewer-Two",
                    "deadline": "2027-01-15",
                    "amount": "900.00",
                    "billedAmount": "1800.00",
                    "allowedAmount": "1200.00",
                    "paidAmount": "900.00",
                    "reason": "Medicare dispute check.",
                    "claimType": "PROFESSIONAL",
                },
                "filename": "eob_medicare.txt",
                "content": eob_valid,
                "eligibility_input": {
                    "payer": "Medicare Adv",
                    "plan_type": "MEDICARE",
                    "dispute_type": "OUT_OF_NETWORK_PAYMENT",
                },
                **rules,
            }
        ))
        assert state_medicare["eligibility_pathway_result"]["status"] == "INELIGIBLE"
        assert state_medicare["eligibility_pathway_result"]["federal_idr_eligibility"] == "INELIGIBLE"
        assert state_medicare["idr_readiness_result"]["is_submission_authorization"] is False

        # Scenario 3: Alternative State IDR Pathway (NY Commercial Fully Insured)
        state_alt = asyncio.run(preidr_workflow_graph.ainvoke(
            {
                "workflow_id": str(uuid4()),
                "organization_id": "00000000-0000-0000-0000-0000000000e1",
                "lease_token": "lease-sim-3",
                "trace_id": "trace-sim-3",
                "intake_payload": {
                    "claimId": "CLM-SIM-ELIG-01",
                    "provider": "NY Metro Care",
                    "member": "MEM-SIM-03",
                    "serviceDate": "2026-10-10",
                    "receivedDate": "2026-11-01",
                    "assignedUser": "Reviewer-Three",
                    "deadline": "2027-01-15",
                    "amount": "600.00",
                    "billedAmount": "1800.00",
                    "allowedAmount": "1200.00",
                    "paidAmount": "1200.00",
                    "reason": "NY state surprise bill dispute.",
                    "claimType": "PROFESSIONAL",
                },
                "filename": "eob_ny.txt",
                "content": eob_valid,
                "eligibility_input": {
                    "payer": "Empire Commercial",
                    "plan_type": "COMMERCIAL_FULLY_INSURED",
                    "jurisdiction": "NY",
                    "state": "NY",
                    "dispute_type": "OUT_OF_NETWORK_PAYMENT",
                },
                **rules,
            }
        ))
        assert state_alt["eligibility_pathway_result"]["status"] == "ALTERNATIVE_PATHWAY"
        assert state_alt["eligibility_pathway_result"]["selected_pathway"] == "ALT-NY-STATE-IDR-DEMO"

        # Scenario 4: QPA discrepancy + Payment discrepancy + Missing Institutional CLAIM_FORM
        eob_mismatch = (
            "EXPLANATION OF BENEFITS (EOB)\n"
            "Claim Number: CLM-SIM-MISMATCH-04\n"
            "Member ID: MEM-SIM-04\n"
            "Provider NPI: 1234567893\n"
            "Date of Service: 2026-10-10\n"
            "Billed Amount: $1800.00\n"
            "Allowed Amount: $1000.00\n"
            "Paid Amount: $1250.00\n"
            "Diagnosis Code: J18.9\n"
            "Procedure Code: 99285\n"
        ).encode("utf-8")
        state_discrepancy = asyncio.run(preidr_workflow_graph.ainvoke(
            {
                "workflow_id": str(uuid4()),
                "organization_id": "00000000-0000-0000-0000-0000000000e1",
                "lease_token": "lease-sim-4",
                "trace_id": "trace-sim-4",
                "intake_payload": {
                    "claimId": "CLM-SIM-MISMATCH-04",
                    "provider": "Metro Institutional Hospital",
                    "member": "MEM-SIM-04",
                    "serviceDate": "2026-10-10",
                    "receivedDate": "2026-11-01",
                    "assignedUser": "Reviewer-Four",
                    "deadline": "2027-01-15",
                    "amount": "900.00",
                    "billedAmount": "1800.00",
                    "allowedAmount": "1200.00",
                    "paidAmount": "800.00",
                    "reason": "Institutional dispute with missing claim form & mismatched EOB.",
                    "claimType": "INSTITUTIONAL",
                },
                "filename": "eob_disc.txt",
                "content": eob_mismatch,
                "qpa_input": {
                    "supplied_qpa": "950.00",
                    "plan_id": "PLAN-ERISA-01",
                    "procedure_codes": ["99285"],
                    "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                    "calculation_inputs": {"median_contracted_rate_2019": "1000.00", "cpi_u_index_factor": "1.20"},
                },
                "eligibility_input": {
                    "payer": "Horizon Synthetic Health",
                    "plan_type": "ERISA_SELF_FUNDED",
                    "dispute_type": "OUT_OF_NETWORK_PAYMENT",
                },
                **rules,
            }
        ))
        assert state_discrepancy["reconciliation_result"]["status"] != "RECONCILED"
        assert state_discrepancy["qpa_validation_result"]["status"] == "FLAGGED"
        assert state_discrepancy["payment_validation_result"]["status"] in ("FAILED", "REVIEW_REQUIRED")
        assert state_discrepancy["evidence_readiness_result"]["readiness_status"] == "INCOMPLETE"
        assert "CLAIM_FORM" in " ".join(state_discrepancy["evidence_readiness_result"]["missing_evidence"])
        assert state_discrepancy["idr_readiness_result"]["overall_status"] in ("BLOCKED", "NOT_READY")
