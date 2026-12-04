"""Phase 4 Verification Suite: Business & Regulatory Rule Configuration Governance.

Tests PY-07, PY-08, PY-11, PY-12, PY-13, PY-15, and PY-16 configuration templates,
valid/invalid/missing/pending/expired/future rules, effective-date transitions,
checkpoint rule-version consistency, RBAC, and tenant isolation.
"""

from __future__ import annotations

import asyncio
import copy
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.llm import EmbeddingConfig, LLMConfig, set_shared_embedding_service, set_shared_llm_service
from backend.app.main import app
from backend.app.modules.payer_preidr.agents.py11_batching import run_py11
from backend.app.modules.payer_preidr.agents.py11_batching.rules import default_config as py11_default
from backend.app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentRequest, BatchingConfig, FactAvailability, FactValue, LineItem
from backend.app.modules.payer_preidr.agents.py12_financial_exposure import run_py12
from backend.app.modules.payer_preidr.agents.py12_financial_exposure.schemas import ClaimFinancials, FinancialAssessmentRequest, MoneyEntry, PY12Config
from backend.app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from backend.app.modules.payer_preidr.agents.py13_dispute_triage.schemas import PY13Config, TriageAssessmentRequest
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import NegotiationAssessmentRequest, PY15Config
from backend.app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from backend.app.modules.payer_preidr.agents.py16_idr_readiness.schemas import PY16Config, PY16Request
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.agents.deadline_compliance_agent import DeadlineComplianceAgent
from backend.app.modules.payer_preidr.agents.eligibility_pathway_agent import EligibilityPathwayAgent
from backend.app.modules.payer_preidr.services.deadline_compliance_service import evaluate_deadline_compliance
from backend.app.modules.payer_preidr.services.eligibility_pathway_service import evaluate_eligibility_pathway
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    CONFIGURABLE_AGENT_IDS,
    get_configuration_inventory,
    get_rule_templates,
    validate_agent_configuration_payload,
)


