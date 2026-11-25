"""Workflow-level unit tests for Phase 1 secure OpenAI integration across PY-02/03/09/10/14."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from backend.app.core.llm import (
    LLMConfig,
    LLMConfigurationError,
    OpenAIHTTPProvider,
    SharedLLMService,
    set_shared_llm_service,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow


def _openai_json_response(payload_dict: dict, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json={
            "id": "chatcmpl-workflow-synthetic",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(payload_dict),
                    },
                    "finish_reason": "stop",
                }
            ],
        },
    )


def _synthetic_workflow_fixtures():
    payload = {
        "claimId": "CLM-SYNTH-WF-1",
        "provider": "Synthetic Regional Hospital",
        "member": "Taylor Synthetic-Patient",
        "serviceDate": "2026-09-10",
        "receivedDate": "2026-09-12",
        "assignedUser": "analyst.synthetic@payer.invalid",
        "deadline": "2026-10-25",
        "amount": "500.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1000.00",
        "paidAmount": "500.00",
        "claimType": "Professional",
    }
    dispute = {"id": "PD-SYNTH-WF-1", **payload}
    document = {
        "filename": "Taylor_Synthetic_EOB.pdf",
        "document_type": "EOB",
        "status": "FIELDS_EXTRACTED",
        "review_required": False,
        "overall_quality": 0.95,
        "extracted_fields": {
            "claim_id": "CLM-SYNTH-WF-1",
            "member_id": "MEM-SYNTH-888",
            "billed_amount": "1200.00",
            "allowed_amount": "1000.00",
            "paid_amount": "500.00",
        },
        "field_evidence": {
            "billed_amount": "Patient: Taylor Synthetic-Patient Billed Amount: $1,200.00",
        },
    }
    reconciliation = {
        "status": "DISCREPANCIES_FOUND",
        "review_required": True,
        "comparisons": {
            "billed_amount": {
                "status": "MISMATCH",
                "dispute_value": "1500.00",
                "document_value": "1200.00",
            }
        },
        "summary": {"mismatched_fields": 1},
    }
    validation = {
        "status": "REVIEW_REQUIRED",
        "is_valid": True,
        "review_required": True,
        "summary": {},
        "issues": [],
    }
    payment_validation = {
        "agent_id": "PY-06",
        "status": "REVIEW_REQUIRED",
        "review_required": True,
        "summary": {},
        "comparisons": {},
        "issues": [],
    }
    eligibility_pathway = {
        "agent_id": "PY-07",
        "agent_name": "Eligibility & Pathway",
        "status": "ELIGIBLE",
        "review_required": False,
        "dispute_type": "OUT_OF_NETWORK_PAYMENT",
        "selected_pathway": "FEDERAL_IDR",
        "eligibility_conditions": [],
        "failed_conditions": [],
        "missing_information": [],
        "explanation": "Eligible.",
    }
    deadline_compliance = {
        "agent_id": "PY-08",
        "agent_name": "Deadline & Compliance",
        "status": "COMPLETED",
        "review_required": False,
        "selected_pathway": "FEDERAL_IDR",
        "deadlines": [],
        "upcoming_deadlines": [],
        "overdue_deadlines": [],
        "completed_deadlines": [],
        "compliance_findings": [],
        "missing_information": [],
        "explanation": "Compliant.",
    }
    evidence_readiness = {
        "agent_id": "PY-09",
        "readiness_status": "INCOMPLETE",
        "review_required": True,
        "available_evidence": [
            {
                "filename": "Taylor_Synthetic_EOB.pdf",
                "document_type": "EOB",
                "usability_status": "USABLE",
            }
        ],
        "findings": [{"code": "REQUIRED_DOCUMENT_MISSING", "message": "Missing CLAIM_FORM"}],
        "missing_evidence": ["CLAIM_FORM"],
    }
    communication_quality = {
        "agent_id": "PY-10",
        "communication_status": "REVIEW_REQUIRED",
        "human_review_required": True,
        "contradictions": [],
        "unsupported_statements": [],
        "ambiguous_statements": [],
        "missing_information": [],
        "tone_findings": [{"phrase": "unacceptable"}],
        "grammar_findings": [],
        "source_references": [],
        "suggested_improvements": [],
        "original_draft": "Dear Taylor Synthetic-Patient, this is unacceptable for Claim CLM-SYNTH-WF-1.",
    }
    similar_dispute = {
        "agent_id": "PY-14",
        "status": "MATCHES_FOUND",
        "similar_disputes": [
            {
                "dispute_id": "PD-HIST-SYNTH-2",
                "similarity_score": 0.85,
                "matching_attributes": [{"attribute": "claim_type", "similarity": 1.0}],
            }
        ],
        "similarity_scores": [0.85],
        "matching_attributes": [
            {
                "dispute_id": "PD-HIST-SYNTH-2",
                "attributes": [{"attribute": "claim_type", "similarity": 1.0}],
            }
        ],
        "pattern_categories": [],
        "recurring_issues": [],
        "analysis_context": {},
        "historical_resolution_summary": None,
        "confidence": None,
        "recommended_actions": [],
    }
    return {
        "payload": payload,
        "dispute": dispute,
        "document": document,
        "reconciliation": reconciliation,
        "validation": validation,
        "payment_validation": payment_validation,
        "eligibility_pathway": eligibility_pathway,
        "deadline_compliance": deadline_compliance,
        "evidence_readiness": evidence_readiness,
        "communication_quality": communication_quality,
        "similar_dispute": similar_dispute,
    }


def _run_workflow_with_fixtures(fixtures, extra_state=None):
    fake_intake = SimpleNamespace(
        register=lambda payload, existing, audit_actor=None: SimpleNamespace(
            validation_errors=(),
            duplicates=(),
            dispute=dict(fixtures["dispute"]),
            duplicate_check_status="COMPLETED",
            duplicate_check_review_required=False,
        )
    )
    state = {
        "workflow_id": "wf-llm-hook-test",
        "organization_id": "00000000-0000-0000-0000-000000000001",
        "intake_payload": dict(fixtures["payload"]),
        "filename": "Taylor_Synthetic_EOB.pdf",
        "content": b"synthetic eob bytes",
        "communication_draft": "Dear Taylor Synthetic-Patient, this is unacceptable for Claim CLM-SYNTH-WF-1.",
        "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
        "errors": [],
    }
    if extra_state:
        state.update(extra_state)

    with (
        patch.object(workflow.dispute_repository, "find_existing_disputes", return_value=[]),
        patch.object(workflow.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
        patch.object(workflow.dispute_repository, "save_dispute"),
        patch.object(workflow, "DisputeIntakeAgent", return_value=fake_intake),
        patch.object(
            workflow,
            "_analyze_document_isolated",
            new=AsyncMock(return_value=dict(fixtures["document"])),
        ),
        patch.object(workflow.claim_reconciliation_agent, "run", return_value=dict(fixtures["reconciliation"])),
        patch.object(workflow.data_validation_agent, "validate", return_value=dict(fixtures["validation"])),
        patch.object(
            workflow.payment_validation_graph,
            "invoke",
            return_value={"payment_validation_result": dict(fixtures["payment_validation"])},
        ),
        patch.object(
            workflow.eligibility_pathway_agent,
            "evaluate",
            return_value=dict(fixtures["eligibility_pathway"]),
        ),
        patch.object(
            workflow.deadline_compliance_agent,
            "evaluate",
            return_value=dict(fixtures["deadline_compliance"]),
        ),
        patch.object(workflow.evidence_readiness_agent, "assess", return_value=dict(fixtures["evidence_readiness"])),
        patch.object(
            workflow.communication_quality_agent,
            "evaluate",
            return_value=dict(fixtures["communication_quality"]),
        ),
        patch.object(workflow.similar_dispute_agent, "analyze", return_value=dict(fixtures["similar_dispute"])),
        patch.object(workflow, "run_py11_for_workflow", return_value={"overall_status": "PASS", "human_review_required": False}),
        patch.object(workflow, "run_py12_for_workflow", return_value={"status": "PASS", "human_review_required": False}),
        patch.object(workflow, "run_py13_for_workflow", return_value={"priority_status": "CONFIGURED", "escalation_required": False, "human_review_required": False}),
        patch.object(workflow, "run_py15_for_workflow", return_value={"recommendation_status": "RECOMMENDED", "escalation_required": False, "human_review_required": False}),
        patch.object(workflow, "run_py16_for_workflow", return_value={"overall_status": "READY_FOR_NEXT_STAGE", "human_review_requirements": []}),
    ):
        return asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))


def test_all_five_workflow_hooks_use_openai_with_phi_redaction():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        body = json.loads(request.content.decode("utf-8"))
        schema_name = body["response_format"]["json_schema"]["name"]
        payloads = {
            "document_narrative_analysis": {
                "summary": "Synthetic EOB summary.",
                "identified_clauses": ["Emergency billing clause"],
                "narrative_discrepancies": [],
                "confidence": 0.9,
            },
            "reconciliation_explanation": {
                "summary_explanation": "Billed amount mismatch noted.",
                "discrepancy_reasons": [{"field": "billed_amount", "explanation": "Intake vs EOB differ."}],
                "suggested_focus_areas": ["Verify itemized bill"],
            },
            "evidence_narrative_interpretation": {
                "clinical_summary": "EOB submitted.",
                "coverage_context": "Out-of-network emergency claim.",
                "inconsistency_notes": [],
                "suggested_clarifications": ["Request CLAIM_FORM"],
            },
            "communication_improvement": {
                "refined_draft": "Regarding [CLAIM_REF_1], please provide supporting billing records.",
                "tone_improvements": ["Removed adversarial wording"],
                "grammar_corrections": [],
                "evidence_citations": ["document_1.pdf"],
            },
            "similarity_explanation": {
                "similarity_rationale": "Comparable professional billed-amount dispute.",
                "key_matching_factors": ["claim_type"],
                "historical_resolution_insights": ["Review fee schedule documentation."],
            },
        }
        return _openai_json_response(payloads[schema_name])

    cfg = LLMConfig(
        enabled=True,
        provider="openai",
        model="gpt-4o-mini",
        api_key="sk-synthetic-workflow-key",
        max_retries=0,
    )
    provider = OpenAIHTTPProvider(
        cfg,
        sync_transport=httpx.MockTransport(handler),
        async_transport=httpx.MockTransport(handler),
    )
    set_shared_llm_service(SharedLLMService(provider=provider, config=cfg))
    try:
        fixtures = _synthetic_workflow_fixtures()
        result = _run_workflow_with_fixtures(fixtures)
    finally:
        set_shared_llm_service(None)

    # All 5 hooks (including PY-02 single-document path) invoked OpenAI
    assert len(captured) == 5
    assert result["workflow_status"] == "COMPLETED"
    assert result["errors"] == []

    assert result["document_result"]["narrative_analysis"]["source"] == "LLM_PROVIDER"
    assert result["document_result"]["ai_enrichment"]["available"] is True
    assert result["reconciliation_result"]["discrepancy_explanation"]["source"] == "LLM_PROVIDER"
    assert result["evidence_readiness_result"]["narrative_interpretation"]["source"] == "LLM_PROVIDER"
    assert result["communication_quality_result"]["suggested_draft_improvement"]["source"] == "LLM_PROVIDER"
    assert result["communication_quality_result"]["human_review_required"] is True
    assert result["similar_dispute_result"]["similarity_explanation"]["source"] == "LLM_PROVIDER"
    assert (
        result["similar_dispute_result"]["historical_resolution_summary"]
        == "Comparable professional billed-amount dispute."
    )

    for req in captured:
        raw_body = req.content.decode("utf-8")
        for forbidden_phi in (
            "Taylor Synthetic-Patient",
            "Taylor_Synthetic_EOB",
            "MEM-SYNTH-888",
            "CLM-SYNTH-WF-1",
            "Synthetic Regional Hospital",
            "2026-09-10",
            "analyst.synthetic@payer.invalid",
        ):
            assert forbidden_phi not in raw_body


def test_openai_failure_continues_deterministic_workflow_and_records_llm_error():
    def failing_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=503, json={"error": {"message": "Upstream unavailable"}})

    cfg = LLMConfig(
        enabled=True,
        provider="openai",
        model="gpt-4o-mini",
        api_key="sk-synthetic-workflow-key",
        max_retries=0,
    )
    provider = OpenAIHTTPProvider(
        cfg,
        sync_transport=httpx.MockTransport(failing_handler),
        async_transport=httpx.MockTransport(failing_handler),
    )
    set_shared_llm_service(SharedLLMService(provider=provider, config=cfg))
    try:
        fixtures = _synthetic_workflow_fixtures()
        result = _run_workflow_with_fixtures(fixtures)
    finally:
        set_shared_llm_service(None)

    # Deterministic workflow still completes cleanly
    assert result["workflow_status"] == "COMPLETED"
    assert set(result["agent_status"].values()) == {"COMPLETED"}

    # Explicit LLM_ERROR entries recorded for all 5 affected agents
    llm_error_agents = [err["agent"] for err in result["errors"] if err["code"] == "LLM_ERROR"]
    assert llm_error_agents == ["PY-02", "PY-03", "PY-09", "PY-10", "PY-14"]

    # AI enrichment explicitly marked unavailable; never reported as successful AI
    for key in (
        "document_result",
        "reconciliation_result",
        "evidence_readiness_result",
        "communication_quality_result",
        "similar_dispute_result",
    ):
        assert result[key]["ai_enrichment"]["available"] is False
        assert result[key]["ai_enrichment"]["status"] == "UNAVAILABLE"
        assert result[key]["ai_enrichment"]["error_code"] == "LLM_ERROR"

    # PY-14 does not populate resolution summary with fallback text when AI is unavailable
    assert result["similar_dispute_result"]["historical_resolution_summary"] is None
    # PY-10 preserves human review requirement and original draft
    assert result["communication_quality_result"]["human_review_required"] is True
    assert result["business_status"] in ("INCOMPLETE", "REVIEW_REQUIRED")


def test_material_llm_failure_forces_review_required_on_otherwise_passing_workflow():
    def failing_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=401, json={"error": {"message": "Unauthorized"}})

    cfg = LLMConfig(
        enabled=True,
        provider="openai",
        model="gpt-4o-mini",
        api_key="sk-synthetic-invalid",
        max_retries=0,
    )
    provider = OpenAIHTTPProvider(
        cfg,
        sync_transport=httpx.MockTransport(failing_handler),
        async_transport=httpx.MockTransport(failing_handler),
    )
    set_shared_llm_service(SharedLLMService(provider=provider, config=cfg))
    try:
        fixtures = _synthetic_workflow_fixtures()
        # Make every deterministic stage clean except PY-14 has historical matches (material)
        fixtures["document"]["review_required"] = False
        fixtures["reconciliation"] = {
            "status": "RECONCILED",
            "review_required": False,
            "comparisons": {},
            "summary": {},
        }
        fixtures["validation"] = {
            "status": "VALID",
            "is_valid": True,
            "review_required": False,
            "summary": {},
            "issues": [],
        }
        fixtures["payment_validation"] = {
            "agent_id": "PY-06",
            "status": "PASSED",
            "review_required": False,
            "summary": {},
            "comparisons": {},
            "issues": [],
        }
        fixtures["evidence_readiness"] = {
            "agent_id": "PY-09",
            "readiness_status": "READY",
            "review_required": False,
            "available_evidence": [{"document_type": "EOB"}],
            "findings": [],
            "missing_evidence": [],
        }
        fixtures["communication_quality"] = {
            "agent_id": "PY-10",
            "communication_status": "NO_DRAFT",
            "human_review_required": False,
            "contradictions": [],
            "unsupported_statements": [],
            "ambiguous_statements": [],
            "missing_information": [],
        }
        result = _run_workflow_with_fixtures(fixtures, extra_state={"communication_draft": None})
    finally:
        set_shared_llm_service(None)

    assert result["workflow_status"] == "COMPLETED"
    # PY-02 and PY-09 had clean deterministic results (non-material), PY-14 had matches (material)
    assert result["document_result"]["ai_enrichment"]["material_review_required"] is False
    assert result["evidence_readiness_result"]["ai_enrichment"]["material_review_required"] is False
    assert result["similar_dispute_result"]["ai_enrichment"]["material_review_required"] is True
    assert result["business_status"] == "REVIEW_REQUIRED"


def test_workflow_handles_llm_configuration_error_without_stopping_or_mocking():
    fixtures = _synthetic_workflow_fixtures()
    with patch.object(
        workflow,
        "get_shared_llm_service",
        side_effect=LLMConfigurationError("RAW_ENV_SENTINEL_SECRET_999 must not leak"),
    ):
        result = _run_workflow_with_fixtures(fixtures)

    assert result["workflow_status"] == "COMPLETED"
    assert set(result["agent_status"].values()) == {"COMPLETED"}
    assert all(err["code"] == "LLM_ERROR" for err in result["errors"])
    assert result["reconciliation_result"]["ai_enrichment"]["available"] is False
    assert result["reconciliation_result"]["ai_enrichment"]["provider_error_code"] == "LLM_CONFIGURATION_ERROR"
    assert "discrepancy_explanation" not in result["reconciliation_result"]
    # Static sanitized error messages only; raw exception/env text must never enter workflow errors
    assert all("RAW_ENV_SENTINEL_SECRET_999" not in err["message"] for err in result["errors"])
    assert "RAW_ENV_SENTINEL_SECRET_999" not in result["reconciliation_result"]["ai_enrichment"]["message"]
