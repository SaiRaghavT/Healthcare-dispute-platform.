"""Phase 3.1 tests for Grok primary provider configuration, failure handling, and telemetry."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest

from backend.app.core.llm import (
    EmbeddingConfig,
    GrokHTTPProvider,
    LLMConfig,
    LLMConfigurationError,
    MockEmbeddingProvider,
    MockLLMProvider,
    OpenAIEmbeddingProvider,
    SharedEmbeddingService,
    SharedLLMService,
    get_embedding_config,
    get_llm_config,
    set_shared_embedding_service,
    set_shared_llm_service,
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


@pytest.fixture(autouse=True)
def _reset_singletons():
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def _mock_grok_transport(handler):
    return httpx.MockTransport(handler)


def test_grok_is_primary_provider_when_xai_key_configured(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("XAI_API_KEY", "xai-synth-secret-key-9999")
    monkeypatch.setenv("XAI_MODEL", "grok-4.7")

    cfg = get_llm_config()
    assert cfg.enabled is True
    assert cfg.provider == "grok"
    assert cfg.model == "grok-4.7"
    assert cfg.api_key == "xai-synth-secret-key-9999"
    assert "xai-synth-secret-key-9999" not in repr(cfg)
    assert "***" in repr(cfg)

    # Separate embedding config defaults to local sentence_transformers and never reuses XAI_API_KEY
    emb_cfg = get_embedding_config()
    assert emb_cfg.provider == "sentence_transformers"
    assert emb_cfg.model == "sentence-transformers/all-MiniLM-L6-v2"
    assert emb_cfg.api_key is None

    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "openai")
    openai_emb_cfg = get_embedding_config()
    assert openai_emb_cfg.provider == "openai"
    assert openai_emb_cfg.api_key is None


def test_grok_execution_is_distinguishable_from_mock_across_py02_py10_py14():
    eob_bytes = (
        b"Explanation of Benefits\n"
        b"Claim Number: CLM-LIVE-100\n"
        b"Service Date: 2026-10-01\n"
        b"Billed Amount: $1,000.00\n"
        b"Allowed Amount: $700.00\n"
        b"Paid Amount: $560.00\n"
    )

    # 1. Mock run
    mock_chat = SharedLLMService(
        config=LLMConfig(enabled=True, provider="mock", model="mock-preidr-v1"),
        provider=MockLLMProvider(LLMConfig(enabled=True, provider="mock", model="mock-preidr-v1")),
    )
    mock_emb = SharedEmbeddingService(
        config=EmbeddingConfig(enabled=True, provider="mock", model="mock-embedding-v1", dimensions=16),
        provider=MockEmbeddingProvider(EmbeddingConfig(enabled=True, provider="mock", model="mock-embedding-v1", dimensions=16)),
    )
    set_shared_llm_service(mock_chat)
    set_shared_embedding_service(mock_emb)

    py02_mock = DocumentIntelligenceAgent().process_document("eob.txt", eob_bytes)
    py10_mock = evaluate_communication_quality(
        {
            "dispute": {"id": "DSP-1", "claimId": "CLM-LIVE-100"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "PASSED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Please review Claim CLM-LIVE-100.",
        }
    )
    py14_mock = find_similar_disputes(
        {
            "dispute": {"id": "D1", "claimType": "professional", "reason": "QPA underpayment"},
            "reconciliation_result": {"status": "MATCHED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [{"id": "H1", "claimType": "professional", "reason": "QPA underpayment"}],
            "similarity_config": {"minimum_score": 0.1},
        }
    )
    assert py02_mock["ai_execution"]["status"] == "MOCK"
    assert py02_mock["classification_method"] == "AI_MOCK"
    assert py10_mock.ai_execution["status"] == "MOCK"
    assert py14_mock.ai_execution["status"] == "MOCK"
    assert py14_mock.vector_search_metadata["status"] == "MOCK"

    # 2. HTTP Grok + OpenAI Embeddings run
    def grok_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sys_prompt = body["messages"][0]["content"]
        if "Classify the healthcare document" in sys_prompt or "document_type" in sys_prompt:
            payload: dict[str, Any] = {
                "document_type": "EOB",
                "confidence": 0.95,
                "rationale": "Document is an Explanation of Benefits.",
                "key_indicators": ["Explanation of Benefits"],
            }
        elif "extract structured healthcare claim" in sys_prompt or "extracted_fields" in sys_prompt:
            payload = {
                "extracted_fields": [
                    {"field_name": "billed_amount", "value": "1000.00", "values": [], "confidence": 0.99, "source_quote": "Billed Amount: $1,000.00"},
                    {"field_name": "allowed_amount", "value": "700.00", "values": [], "confidence": 0.99, "source_quote": "Allowed Amount: $700.00"},
                    {"field_name": "paid_amount", "value": "560.00", "values": [], "confidence": 0.99, "source_quote": "Paid Amount: $560.00"},
                ],
                "uncertainties": [],
                "overall_confidence": 0.99,
            }
        elif "quality_score" in sys_prompt:
            payload = {
                "quality_score": 88.0,
                "dimensions": [
                    {"dimension": "clarity_readability", "score": 90.0, "explanation": "Clear request."},
                    {"dimension": "professional_tone", "score": 89.0, "explanation": "Neutral tone."},
                    {"dimension": "relevance_to_dispute", "score": 88.0, "explanation": "Relevant to claim."},
                    {"dimension": "completeness", "score": 85.0, "explanation": "Contains claim ID."},
                    {"dimension": "consistency_with_dispute", "score": 88.0, "explanation": "Consistent."},
                ],
                "tone_assessment": "PROFESSIONAL",
                "identified_issues": [],
                "ambiguous_or_contradictory_statements": [],
                "suggested_improvements": [],
                "explanation": "Grok evaluated communication quality cleanly.",
                "refined_draft": None,
                "human_review_required": True,
            }
        else:
            payload = {
                "similarity_rationale": "Grok compared historical QPA dispute attributes.",
                "key_matching_factors": ["claim_type", "reason_text"],
                "historical_resolution_insights": ["Matched QPA dispute pattern."],
            }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}]},
        )

    def emb_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "data": [{"index": i, "embedding": [1.0, 0.0, 0.0]} for i, _ in enumerate(body["input"])]
            },
        )

    grok_cfg = LLMConfig(enabled=True, provider="grok", model="grok-4.7", api_key="xai-live-test", max_retries=0)
    emb_cfg = EmbeddingConfig(enabled=True, provider="openai", model="text-embedding-3-small", api_key="sk-emb-test", max_retries=0)
    set_shared_llm_service(SharedLLMService(config=grok_cfg, provider=GrokHTTPProvider(grok_cfg, sync_transport=_mock_grok_transport(grok_handler))))
    set_shared_embedding_service(SharedEmbeddingService(config=emb_cfg, provider=OpenAIEmbeddingProvider(emb_cfg, sync_transport=httpx.MockTransport(emb_handler))))

    py02_live = DocumentIntelligenceAgent().process_document("eob.txt", eob_bytes)
    py10_live = evaluate_communication_quality(
        {
            "dispute": {"id": "DSP-1", "claimId": "CLM-LIVE-100"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "PASSED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Please review Claim CLM-LIVE-100.",
        }
    )
    py14_live = find_similar_disputes(
        {
            "dispute": {"id": "D1", "claimType": "professional", "reason": "QPA underpayment"},
            "reconciliation_result": {"status": "MATCHED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [{"id": "H1", "claimType": "professional", "reason": "QPA underpayment"}],
            "similarity_config": {"minimum_score": 0.1},
        }
    )

    assert py02_live["ai_execution"]["status"] == "SUCCEEDED"
    assert py02_live["ai_execution"]["provider"] == "grok"
    assert py02_live["ai_execution"]["model"] == "grok-4.7"
    assert py02_live["classification_method"] == "AI_LLM"
    assert py02_live["extraction_method"] == "AI_LLM"
    assert py02_live["ai_enrichment"]["source"] == "LLM_PROVIDER"

    assert py10_live.ai_execution["status"] == "SUCCEEDED"
    assert py10_live.ai_execution["provider"] == "grok"
    assert py10_live.ai_enrichment["source"] == "LLM_PROVIDER"

    assert py14_live.ai_execution["status"] == "SUCCEEDED"
    assert py14_live.ai_execution["chat"]["provider"] == "grok"
    assert py14_live.ai_execution["embedding"]["provider"] == "openai"
    assert py14_live.vector_search_metadata["status"] == "SUCCEEDED"
    assert py14_live.ai_enrichment["source"] == "LLM_PROVIDER"


def test_grok_missing_credentials_api_failure_and_invalid_response_record_telemetry_safely(monkeypatch, caplog):
    caplog.set_level(logging.INFO)

    # 1. Missing XAI_API_KEY
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "grok")
    monkeypatch.setenv("XAI_MODEL", "grok-4.7")
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    with pytest.raises(LLMConfigurationError, match="LLM_API_KEY"):
        SharedLLMService(config=get_llm_config())

    py02_missing = DocumentIntelligenceAgent().process_document("eob.txt", b"Explanation of Benefits\nClaim ID: C1\n")
    py10_missing = evaluate_communication_quality(
        {
            "dispute": {"id": "DSP-1", "claimId": "C1"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "PASSED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Draft regarding C1.",
        }
    )
    py14_missing = find_similar_disputes(
        {
            "dispute": {"id": "D1", "claimType": "professional", "reason": "QPA review"},
            "reconciliation_result": {"status": "MATCHED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [{"id": "H1", "claimType": "professional", "reason": "QPA review"}],
            "similarity_config": {"minimum_score": 0.1},
        }
    )
    assert py02_missing["ai_execution"]["status"] == "CREDENTIALS_MISSING"
    assert py02_missing["ai_execution"]["provider"] == "grok"
    assert py10_missing.ai_execution["status"] == "CREDENTIALS_MISSING"
    assert py10_missing.ai_execution["provider"] == "grok"
    assert py14_missing.vector_search_metadata["status"] == "CREDENTIALS_MISSING"
    assert py14_missing.ai_execution["chat"]["provider"] == "grok"

    # 2. HTTP 403 permission-denied (xAI team without credits/licenses)
    secret_key = "xai-super-secret-do-not-log-1234"
    grok_cfg = LLMConfig(enabled=True, provider="grok", model="grok-4.7", api_key=secret_key, max_retries=0)

    def forbidden_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"code": "permission-denied", "error": "Your newly created team doesn't have any credits or licenses yet."},
        )

    set_shared_llm_service(SharedLLMService(config=grok_cfg, provider=GrokHTTPProvider(grok_cfg, sync_transport=_mock_grok_transport(forbidden_handler))))

    py02_403 = DocumentIntelligenceAgent().process_document("eob.txt", b"Explanation of Benefits\nPatient: Jane Secret\n")
    py10_403 = evaluate_communication_quality(
        {
            "dispute": {"id": "DSP-1", "claimId": "C1"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "PASSED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Draft regarding C1.",
        }
    )
    py14_403 = find_similar_disputes(
        {
            "dispute": {"id": "D1", "claimType": "professional", "reason": "QPA review"},
            "reconciliation_result": {"status": "MATCHED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [{"id": "H1", "claimType": "professional", "reason": "QPA review"}],
            "similarity_config": {"minimum_score": 0.1},
        }
    )

    for exec_meta in (
        py02_403["ai_classification"],
        py02_403["ai_extraction"],
        py10_403.ai_execution,
        py14_403.ai_execution["chat"],
    ):
        assert exec_meta["executed"] is False
        assert exec_meta["status"] == "FAILED"
        assert exec_meta["provider"] == "grok"
        assert exec_meta["model"] == "grok-4.7"
        assert exec_meta["latency_ms"] is not None
        assert exec_meta["error_code"] == "LLM_AUTH_ERROR"

    assert py14_403.similarity_explanation["provider"] == "grok"
    assert py14_403.similarity_explanation["model"] == "grok-4.7"
    assert py14_403.similarity_explanation["latency_ms"] is not None

    # 3. Invalid JSON response from Grok -> INVALID_RESPONSE
    def bad_json_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "not valid json"}}]},
        )

    set_shared_llm_service(SharedLLMService(config=grok_cfg, provider=GrokHTTPProvider(grok_cfg, sync_transport=_mock_grok_transport(bad_json_handler))))
    py02_bad = DocumentIntelligenceAgent().process_document("eob.txt", b"Explanation of Benefits\nClaim ID: C1\n")
    py10_bad = evaluate_communication_quality(
        {
            "dispute": {"id": "DSP-1", "claimId": "C1"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "PASSED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Draft regarding C1.",
        }
    )
    py14_bad = find_similar_disputes(
        {
            "dispute": {"id": "D1", "claimType": "professional", "reason": "QPA review"},
            "reconciliation_result": {"status": "MATCHED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "historical_disputes": [{"id": "H1", "claimType": "professional", "reason": "QPA review"}],
            "similarity_config": {"minimum_score": 0.1},
        }
    )
    assert py02_bad["ai_execution"]["status"] == "INVALID_RESPONSE"
    assert py02_bad["ai_execution"]["error_code"] == "LLM_SCHEMA_ERROR"
    assert py02_bad["ai_execution"]["latency_ms"] is not None
    assert py10_bad.ai_execution["status"] == "INVALID_RESPONSE"
    assert py10_bad.ai_execution["latency_ms"] is not None
    assert py14_bad.ai_execution["chat"]["status"] == "INVALID_RESPONSE"
    assert py14_bad.ai_execution["chat"]["latency_ms"] is not None

    # Confirm API key and raw PHI never appear in logs
    assert secret_key not in caplog.text
    assert "Jane Secret" not in caplog.text