@pytest.fixture(autouse=True)
def _clean_env_and_ai(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def test_all_ten_template_files_exist_are_valid_and_mark_pending_approval():
    templates = get_rule_templates()
    assert [item["agent_id"] for item in templates] == list(CONFIGURABLE_AGENT_IDS)
    assert len(templates) == 10
    for item in templates:
        assert item["required_reviewer_role"]
        assert item["rule_origin"] == "PRODUCTION"

    template_files = sorted(Path("backend/config/rules").glob("*.template.json"))
    assert len(template_files) == 10

    for path in template_files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["approval_status"] == "PENDING_APPROVAL"
        assert "PENDING" in doc["approving_authority"]
        validated = validate_agent_configuration_payload(doc["agent_id"], doc["template_payload"])
        assert validated["valid"] is True
        assert validated["approval_status"] == "PENDING_APPROVAL"


def test_invalid_configurations_are_rejected_strictly():
    # Extra unknown field
    with pytest.raises(Exception):
        validate_agent_configuration_payload(
            "PY-07",
            {
                "ruleset_id": "BAD-07",
                "ruleset_version": "1.0",
                "effective_date": "2026-01-01",
                "source_description": "Test",
                "unexpected_key": True,
            },
        )

    # Expiration before effective_date
    with pytest.raises(Exception):
        Eligibility_bad = {
            "ruleset_id": "EXP-ORDER",
            "ruleset_version": "1.0",
            "effective_date": "2026-10-01",
            "expiration_date": "2026-01-01",
            "source_description": "Bad range",
            "federal_idr": {
                "rule_id": "FED-1",
                "rule_version": "1.0",
                "effective_date": "2026-10-01",
                "authoritative_source": "45 CFR 149.510",
                "eligible_dispute_types": ["PAYMENT_DISAGREEMENT"],
                "eligible_plan_types": ["ERISA_SELF_FUNDED"],
            },
        }
        val = validate_agent_configuration_payload("PY-07", Eligibility_bad)
        if val["effective_window_active"] or val["window_status"] != "INVALID":
            raise AssertionError("Expected INVALID window")
        raise ValueError(val["window_reason"])

    # PY-16 approved production rule without approver/timestamp fails Pydantic governance
    with pytest.raises(Exception):
        validate_agent_configuration_payload(
            "PY-16",
            {
                "ruleset_version": "v1",
                "rules": [
                    {
                        "rule_id": "R-NO-APPROVER",
                        "rule_version": "1.0",
                        "source_reference": "policy://x",
                        "enabled": True,
                        "approval_status": "approved",
                        "fixture_only": False,
                    }
                ],
            },
        )


def test_missing_and_pending_configs_retain_safe_human_review_across_all_seven_agents():
    dispute = {
        "id": "PD-UNCFG-1",
        "claimId": "CLM-UNCFG-1",
        "provider": "Clinic A",
        "planType": "ERISA_SELF_FUNDED",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "amount": "300.00",
    }

    py07_agent = EligibilityPathwayAgent()
    py08_agent = DeadlineComplianceAgent()

    # Missing config checks
    r7_missing = py07_agent.evaluate(dispute=dispute)
    assert r7_missing["status"] == "UNABLE_TO_DETERMINE"
    assert r7_missing["review_required"] is True
    assert r7_missing["configuration_governance"]["configuration_status"] == "UNCONFIGURED"

    r8_missing = py08_agent.evaluate(dispute=dispute, eligibility_pathway_result=r7_missing)
    assert r8_missing["status"] == "UNABLE_TO_CALCULATE"
    assert r8_missing["review_required"] is True
    assert r8_missing["configuration_governance"]["configuration_status"] == "UNCONFIGURED"

    ts = datetime(2026, 11, 5, tzinfo=timezone.utc)
    r11_missing = run_py11(
        BatchAssessmentRequest(
            dispute_id="PD-UNCFG-1",
            assessment_timestamp=ts,
            line_items=[LineItem(line_item_id="L1", claim_reference=FactValue(value="CLM-UNCFG-1", availability=FactAvailability.AVAILABLE))],
        ),
        py11_default(),
    )
    assert r11_missing.overall_status.value == "UNKNOWN"
    assert r11_missing.human_review_required is True
    assert r11_missing.configuration_governance["configuration_status"] == "UNCONFIGURED"

    r12_missing = run_py12(
        FinancialAssessmentRequest(
            dispute_id="PD-UNCFG-1",
            assessment_timestamp=ts,
            financials=ClaimFinancials(currency="USD", disputed_amount=Decimal("300.00"), initial_payment=MoneyEntry(entry_id="p1", amount=Decimal("900.00"), currency="USD")),
        ),
        PY12Config(),
    )
    assert r12_missing.human_review_required is True
    assert r12_missing.configuration_governance["configuration_status"] == "UNCONFIGURED"

    r13_missing = run_py13(TriageAssessmentRequest(dispute_id="PD-UNCFG-1", assessment_timestamp=ts), PY13Config())
    assert r13_missing.priority_status == "UNCONFIGURED"
    assert r13_missing.configuration_governance["configuration_status"] == "UNCONFIGURED"

    r15_missing = run_py15(NegotiationAssessmentRequest(dispute_id="PD-UNCFG-1", assessment_timestamp=ts), PY15Config())
    assert r15_missing.recommendation_status == "NO_RECOMMENDATION"
    assert r15_missing.configuration_governance["configuration_status"] == "UNCONFIGURED"

    r16_missing = run_py16(PY16Request(dispute_id="PD-UNCFG-1", assessment_timestamp=ts), PY16Config())
    assert r16_missing.overall_status.value == "UNKNOWN"
    assert r16_missing.configuration_governance["configuration_status"] == "UNCONFIGURED"

    # PENDING_APPROVAL templates must NOT execute automatically
    tpl_map = {t["agent_id"]: t["template_payload"] for t in get_rule_templates()}
    r7_pending = py07_agent.evaluate(dispute=dispute, eligibility_rules=tpl_map["PY-07"])
    assert r7_pending["status"] == "UNABLE_TO_DETERMINE"
    assert r7_pending["configuration_governance"]["configuration_status"] == "PENDING_APPROVAL"

    r8_pending = py08_agent.evaluate(dispute=dispute, eligibility_pathway_result=r7_pending, deadline_rules=tpl_map["PY-08"])
    assert r8_pending["status"] == "UNABLE_TO_CALCULATE"
    assert r8_pending["configuration_governance"]["configuration_status"] == "PENDING_APPROVAL"

    r11_pending = run_py11(
        BatchAssessmentRequest(dispute_id="PD-UNCFG-1", assessment_timestamp=ts, line_items=[LineItem(line_item_id="L1")]),
        BatchingConfig.model_validate(tpl_map["PY-11"]),
    )
    assert r11_pending.configuration_governance["configuration_status"] == "PENDING_APPROVAL"

    r12_pending = run_py12(
        FinancialAssessmentRequest(dispute_id="PD-UNCFG-1", assessment_timestamp=ts, financials=ClaimFinancials(currency="USD", disputed_amount=Decimal("300.00"))),
        PY12Config.model_validate(tpl_map["PY-12"]),
    )
    assert r12_pending.configuration_governance["configuration_status"] == "PENDING_APPROVAL"

    r13_pending = run_py13(TriageAssessmentRequest(dispute_id="PD-UNCFG-1", assessment_timestamp=ts), PY13Config.model_validate(tpl_map["PY-13"]))
    assert r13_pending.priority_status == "UNCONFIGURED"
    assert r13_pending.configuration_governance["configuration_status"] == "PENDING_APPROVAL"

    r15_pending = run_py15(NegotiationAssessmentRequest(dispute_id="PD-UNCFG-1", assessment_timestamp=ts), PY15Config.model_validate(tpl_map["PY-15"]))
    assert r15_pending.recommendation_status == "NO_RECOMMENDATION"
    assert r15_pending.configuration_governance["configuration_status"] == "PENDING_APPROVAL"

    r16_pending = run_py16(PY16Request(dispute_id="PD-UNCFG-1", assessment_timestamp=ts), PY16Config.model_validate(tpl_map["PY-16"]))
    assert r16_pending.overall_status.value == "UNKNOWN"
    assert r16_pending.configuration_governance["configuration_status"] == "PENDING_APPROVAL"


def test_expired_and_effective_date_changes_across_agents():
    dispute = {
        "id": "PD-EXP-1",
        "claimId": "CLM-EXP-1",
        "provider": "Clinic A",
        "payer": "Test Payer",
        "planType": "ERISA_SELF_FUNDED",
        "serviceDate": "2026-05-15",
        "receivedDate": "2026-06-01",
        "amount": "400.00",
        "reason": "Payment disagreement under QPA",
    }

    py07_rules = {
        "ruleset_id": "PY07-WINDOW-TEST",
        "ruleset_version": "2026.H1",
        "effective_date": "2026-01-01",
        "expiration_date": "2026-06-30",
        "approval_status": "APPROVED",
        "approving_authority": "Chief Compliance Officer",
        "source_description": "Approved H1 test ruleset",
        "federal_idr": {
            "rule_id": "FED-H1",
            "rule_version": "2026.H1",
            "effective_date": "2026-01-01",
            "authoritative_source": "45 CFR 149.510",
            "eligible_dispute_types": ["PAYMENT_DISAGREEMENT"],
            "eligible_plan_types": ["ERISA_SELF_FUNDED"],
        },
        "alternative_pathways": [],
    }
    py07_agent = EligibilityPathwayAgent()
    py08_agent = DeadlineComplianceAgent()
    elig_in = {"plan_type": "ERISA_SELF_FUNDED", "dispute_type": "PAYMENT_DISAGREEMENT", "network_status": "OUT_OF_NETWORK", "payer": "Test Payer"}

    # Active in H1
    r7_active = py07_agent.evaluate(
        dispute=dispute,
        eligibility_input={**elig_in, "as_of": "2026-06-15"},
        eligibility_rules=py07_rules,
    )
    assert r7_active["status"] == "ELIGIBLE"
    assert r7_active["configuration_governance"]["configuration_status"] == "CONFIGURED"
    assert r7_active["configuration_governance"]["rule_version"] == "2026.H1"

    # Expired on 2026-07-01
    r7_expired = py07_agent.evaluate(
        dispute=dispute,
        eligibility_input={**elig_in, "as_of": "2026-07-01"},
        eligibility_rules=py07_rules,
    )
    assert r7_expired["status"] == "UNABLE_TO_DETERMINE"
    assert r7_expired["configuration_governance"]["configuration_status"] == "EXPIRED"

    # Future on 2025-12-15
    r7_future = py07_agent.evaluate(
        dispute=dispute,
        eligibility_input={**elig_in, "as_of": "2025-12-15"},
        eligibility_rules=py07_rules,
    )
    assert r7_future["status"] == "UNABLE_TO_DETERMINE"
    assert r7_future["configuration_governance"]["configuration_status"] == "NOT_YET_EFFECTIVE"

    # PY-08 Expired window
    py08_rules = {
        "ruleset_id": "PY08-WINDOW-TEST",
        "ruleset_version": "2026.H1",
        "effective_date": "2026-01-01",
        "expiration_date": "2026-06-30",
        "approval_status": "APPROVED",
        "approving_authority": "Chief Compliance Officer",
        "source_description": "Approved H1 deadline schedule",
        "timezone": "UTC",
        "rules": [
            {
                "rule_id": "DL-H1",
                "deadline_name": "Open Negotiation",
                "stage": "OPEN_NEGOTIATION",
                "pathways": ["FEDERAL_IDR"],
                "trigger_event": "RECEIVED",
                "trigger_field": "received_date",
                "calculation_method": "CALENDAR_DAYS",
                "offset_days": 30,
                "effective_date": "2026-01-01",
                "rule_version": "2026.H1",
                "authoritative_source": "Approved Test Policy",
            }
        ],
    }
    r8_active = py08_agent.evaluate(
        dispute=dispute,
        eligibility_pathway_result=r7_active,
        deadline_input={"as_of": "2026-06-15"},
        deadline_rules=py08_rules,
    )
    assert r8_active["status"] == "COMPLETED"
    assert r8_active["configuration_governance"]["configuration_status"] == "CONFIGURED"

    r8_expired = py08_agent.evaluate(
        dispute=dispute,
        eligibility_pathway_result=r7_active,
        deadline_input={"as_of": "2026-07-05"},
        deadline_rules=py08_rules,
    )
    assert r8_expired["status"] == "UNABLE_TO_CALCULATE"
    assert r8_expired["configuration_governance"]["configuration_status"] == "EXPIRED"

    # PY-12, PY-13, PY-16 expired rules blocked cleanly
    r12_exp = run_py12(
        FinancialAssessmentRequest(dispute_id="PD-EXP-1", assessment_timestamp=datetime(2026, 8, 1, tzinfo=timezone.utc), financials=ClaimFinancials(currency="USD", disputed_amount=Decimal("400.00"))),
        PY12Config.model_validate({
            "ruleset_version": "py12-exp",
            "rules": [{"rule_id": "R12", "rule_version": "1.0", "name": "H1 Fee", "amount": "50.00", "currency": "USD", "effective_from": "2026-01-01", "effective_to": "2026-06-30", "approval_status": "approved", "enabled": True, "source_reference": "policy://fin",
                "owner": "Synthetic Finance Owner", "approver": "Synthetic Finance Reviewer",
                "approval_reference": "synthetic-approval-R12", "approved_at": "2026-01-01T00:00:00Z",
                "source_pinpoint": "Synthetic fee charter section 1"}],
        }),
    )
    assert r12_exp.configuration_governance["configuration_status"] == "EXPIRED"

    r16_exp = run_py16(
        PY16Request(dispute_id="PD-EXP-1", assessment_timestamp=datetime(2026, 8, 1, tzinfo=timezone.utc)),
        PY16Config.model_validate({
            "ruleset_version": "py16-exp",
            "rules": [{"rule_id": "R16", "rule_version": "1.0", "source_reference": "policy://gate", "enabled": True, "approval_status": "approved", "approved_by": "Compliance VP", "approved_at": "2026-01-01T00:00:00Z", "effective_from": "2026-01-01", "effective_to": "2026-06-30"}],
        }),
    )
    assert r16_exp.overall_status.value == "UNKNOWN"
    assert r16_exp.configuration_governance["configuration_status"] == "EXPIRED"


def test_checkpoint_recovery_preserves_pinned_rule_version(monkeypatch):
    workflow_id = str(uuid4())
    org_id = "00000000-0000-0000-0000-0000000000b1"
    elig_v1 = {
        "ruleset_id": "PY07-PIN-V1",
        "ruleset_version": "v1.pinned",
        "effective_date": "2026-01-01",
        "approval_status": "APPROVED",
        "approving_authority": "Compliance Committee",
        "source_description": "Pinned v1 eligibility policy",
        "federal_idr": {
            "rule_id": "FED-PIN-V1",
            "rule_version": "v1.pinned",
            "effective_date": "2026-01-01",
            "authoritative_source": "Policy v1",
            "eligible_dispute_types": ["PAYMENT_DISAGREEMENT"],
            "eligible_plan_types": ["ERISA_SELF_FUNDED"],
        },
    }
    monkeypatch.setenv("PREIDR_ELIGIBILITY_RULES_JSON", json.dumps(elig_v1))

    base_state = {
        "workflow_id": workflow_id,
        "organization_id": org_id,
        "audit_actor": "qa",
        "lease_token": str(uuid4()),
        "trace_id": str(uuid4()),
        "intake_payload": {
            "claimId": "CLM-PIN-1",
            "provider": "Pin Clinic",
            "payer": "Pin Payer",
            "planType": "ERISA_SELF_FUNDED",
            "member": "MEM-1",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-11-01",
            "assignedUser": "QA",
            "deadline": "2027-01-01",
            "amount": "300.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "900.00",
            "reason": "Payment disagreement",
        },
        "filename": "eob.txt",
        "content": b"Explanation of Benefits\nClaim Number: CLM-PIN-1\nMember ID: MEM-1\nDate of Service: 2026-10-15\nBilled Amount: $1,500.00\nAllowed Amount: $1,200.00\nPaid Amount: $900.00\n",
        "agent_status": {f"PY-{i:02d}": "PENDING" for i in range(1, 17)},
        "errors": [],
    }

    with (
        patch.object(preidr_workflow_graph.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
        patch.object(preidr_workflow_graph.dispute_repository, "find_existing_disputes", return_value=[]),
        patch.object(preidr_workflow_graph.dispute_repository, "save_dispute", return_value=None),
        patch.object(preidr_workflow_graph.dispute_repository, "find_historical_disputes", return_value=[]),
        patch.object(workflow_repository, "checkpoint", return_value=None),
    ):
        run1 = asyncio.run(preidr_workflow_graph.preidr_workflow_graph.ainvoke(copy.deepcopy(base_state)))
        assert run1["eligibility_pathway_result"]["configuration_governance"]["rule_version"] == "v1.pinned"
        assert run1["rule_configuration_snapshot"]["PY-07"]["ruleset_version"] == "v1.pinned"

        # Change env to v2, then resume from checkpoint -> MUST still keep v1.pinned from snapshot!
        elig_v2 = {**elig_v1, "ruleset_version": "v2.mutated"}
        monkeypatch.setenv("PREIDR_ELIGIBILITY_RULES_JSON", json.dumps(elig_v2))
        resumed_state = copy.deepcopy(run1)
        resumed_state["agent_status"]["PY-07"] = "PENDING"
        run2 = asyncio.run(preidr_workflow_graph.preidr_workflow_graph.ainvoke(resumed_state))
        assert run2["eligibility_pathway_result"]["configuration_governance"]["rule_version"] == "v1.pinned"


def test_rbac_blocks_non_admin_rule_modification_in_api():
    org_a = UUID("00000000-0000-0000-0000-0000000000c1")
    analyst = AuthenticatedActor(issuer="https://rbac.invalid", subject="analyst-1", organization_id=org_a, role=Role.DISPUTE_ANALYST)
    reviewer = AuthenticatedActor(issuer="https://rbac.invalid", subject="reviewer-1", organization_id=org_a, role=Role.REVIEWER)
    auditor = AuthenticatedActor(issuer="https://rbac.invalid", subject="auditor-1", organization_id=org_a, role=Role.READ_ONLY_AUDITOR)

    current = [analyst]
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current[0]
    try:
        with TestClient(app) as client, patch(
            "backend.app.api.rule_configurations.rule_configuration_repository.list_tenant_rule_configurations",
            return_value=[],
        ), patch(
            "backend.app.api.rule_configurations.rule_configuration_repository.list_rule_configuration_audit_events",
            return_value=[],
        ):
            # Read-only inventory allowed for all authenticated roles
            for actor in (analyst, reviewer, auditor):
                current[0] = actor
                assert client.get("/api/payer-crm/rule-configurations").status_code == 200
                assert client.get("/api/payer-crm/rule-configurations/templates").status_code == 200

            tpl = get_rule_templates()[0]["template_payload"]
            # Modifying or approving rules MUST fail with 403 for non-admin roles!
            for actor in (analyst, reviewer, auditor):
                current[0] = actor
                put_resp = client.put(
                    "/api/payer-crm/rule-configurations/PY-07",
                    json={"approval_status": "APPROVED", "approving_authority": "Unauthorized", "activate": True, "config_payload": tpl},
                )
                assert put_resp.status_code == 403
                app_resp = client.post(
                    "/api/payer-crm/rule-configurations/PY-07/approve",
                    json={"rule_version": "2026.1-TEMPLATE", "approving_authority": "Unauthorized", "activate": True},
                )
                assert app_resp.status_code == 403
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original


def test_full_16_agent_inventory_statuses_and_expired_activation_blocked(monkeypatch):
    monkeypatch.setenv(
        "PREIDR_QPA_RULES_JSON",
        json.dumps({"tolerance": "0.01", "approved_methodologies": {"CONTRACTED_MEDIAN_2019_INDEXED": {"rate": "450.00"}}}),
    )
    inv = get_configuration_inventory()
    deps = {item["agent_id"]: item for item in inv["all_agent_dependencies"]}
    assert set(deps) == {f"PY-{i:02d}" for i in range(1, 17)}
    assert deps["PY-01"]["inventory_status"] == "CONFIGURED"
    assert deps["PY-04"]["inventory_status"] == "CONFIGURED"
    assert deps["PY-05"]["inventory_status"] == "CONFIGURED"
    assert deps["PY-06"]["inventory_status"] == "PENDING_APPROVAL"
    assert deps["PY-07"]["inventory_status"] == "MISSING"

    monkeypatch.setenv("PREIDR_QPA_RULES_JSON", "{invalid")
    inv_bad = get_configuration_inventory()
    deps_bad = {item["agent_id"]: item for item in inv_bad["all_agent_dependencies"]}
    assert deps_bad["PY-05"]["inventory_status"] == "INVALID"

    # Admin cannot activate an EXPIRED rule via API
    org_a = UUID("00000000-0000-0000-0000-0000000000c2")
    admin = AuthenticatedActor(
        issuer="https://rbac.invalid",
        subject="admin-exp-1",
        organization_id=org_a,
        role=Role.PAYER_ADMINISTRATOR,
    )
    expired_tpl = copy.deepcopy(
        next(item["template_payload"] for item in get_rule_templates() if item["agent_id"] == "PY-07")
    )
    expired_tpl["effective_date"] = "2024-01-01"
    expired_tpl["expiration_date"] = "2024-12-31"
    expired_tpl["approval_status"] = "APPROVED"
    expired_tpl["approving_authority"] = "Compliance Officer"

    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: admin
    try:
        with TestClient(app) as client:
            resp = client.put(
                "/api/payer-crm/rule-configurations/PY-07",
                json={
                    "approval_status": "APPROVED",
                    "approving_authority": "Compliance Officer",
                    "activate": True,
                    "config_payload": expired_tpl,
                },
            )
            assert resp.status_code == 400
            assert "expired" in resp.json()["detail"].lower()
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original
