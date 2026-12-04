"""Comprehensive verification suite for Mandatory AI Integration across PY-02, PY-10, PY-14."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from backend.app.core.llm import (
    EmbeddingConfig,
    GrokHTTPProvider,
    LLMConfig,
    LLMConfigurationError,
    LLMProviderError,
    MockLLMProvider,
    OpenAIEmbeddingProvider,
    OpenAIHTTPProvider,
    SharedEmbeddingService,
    SharedLLMService,
    get_embedding_config,
    get_llm_config,
    set_shared_embedding_service,
    set_shared_llm_service,
)
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.agents.communication_quality_agent import (
    CommunicationQualityAgent,
)
from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    DocumentIntelligenceAgent,
)
from backend.app.modules.payer_preidr.services.communication_quality_service import (
    evaluate_communication_quality,
)
from backend.app.modules.payer_preidr.services.similar_dispute_service import (
    find_similar_disputes,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph
from backend.app.modules.payer_preidr.repositories import workflow_repository


@pytest.fixture(autouse=True)
def _reset_ai_singletons():
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def _openai_chat_transport(payload_factory):
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(
            {
                "url": str(request.url),
                "headers": {k.lower(): v for k, v in request.headers.items()},
                "body": body,
            }
        )
        content_obj = payload_factory(body, len(captured))
        return httpx.Response(
            200,
            json={
                "id": f"chatcmpl-test-{len(captured)}",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(content_obj),
                            "refusal": None,
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    return httpx.MockTransport(handler), captured


def _openai_embeddings_transport(vector_map_or_fn):
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(
            {
                "url": str(request.url),
                "headers": {k.lower(): v for k, v in request.headers.items()},
                "body": body,
            }
        )
        inputs = body["input"]
        vectors = vector_map_or_fn(inputs) if callable(vector_map_or_fn) else vector_map_or_fn
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": body.get("model", "text-embedding-3-small"),
                "data": [
                    {"object": "embedding", "index": idx, "embedding": vec}
                    for idx, vec in enumerate(vectors)
                ],
            },
        )

    return httpx.MockTransport(handler), captured


# ---------------------------------------------------------------------------
# 1. Configurable Provider Architecture (OpenAI, Grok/xAI, Embeddings, Errors)
# ---------------------------------------------------------------------------


def test_env_provider_selection_supports_openai_and_grok_and_separate_embeddings(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "xai")
    monkeypatch.setenv("XAI_API_KEY", "xai-test-key-should-not-leak")
    monkeypatch.setenv("XAI_MODEL", "grok-3-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-emb-key")
    monkeypatch.setenv("LLM_EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_EMBEDDING_ENABLED", raising=False)

    chat_cfg = get_llm_config()
    assert chat_cfg.provider == "grok"
    assert chat_cfg.model == "grok-3-mini"
    assert chat_cfg.api_key == "xai-test-key-should-not-leak"

    # Separate embedding config resolves OpenAI credentials automatically without assuming Grok supports OpenAI embeddings
    emb_cfg = get_embedding_config()
    assert emb_cfg.enabled is True
    assert emb_cfg.provider == "openai"
    assert emb_cfg.api_key == "sk-openai-emb-key"
    assert emb_cfg.model == "text-embedding-3-small"


def test_missing_provider_credentials_raise_explicit_configuration_errors(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "grok")
    monkeypatch.setenv("LLM_MODEL", "grok-3-mini")
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(LLMConfigurationError, match="must be set"):
        SharedLLMService(config=get_llm_config())

    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "openai")
    monkeypatch.setenv("LLM_EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_EMBEDDING_API_KEY", raising=False)
    with pytest.raises(LLMConfigurationError, match="must be set"):
        SharedEmbeddingService(config=get_embedding_config())


def test_grok_http_provider_omits_openai_org_headers_and_validates_structured_json(caplog):
    caplog.set_level(logging.INFO)
    transport, captured = _openai_chat_transport(
        lambda _body, _call: {
            "document_type": "EOB",
            "confidence": 0.96,
            "rationale": "Explanation of Benefits amounts and claim identifiers present.",
            "key_indicators": ["Explanation of Benefits", "Allowed Amount"],
        }
    )
    cfg = LLMConfig(
        enabled=True,
        provider="grok",
        model="grok-3-mini",
        api_key="xai-secret-token-value",
        openai_org_id="org-should-not-be-sent",
        openai_project_id="proj-should-not-be-sent",
        data_policy="STRICT_PHI_REDACTED",
        baa_approved=True,
    )
    provider = GrokHTTPProvider(cfg, sync_transport=transport)
    svc = SharedLLMService(config=cfg, provider=provider)
    res = svc.classify_document_ai_sync(
        filename="eob.txt",
        document_text="Explanation of Benefits\nMember ID: MEM-PHI-777\nBilled Amount: $1500.00",
    )

    assert res.llm_status == "SUCCEEDED"
    assert res.provider == "grok"
    assert res.model == "grok-3-mini"
    assert res.document_type == "EOB"
    assert res.redaction_applied is True
    assert len(captured) == 1
    assert captured[0]["url"] == "https://api.x.ai/v1/chat/completions"
    assert "openai-organization" not in captured[0]["headers"]
    assert "openai-project" not in captured[0]["headers"]
    assert captured[0]["body"]["response_format"]["type"] == "json_object"
    assert "MEM-PHI-777" not in captured[0]["body"]["messages"][1]["content"]
    assert "xai-secret-token-value" not in caplog.text
    assert "MEM-PHI-777" not in caplog.text


def test_http_provider_retries_503_and_handles_invalid_json_safely():
    attempts = {"count": 0}

    def retry_then_bad_json(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, json={"error": {"message": "Temporarily unavailable"}})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{not-valid-json", "refusal": None}}]},
        )

    cfg = LLMConfig(
        enabled=True,
        provider="openai",
        model="gpt-4o-mini",
        api_key="sk-test-123",
        max_retries=1,
        data_policy="STRICT_PHI_REDACTED",
        baa_approved=True,
    )
    provider = OpenAIHTTPProvider(cfg, sync_transport=httpx.MockTransport(retry_then_bad_json))
    svc = SharedLLMService(config=cfg, provider=provider)
    res = svc.classify_document_ai_sync(filename="eob.txt", document_text="Explanation of Benefits")

    assert attempts["count"] == 2
    assert res.llm_status == "UNAVAILABLE"
    assert res.ai_enrichment_available is False
    assert res.error_code == "LLM_SCHEMA_ERROR"


# ---------------------------------------------------------------------------
# 2. PY-02 Mandatory AI Pipeline (OpenAI + Grok, Anti-Hallucination, Failure)
# ---------------------------------------------------------------------------


def test_py02_executes_real_http_classification_extraction_and_source_validation(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-py02-test")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")

    eob_text = (
        b"Explanation of Benefits\n"
        b"Claim Number: CLM-AI-4242\n"
        b"Member ID: MEM-PHI-888\n"
        b"Provider NPI: 1234567893\n"
        b"Date of Service: 2026-10-15\n"
        b"Billed Amount: $1,500.00\n"
        b"Allowed Amount: $1,200.00\n"
        b"Paid Amount: $900.00\n"
        b"Diagnosis: J18.9\n"
        b"Procedure Code: 99213\n"
    )

    def responder(body, _call):
        schema_name = body.get("response_format", {}).get("json_schema", {}).get("name")
        if schema_name == "ai_document_classification":
            return {
                "document_type": "EOB",
                "confidence": 0.97,
                "rationale": "Explanation of Benefits with claim and financial lines.",
                "key_indicators": ["Explanation of Benefits", "Billed Amount", "Paid Amount"],
            }
        # Echo back tokenized placeholders from the redacted prompt to verify local detokenization!
        prompt_text = body["messages"][1]["content"]
        return {
            "extracted_fields": [
                {"field_name": "claim_id", "value": "[CLAIM_REF_1]" if "[CLAIM_REF_1]" in prompt_text else "CLM-AI-4242", "values": [], "confidence": 0.98, "source_quote": "Claim Number: [CLAIM_REF_1]" if "[CLAIM_REF_1]" in prompt_text else "Claim Number: CLM-AI-4242"},
                {"field_name": "member_id", "value": "[MEMBER_REF_1]" if "[MEMBER_REF_1]" in prompt_text else "MEM-PHI-888", "values": [], "confidence": 0.96, "source_quote": "Member ID: [MEMBER_REF_1]" if "[MEMBER_REF_1]" in prompt_text else "Member ID: MEM-PHI-888"},
                {"field_name": "provider_id", "value": "1234567893", "values": [], "confidence": 0.96, "source_quote": "Provider NPI: 1234567893"},
                {"field_name": "service_date", "value": "[DATE_REF_1]" if "[DATE_REF_1]" in prompt_text else "2026-10-15", "values": [], "confidence": 0.97, "source_quote": "Date of Service: [DATE_REF_1]" if "[DATE_REF_1]" in prompt_text else "Date of Service: 2026-10-15"},
                {"field_name": "billed_amount", "value": "1500.00", "values": [], "confidence": 0.99, "source_quote": "Billed Amount: $1,500.00"},
                {"field_name": "allowed_amount", "value": "1200.00", "values": [], "confidence": 0.99, "source_quote": "Allowed Amount: $1,200.00"},
                {"field_name": "paid_amount", "value": "900.00", "values": [], "confidence": 0.99, "source_quote": "Paid Amount: $900.00"},
                {"field_name": "diagnosis_codes", "value": None, "values": ["J18.9"], "confidence": 0.95, "source_quote": "Diagnosis: J18.9"},
                {"field_name": "procedure_codes", "value": None, "values": ["99213"], "confidence": 0.95, "source_quote": "Procedure Code: 99213"},
            ],
            "uncertainties": [],
            "overall_confidence": 0.97,
        }

    transport, captured = _openai_chat_transport(responder)
    cfg = get_llm_config()
    svc = SharedLLMService(config=cfg, provider=OpenAIHTTPProvider(cfg, sync_transport=transport))
    set_shared_llm_service(svc)

    res = DocumentIntelligenceAgent().process_document(filename="real_eob.txt", content=eob_text)

    assert len(captured) == 2
    assert res["document_type"] == "EOB"
    assert res["status"] == "FIELDS_EXTRACTED"
    assert res["review_required"] is False
    assert res["extracted_fields"]["claim_id"] == "CLM-AI-4242"
    assert res["extracted_fields"]["member_id"] == "MEM-PHI-888"
    assert res["extracted_fields"]["service_date"] == "2026-10-15"
    assert res["extracted_fields"]["billed_amount"] == 1500.0
    assert res["extracted_fields"]["diagnosis_codes"] == ["J18.9"]
    assert res["ai_execution"]["mandatory"] is True
    assert res["ai_execution"]["executed"] is True
    assert res["ai_execution"]["status"] == "SUCCEEDED"
    assert res["ai_classification"]["status"] == "SUCCEEDED"
    assert res["ai_extraction"]["status"] == "SUCCEEDED"
    assert res["source_references"]
    # Verify raw PHI member ID was never transmitted to OpenAI HTTP transport
    assert all("MEM-PHI-888" not in c["body"]["messages"][1]["content"] for c in captured)


def test_py02_rejects_hallucinated_ai_values_not_present_in_source():
    def responder(body, _call):
        schema_name = body.get("response_format", {}).get("json_schema", {}).get("name")
        if schema_name == "ai_document_classification":
            return {
                "document_type": "EOB",
                "confidence": 0.95,
                "rationale": "EOB detected.",
                "key_indicators": ["Explanation of Benefits"],
            }
        return {
            "extracted_fields": [
                {"field_name": "claim_id", "value": "CLM-9999-HALLUCINATED", "values": [], "confidence": 0.99, "source_quote": "Claim Number: CLM-9999-HALLUCINATED"},
                {"field_name": "billed_amount", "value": "99999.00", "values": [], "confidence": 0.99, "source_quote": "Billed Amount: $99,999.00"},
            ],
            "uncertainties": [],
            "overall_confidence": 0.95,
        }

    cfg = LLMConfig(enabled=True, provider="openai", model="gpt-4o-mini", api_key="sk-hal", data_policy="STRICT_PHI_REDACTED", baa_approved=True)
    transport, _ = _openai_chat_transport(responder)
    set_shared_llm_service(SharedLLMService(config=cfg, provider=OpenAIHTTPProvider(cfg, sync_transport=transport)))

    res = DocumentIntelligenceAgent().process_document(
        filename="real_eob.txt",
        content=b"Explanation of Benefits\nClaim Number: CLM-REAL-1\nDate of Service: 2026-10-15\nBilled Amount: $500.00\n",
    )

    assert res["status"] == "NEEDS_MANUAL_REVIEW"
    assert res["review_required"] is True
    assert res["extracted_fields"].get("billed_amount") != 99999.0
    assert any("source text" in r.lower() or "hallucination" in r.lower() for r in res["review_reasons"])


def test_py02_fails_explicitly_without_claiming_ai_success_when_credentials_missing_or_timeout(monkeypatch):
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)

    res_missing = DocumentIntelligenceAgent().process_document(
        filename="eob.txt",
        content=b"Explanation of Benefits\nClaim Number: CLM-1\nBilled Amount: $100.00",
    )
    assert res_missing["status"] == "NEEDS_MANUAL_REVIEW"
    assert res_missing["review_required"] is True
    assert res_missing["ai_execution"]["executed"] is False
    assert res_missing["ai_execution"]["status"] == "CREDENTIALS_MISSING"
    assert res_missing["ai_enrichment"]["available"] is False

    # Now simulate HTTP timeout error
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Simulated HTTP timeout")

    cfg = LLMConfig(enabled=True, provider="grok", model="grok-3-mini", api_key="xai-t", max_retries=0, data_policy="STRICT_PHI_REDACTED", baa_approved=True)
    set_shared_llm_service(SharedLLMService(config=cfg, provider=GrokHTTPProvider(cfg, sync_transport=httpx.MockTransport(timeout_handler))))

    res_timeout = DocumentIntelligenceAgent().process_document(
        filename="eob.txt",
        content=b"Explanation of Benefits\nClaim Number: CLM-1\nBilled Amount: $100.00",
    )
    assert res_timeout["status"] == "NEEDS_MANUAL_REVIEW"
    assert res_timeout["review_required"] is True
    assert res_timeout["ai_execution"]["executed"] is False
    assert res_timeout["ai_execution"]["status"] == "FAILED"
    assert res_timeout["ai_classification"]["error_code"] == "LLM_TIMEOUT"


# ---------------------------------------------------------------------------
# 3. PY-10 Mandatory AI Communication Quality
# ---------------------------------------------------------------------------


def test_py10_evaluates_communication_with_ai_dimensions_and_never_auto_approves():
    def responder(_body, _call):
        return {
            "quality_score": 72.5,
            "dimensions": [
                {"dimension": "clarity_readability", "score": 78.0, "explanation": "Clear subject, ambiguous deadline."},
                {"dimension": "professional_tone", "score": 68.0, "explanation": "Slightly confrontational demand phrasing."},
                {"dimension": "relevance_to_dispute", "score": 85.0, "explanation": "Addresses billed/allowed variance."},
                {"dimension": "completeness", "score": 65.0, "explanation": "Missing QPA methodology appendix reference."},
                {"dimension": "consistency_with_dispute", "score": 66.5, "explanation": "Draft paid figure differs from EOB."},
            ],
            "tone_assessment": "CONTAINS_CONFRONTATIONAL_TONE",
            "identified_issues": [
                {"category": "COMPLETENESS_GAP", "severity": "HIGH", "quote": "pay immediately", "explanation": "Omits formal IDR open negotiation timeline."}
            ],
            "ambiguous_or_contradictory_statements": [
                {"category": "AMBIGUITY", "severity": "MEDIUM", "quote": "respond soon", "explanation": "No calendar deadline specified."}
            ],
            "suggested_improvements": [
                "Specify the 30-business-day Open Negotiation window explicitly.",
                "Align quoted paid amount with verified EOB figures ($900.00).",
            ],
            "explanation": "AI detected missing QPA annex and vague timing requiring human revision.",
            "refined_draft": "Dear Provider, regarding Claim CLM-77: please review the $900.00 paid figure within 15 business days.",
            "human_review_required": True,
        }

    cfg = LLMConfig(enabled=True, provider="grok", model="grok-3-mini", api_key="xai-py10", data_policy="STRICT_PHI_REDACTED", baa_approved=True)
    transport, captured = _openai_chat_transport(responder)
    set_shared_llm_service(SharedLLMService(config=cfg, provider=GrokHTTPProvider(cfg, sync_transport=transport)))

    res = evaluate_communication_quality(
        {
            "dispute": {"id": "PD-PY10-1", "claimId": "CLM-77", "billedAmount": 1500, "allowedAmount": 1200, "paidAmount": 900},
            "reconciliation_result": {"status": "RECONCILED"},
            "validation_result": {"status": "VALID"},
            "payment_validation_result": {"status": "PASSED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "You must pay immediately and respond soon for Claim CLM-77 billed at $1500.",
        }
    )

    assert len(captured) == 1
    assert res.human_review_required is True
    assert res.communication_status == "REVIEW_REQUIRED"
    assert res.quality_score == 72.5
    assert len(res.evaluation_dimensions) == 5
    assert res.identified_issues[0]["category"] == "COMPLETENESS_GAP"
    assert any(item.get("source") == "AI_LLM" for item in res.ambiguous_statements)
    assert res.suggested_draft_improvement is not None
    assert res.ai_execution is not None and res.ai_execution["status"] == "SUCCEEDED"
    assert res.ai_enrichment is not None and res.ai_enrichment["available"] is True


def test_py10_fails_explicitly_when_ai_missing_or_fails():
    res = evaluate_communication_quality(
        {
            "dispute": {"id": "PD-PY10-2", "claimId": "CLM-78"},
            "reconciliation_result": {"status": "RECONCILED"},
            "validation_result": {"status": "VALID"},
            "payment_validation_result": {"status": "PASSED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Draft regarding Claim CLM-78.",
        }
    )

    assert res.human_review_required is True
    assert res.ai_execution is not None
    assert res.ai_execution["executed"] is False
    assert res.ai_execution["status"] == "CREDENTIALS_MISSING"
    assert res.ai_enrichment is not None and res.ai_enrichment["available"] is False


# ---------------------------------------------------------------------------
# 4. PY-14 Mandatory AI Embeddings + Similarity Explanation + No Fabrication
# ---------------------------------------------------------------------------


def test_py14_combines_vector_embeddings_with_chat_explanation_and_cache_reuse():
    # Embeddings for current ("D-CURR"), match ("H-ER"), and distant ("H-DENT")
    def embed_fn(inputs):
        out = []
        for text in inputs:
            if "emergency room 99285" in text.lower():
                out.append([1.0, 0.0, 0.0])
            elif "preventive dental d0120" in text.lower():
                out.append([0.0, 1.0, 0.0])
            else:
                out.append([0.95, 0.05, 0.0])
        return out

    emb_transport, emb_calls = _openai_embeddings_transport(embed_fn)
    emb_cfg = EmbeddingConfig(enabled=True, provider="openai", model="text-embedding-3-small", api_key="sk-emb", data_policy="STRICT_PHI_REDACTED", baa_approved=True)
    set_shared_embedding_service(SharedEmbeddingService(config=emb_cfg, provider=OpenAIEmbeddingProvider(emb_cfg, sync_transport=emb_transport)))

    chat_transport, chat_calls = _openai_chat_transport(
        lambda _body, _c: {
            "similarity_rationale": "Both involve emergency CPT 99285 out-of-network QPA disputes.",
            "key_matching_factors": ["CPT 99285", "Out-of-network QPA methodology"],
            "historical_resolution_insights": ["Settled near 78% of billed charge."],
        }
    )
    chat_cfg = LLMConfig(enabled=True, provider="grok", model="grok-3-mini", api_key="xai-chat", data_policy="STRICT_PHI_REDACTED", baa_approved=True)
    set_shared_llm_service(SharedLLMService(config=chat_cfg, provider=GrokHTTPProvider(chat_cfg, sync_transport=chat_transport)))

    result = find_similar_disputes(
        {
            "dispute": {
                "id": "D-CURR",
                "claimId": "CLM-E-1",
                "member": "MEM-SECRET-PATIENT",
                "provider": "Metro Emergency",
                "claimType": "emergency",
                "reason": "Emergency room 99285 QPA shortfall",
                "amount": 1200,
                "billedAmount": 2500,
                "allowedAmount": 1300,
                "paidAmount": 1300,
                "claim": {"procedureCodes": ["99285"], "diagnosisCodes": ["R07.9"]},
            },
            "reconciliation_result": {"status": "RECONCILED"},
            "payment_validation_result": {"status": "PASSED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [
                {
                    "id": "H-ER",
                    "provider": "Metro Emergency",
                    "claimType": "emergency",
                    "reason": "Emergency room 99285 QPA shortfall",
                    "amount": 1150,
                    "status": "SETTLED",
                    "claim": {"procedureCodes": ["99285"], "diagnosisCodes": ["R07.9"]},
                },
                {
                    "id": "H-DENT",
                    "provider": "Downtown Dental",
                    "claimType": "dental",
                    "reason": "Preventive dental D0120 fee dispute",
                    "amount": 150,
                    "status": "CLOSED",
                    "claim": {"procedureCodes": ["D0120"], "diagnosisCodes": ["Z01.2"]},
                },
            ],
            "similarity_config": {
                "minimum_score": 0.25,
            },
        }
    )

    assert len(emb_calls) == 1
    assert len(chat_calls) == 1
    # Verify PHI member name never leaked into embeddings API request
    assert all("MEM-SECRET-PATIENT" not in txt for txt in emb_calls[0]["body"]["input"])
    # Verify real historical dispute IDs only and H-ER ranked first
    returned_ids = [item["dispute_id"] for item in result.similar_disputes]
    assert set(returned_ids) <= {"H-ER", "H-DENT"}
    assert returned_ids[0] == "H-ER"
    assert result.similar_disputes[0]["vector_similarity"] > 0.9
    assert result.ai_execution is not None and result.ai_execution["status"] == "SUCCEEDED"
    assert result.vector_search_metadata["generated_vectors"] == 3
    assert result.review_required is False

    # Now re-run passing cached embeddings for H-ER -> verifies cache hit skips re-embedding H-ER!
    cached_vec_her = [0.95, 0.05, 0.0]
    from backend.app.modules.payer_preidr.services.similar_dispute_service import (
        _build_dispute_embedding_text,
        _compute_content_hash,
    )

    h_er_hash = _compute_content_hash(
        _build_dispute_embedding_text(
            {
                "id": "H-ER",
                "provider": "Metro Emergency",
                "claimType": "emergency",
                "reason": "Emergency room 99285 QPA shortfall",
                "amount": 1150,
                "status": "SETTLED",
                "claim": {"procedureCodes": ["99285"], "diagnosisCodes": ["R07.9"]},
            }
        )
    )
    emb_calls.clear()
    cached_res = find_similar_disputes(
        {
            "dispute": {
                "id": "D-CURR",
                "provider": "Metro Emergency",
                "claimType": "emergency",
                "reason": "Emergency room 99285 QPA shortfall",
                "claim": {"procedureCodes": ["99285"], "diagnosisCodes": ["R07.9"]},
            },
            "reconciliation_result": {"status": "RECONCILED"},
            "payment_validation_result": {"status": "PASSED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [
                {
                    "id": "H-ER",
                    "provider": "Metro Emergency",
                    "claimType": "emergency",
                    "reason": "Emergency room 99285 QPA shortfall",
                    "amount": 1150,
                    "status": "SETTLED",
                    "claim": {"procedureCodes": ["99285"], "diagnosisCodes": ["R07.9"]},
                }
            ],
            "historical_embeddings": {
                "H-ER": {"content_hash": h_er_hash, "embedding": cached_vec_her}
            },
            "similarity_config": {"minimum_score": 0.25},
        }
    )
    assert cached_res.vector_search_metadata["cached_vectors"] == 1
    assert cached_res.vector_search_metadata["generated_vectors"] == 1


def test_py14_never_fabricates_history_and_reports_embedding_failure():
    empty_res = find_similar_disputes(
        {
            "dispute": {"id": "D-EMPTY", "claimType": "emergency", "reason": "Test"},
            "reconciliation_result": {"status": "RECONCILED"},
            "payment_validation_result": {"status": "PASSED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [],
        }
    )
    assert empty_res.status == "INSUFFICIENT_DATA"
    assert empty_res.similar_disputes == []

    # With historical disputes but missing embedding credentials -> explicit CREDENTIALS_MISSING
    fail_res = find_similar_disputes(
        {
            "dispute": {"id": "D-NO-KEY", "claimType": "emergency", "reason": "Emergency 99285"},
            "reconciliation_result": {"status": "RECONCILED"},
            "payment_validation_result": {"status": "PASSED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [
                {"id": "H-REAL-1", "claimType": "emergency", "reason": "Emergency 99285"}
            ],
        }
    )
    assert fail_res.review_required is True
    assert fail_res.ai_execution is not None
    assert fail_res.ai_execution["executed"] is False
    assert fail_res.ai_execution["status"] == "CREDENTIALS_MISSING"
    assert fail_res.ai_enrichment is not None and fail_res.ai_enrichment["available"] is False


# ---------------------------------------------------------------------------
# 5. LangGraph Checkpoint & Recovery Preserved on AI Failure -> Recovery
# ---------------------------------------------------------------------------


def test_workflow_checkpoint_and_recovery_preserves_ai_failure_state_then_succeeds(monkeypatch):
    checkpoints: dict[str, dict[str, Any]] = {}
    audit_log: list[str] = []
    workflow_id = str(uuid4())
    org_id = "00000000-0000-0000-0000-0000000000a9"

    def save_cp(**kwargs):
        wf_id = str(kwargs.get("execution_id") or workflow_id)
        st = kwargs.get("state")
        checkpoints[wf_id] = copy.deepcopy(st)
        audit_log.append(str(kwargs.get("stage") or ""))

    base_state = {
        "workflow_id": workflow_id,
        "organization_id": org_id,
        "audit_actor": "qa-reviewer",
        "lease_token": str(uuid4()),
        "trace_id": str(uuid4()),
        "intake_payload": {
            "claimId": "CLM-AI-CP-1",
            "provider": "Checkpoint Clinic",
            "member": "MEM-CP-1",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-11-01",
            "assignedUser": "Analyst",
            "deadline": "2027-01-01",
            "amount": "300.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "900.00",
            "reason": "Underpayment relative to QPA",
        },
        "filename": "eob.txt",
        "content": (
            b"Explanation of Benefits\nClaim Number: CLM-AI-CP-1\nMember ID: MEM-CP-1\n"
            b"Date of Service: 2026-10-15\nBilled Amount: $1,500.00\nAllowed Amount: $1,200.00\nPaid Amount: $900.00\n"
        ),
        "communication_draft": "Claim CLM-AI-CP-1 billed $1,500.00 with $900.00 paid; please review.",
        "historical_disputes": [
            {"id": "H-CP-1", "claimType": "professional", "reason": "Underpayment relative to QPA"}
        ],
        "agent_status": {f"PY-{i:02d}": "PENDING" for i in range(1, 17)},
        "errors": [],
    }

    with (
        patch.object(preidr_workflow_graph.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
        patch.object(preidr_workflow_graph.dispute_repository, "find_existing_disputes", return_value=[]),
        patch.object(preidr_workflow_graph.dispute_repository, "save_dispute", return_value=None),
        patch.object(preidr_workflow_graph.dispute_repository, "find_historical_disputes", return_value=[{"id": "H-CP-1", "claimType": "professional", "reason": "Underpayment relative to QPA"}]),
        patch.object(preidr_workflow_graph.dispute_repository, "get_dispute_embeddings", return_value={}),
        patch.object(preidr_workflow_graph.dispute_repository, "upsert_dispute_embeddings", return_value=None),
        patch.object(workflow_repository, "checkpoint", side_effect=save_cp),
    ):
        # Run 1: No AI credentials -> checkpoints succeed, AI failures recorded cleanly
        res_unconfigured = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(copy.deepcopy(base_state))
        )
        assert res_unconfigured["document_result"]["ai_execution"]["status"] == "CREDENTIALS_MISSING"
        assert res_unconfigured["communication_quality_result"]["ai_execution"]["status"] == "CREDENTIALS_MISSING"
        assert res_unconfigured["similar_dispute_result"]["ai_execution"]["status"] == "CREDENTIALS_MISSING"
        assert any(err.get("agent") == "PY-02" for err in res_unconfigured["errors"])
        assert any(err.get("agent") == "PY-10" for err in res_unconfigured["errors"])
        assert any(err.get("agent") == "PY-14" for err in res_unconfigured["errors"])

        # Handoff payload cleanly carries all three AI sections for CRM workspace
        handoff = build_handoff_payload(
            handoff_id=f"hoff-{workflow_id}",
            dispute=res_unconfigured["dispute"],
            organization_id=org_id,
            payer_name="Checkpoint Payer",
            source_event="PREIDR_WORKFLOW_COMPLETED",
            workflow_execution_id=workflow_id,
            workflow_state=res_unconfigured,
            workflow_status=res_unconfigured.get("workflow_status"),
            errors=res_unconfigured.get("errors"),
        )
        assert handoff.business_status in ("INCOMPLETE", "REVIEW_REQUIRED")
        assert handoff.outputs.py02_document is not None
        assert handoff.outputs.py02_document["review_required"] is True
        assert handoff.outputs.py10_communication_quality is not None
        assert handoff.outputs.py10_communication_quality["human_review_required"] is True
        assert handoff.outputs.py14_similar_disputes is not None
        assert handoff.outputs.py14_similar_disputes["review_required"] is True

        # Run 2: Enable mock AI & resume from checkpoint without duplicating prior completed nodes
        monkeypatch.setenv("LLM_ENABLED", "true")
        monkeypatch.setenv("LLM_PROVIDER", "mock")
        monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
        monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
        set_shared_llm_service(SharedLLMService(config=LLMConfig(enabled=True, provider="mock")))
        set_shared_embedding_service(SharedEmbeddingService(config=EmbeddingConfig(enabled=True, provider="mock")))
        resumed_input = copy.deepcopy(res_unconfigured)
        resumed_input["errors"] = []
        resumed_input["agent_status"] = {
            **res_unconfigured["agent_status"],
            "PY-02": "PENDING",
            "PY-03": "PENDING",
            "PY-10": "PENDING",
            "PY-14": "PENDING",
        }
        res_recovered = asyncio.run(
            preidr_workflow_graph.preidr_workflow_graph.ainvoke(resumed_input)
        )
        assert res_recovered["document_result"]["ai_execution"]["executed"] is True
        assert res_recovered["communication_quality_result"]["ai_execution"]["executed"] is True
        assert res_recovered["similar_dispute_result"]["ai_execution"]["executed"] is True
