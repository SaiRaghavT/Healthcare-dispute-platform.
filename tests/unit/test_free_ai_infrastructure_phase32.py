"""Phase 3.2 unit tests for Groq Free API and local Sentence Transformers infrastructure."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import numpy as np
import pytest

from backend.app.core.llm import (
    EmbeddingConfig,
    GroqHTTPProvider,
    LLMConfig,
    LLMConfigurationError,
    LLMProviderError,
    LocalSentenceTransformerEmbeddingProvider,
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
    _build_dispute_embedding_text,
    _compute_content_hash,
    find_similar_disputes,
)


@pytest.fixture(autouse=True)
def _reset_ai():
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


def test_groq_and_local_embeddings_selected_without_paid_keys(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_synth_test_key_should_not_leak")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("LOCAL_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")

    chat_cfg = get_llm_config()
    assert chat_cfg.enabled is True
    assert chat_cfg.provider == "groq"
    assert chat_cfg.model == "openai/gpt-oss-120b"
    assert chat_cfg.api_key == "gsk_synth_test_key_should_not_leak"
    assert "gsk_synth_test_key_should_not_leak" not in repr(chat_cfg)

    emb_cfg = get_embedding_config()
    assert emb_cfg.enabled is True
    assert emb_cfg.provider == "sentence_transformers"
    assert emb_cfg.model == "sentence-transformers/all-MiniLM-L6-v2"
    assert emb_cfg.api_key is None


def test_groq_http_provider_uses_strict_schema_for_gpt_oss_and_handles_rate_limits(caplog):
    caplog.set_level(logging.INFO)
    calls: list[dict[str, Any]] = []
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        body = json.loads(request.content.decode("utf-8"))
        calls.append({"url": str(request.url), "headers": dict(request.headers), "body": body})
        if attempts["count"] == 1:
            return httpx.Response(
                429,
                headers={"x-ratelimit-reset-tokens": "10ms"},
                json={"error": {"message": "Rate limit reached"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "document_type": "EOB",
                                    "confidence": 0.96,
                                    "rationale": "Explanation of Benefits amounts detected.",
                                    "key_indicators": ["Explanation of Benefits"],
                                }
                            ),
                        }
                    }
                ]
            },
        )

    cfg = LLMConfig(
        enabled=True,
        provider="groq",
        model="openai/gpt-oss-120b",
        api_key="gsk_secret_token_never_log",
        openai_org_id="org-ignored",
        max_retries=2,
    )
    provider = GroqHTTPProvider(cfg, sync_transport=httpx.MockTransport(handler))
    svc = SharedLLMService(config=cfg, provider=provider)
    res = svc.classify_document_ai_sync("eob.txt", "Explanation of Benefits\nMember: Pat Secret")

    assert attempts["count"] == 2
    assert res.llm_status == "SUCCEEDED"
    assert res.source == "LLM_PROVIDER"
    assert res.provider == "groq"
    assert res.model == "openai/gpt-oss-120b"
    assert res.document_type == "EOB"
    assert res.redaction_applied is True
    assert calls[0]["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert "openai-organization" not in {k.lower() for k in calls[0]["headers"]}
    assert calls[0]["body"]["reasoning_effort"] == "low"
    assert calls[0]["body"]["response_format"]["type"] == "json_schema"
    assert "gsk_secret_token_never_log" not in caplog.text
    assert "Pat Secret" not in caplog.text


def test_local_sentence_transformer_provider_encodes_and_reindexes_dimension_mismatches():
    fake_model = MagicMock()

    def _encode(texts, **_kwargs):
        vecs = []
        for t in texts:
            v = np.zeros(384, dtype=float)
            if "emergency" in t.lower():
                v[0] = 1.0
            else:
                v[1] = 1.0
            vecs.append(v)
        return np.asarray(vecs)

    fake_model.encode.side_effect = _encode

    emb_cfg = EmbeddingConfig(
        enabled=True,
        provider="sentence_transformers",
        model="sentence-transformers/all-MiniLM-L6-v2",
    )
    chat_cfg = LLMConfig(enabled=True, provider="groq", model="openai/gpt-oss-120b", api_key="gsk_test", max_retries=0)
    chat_transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "similarity_rationale": "Groq analyzed emergency dispute similarity.",
                                    "key_matching_factors": ["vector_semantic_embedding", "claim_type"],
                                    "historical_resolution_insights": ["Consistent emergency pattern."],
                                }
                            ),
                        }
                    }
                ]
            },
        )
    )

    with patch("backend.app.core.llm.llm_provider._load_sentence_transformer_model", return_value=fake_model):
        set_shared_embedding_service(
            SharedEmbeddingService(config=emb_cfg, provider=LocalSentenceTransformerEmbeddingProvider(emb_cfg))
        )
        set_shared_llm_service(SharedLLMService(config=chat_cfg, provider=GroqHTTPProvider(chat_cfg, sync_transport=chat_transport)))

        stale_hist = {"id": "H-OLD", "claimType": "emergency", "reason": "Emergency QPA discrepancy"}
        stale_hash = _compute_content_hash(_build_dispute_embedding_text(stale_hist))

        # Supply stale 1536-dim cached vector (say from earlier OpenAI model) -> triggers automatic re-indexing to 384-dim!
        res = find_similar_disputes(
            {
                "dispute": {"id": "D-NEW", "claimType": "emergency", "reason": "Emergency QPA discrepancy"},
                "reconciliation_result": {"status": "MATCHED"},
                "payment_validation_result": {"status": "VALIDATED"},
                "evidence_readiness_result": {"readiness_status": "READY"},
                "historical_disputes": [stale_hist],
                "historical_embeddings": {
                    "H-OLD": {
                        "content_hash": stale_hash,
                        "embedding_model": "text-embedding-3-small",
                        "embedding": [0.1] * 1536,
                    }
                },
                "similarity_config": {"minimum_score": 0.2},
            }
        )

    assert res.vector_search_metadata["status"] == "SUCCEEDED"
    assert res.vector_search_metadata["provider"] == "sentence_transformers"
    assert res.vector_search_metadata["model"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert res.vector_search_metadata["dimensions"] == 384
    assert res.vector_search_metadata["generated_vectors"] == 2
    assert res.vector_search_metadata["cached_vectors"] == 0
    assert res.ai_execution["status"] == "SUCCEEDED"
    assert res.ai_execution["chat"]["provider"] == "groq"
    assert res.similar_disputes[0]["vector_similarity"] == 1.0


def test_local_embedding_load_failure_fails_closed_without_fabrication():
    emb_cfg = EmbeddingConfig(
        enabled=True,
        provider="sentence_transformers",
        model="sentence-transformers/nonexistent-local-model",
    )
    with patch(
        "backend.app.core.llm.llm_provider._load_sentence_transformer_model",
        side_effect=LLMProviderError(
            "Model load failed",
            code="LLM_EMBEDDING_LOAD_ERROR",
            provider="sentence_transformers",
            model="sentence-transformers/nonexistent-local-model",
        ),
    ):
        svc = SharedEmbeddingService(config=emb_cfg, provider=LocalSentenceTransformerEmbeddingProvider(emb_cfg))
        set_shared_embedding_service(svc)
        res = find_similar_disputes(
            {
                "dispute": {"id": "D1", "claimType": "professional", "reason": "Test"},
                "reconciliation_result": {"status": "MATCHED"},
                "payment_validation_result": {"status": "VALIDATED"},
                "evidence_readiness_result": {"readiness_status": "READY"},
                "historical_disputes": [{"id": "H1", "claimType": "professional", "reason": "Test"}],
            }
        )
    assert res.review_required is True
    assert res.vector_search_metadata["executed"] is False
    assert res.vector_search_metadata["error_code"] == "LLM_EMBEDDING_LOAD_ERROR"
    assert res.ai_enrichment["available"] is False


def test_py02_and_py10_record_groq_telemetry_cleanly(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        schema_name = body.get("response_format", {}).get("json_schema", {}).get("name")
        if schema_name == "ai_document_classification":
            payload = {"document_type": "EOB", "confidence": 0.94, "rationale": "EOB cues", "key_indicators": ["EOB"]}
        elif schema_name == "ai_document_extraction":
            payload = {
                "extracted_fields": [
                    {"field_name": "billed_amount", "value": "900.00", "values": [], "confidence": 0.99, "source_quote": "Billed Amount: $900.00"}
                ],
                "uncertainties": [],
                "overall_confidence": 0.95,
            }
        else:
            payload = {
                "quality_score": 85.0,
                "dimensions": [
                    {"dimension": "clarity_readability", "score": 86.0, "explanation": "Clear."},
                    {"dimension": "professional_tone", "score": 85.0, "explanation": "Neutral."},
                    {"dimension": "relevance_to_dispute", "score": 85.0, "explanation": "Relevant."},
                    {"dimension": "completeness", "score": 84.0, "explanation": "Complete."},
                    {"dimension": "consistency_with_dispute", "score": 85.0, "explanation": "Aligned."},
                ],
                "tone_assessment": "PROFESSIONAL",
                "identified_issues": [],
                "ambiguous_or_contradictory_statements": [],
                "suggested_improvements": [],
                "explanation": "Evaluated via Groq.",
                "refined_draft": None,
            }
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}]})

    cfg = LLMConfig(enabled=True, provider="groq", model="openai/gpt-oss-120b", api_key="gsk_test", max_retries=0)
    set_shared_llm_service(SharedLLMService(config=cfg, provider=GroqHTTPProvider(cfg, sync_transport=httpx.MockTransport(handler))))

    py02 = DocumentIntelligenceAgent().process_document("eob.txt", b"Explanation of Benefits\nBilled Amount: $900.00\n")
    py10 = evaluate_communication_quality(
        {
            "dispute": {"id": "DSP-1", "claimId": "CLM-1"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "PASSED"},
            "payment_validation_result": {"status": "VALIDATED"},
            "evidence_readiness_result": {"readiness_status": "READY"},
            "communication_draft": "Please review Claim CLM-1.",
        }
    )

    assert py02["ai_execution"]["status"] == "SUCCEEDED"
    assert py02["ai_execution"]["provider"] == "groq"
    assert py02["ai_execution"]["model"] == "openai/gpt-oss-120b"
    assert py10.ai_execution["status"] == "SUCCEEDED"
    assert py10.ai_execution["provider"] == "groq"
    assert py10.ai_execution["model"] == "openai/gpt-oss-120b"
