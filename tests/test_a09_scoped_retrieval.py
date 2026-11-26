import importlib.util
import sys
import types
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.modules.provider_preidr.schemas.document_intelligence import (
    RAGQuestionRequest,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_scope import (
    validate_retrieval_scope,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.vector_store import (
    VectorStore,
)


ROOT = Path(__file__).resolve().parents[1]
DOCUMENT_ID = "11111111-1111-4111-8111-111111111111"
DISPUTE_ID = "22222222-2222-4222-8222-222222222222"
ORGANIZATION_ID = "33333333-3333-4333-8333-333333333333"


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.is_error = status_code >= 400

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.is_error:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeHttpClient:
    def __init__(self, *, get_responses=None, post_response=None, put_response=None):
        self.get_responses = list(get_responses or [])
        self.post_response = post_response or FakeResponse(
            body={"result": {"points": []}}
        )
        self.put_response = put_response or FakeResponse()
        self.get_calls = []
        self.post_calls = []
        self.put_calls = []

    def get(self, path, **kwargs):
        self.get_calls.append((path, kwargs))
        if self.get_responses:
            return self.get_responses.pop(0)
        return FakeResponse(body={"result": {"payload_schema": {}}})

    def post(self, path, **kwargs):
        self.post_calls.append((path, kwargs))
        return self.post_response

    def put(self, path, **kwargs):
        self.put_calls.append((path, kwargs))
        return self.put_response

    def close(self):
        pass


@pytest.mark.parametrize(
    ("document_id", "dispute_id", "expected"),
    [
        (DOCUMENT_ID, None, (DOCUMENT_ID, None)),
        (None, DISPUTE_ID, (None, DISPUTE_ID)),
    ],
)
def test_request_accepts_exactly_one_scope(document_id, dispute_id, expected):
    request = RAGQuestionRequest(
        question="What does the evidence say?",
        document_id=document_id,
        dispute_id=dispute_id,
    )
    assert (request.document_id, request.dispute_id) == expected


@pytest.mark.parametrize(
    "scope",
    [
        {},
        {"document_id": DOCUMENT_ID, "dispute_id": DISPUTE_ID},
        {"document_id": ""},
        {"document_id": "   "},
        {"dispute_id": ""},
        {"dispute_id": "  "},
    ],
)
def test_request_rejects_missing_ambiguous_or_empty_scope(scope):
    with pytest.raises(ValidationError):
        RAGQuestionRequest(question="What does the evidence say?", **scope)


def test_fastapi_translates_invalid_scope_to_422():
    app = FastAPI()

    @app.post("/ask")
    def ask(request: RAGQuestionRequest):
        return request.model_dump()

    response = TestClient(app).post(
        "/ask",
        json={"question": "What does the evidence say?"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("scope", "expected_filter"),
    [
        (
            {"document_id": DOCUMENT_ID},
            [
                {"key": "organization_id", "match": {"value": ORGANIZATION_ID}},
                {"key": "document_id", "match": {"value": DOCUMENT_ID}},
            ],
        ),
        (
            {"dispute_id": DISPUTE_ID},
            [
                {"key": "organization_id", "match": {"value": ORGANIZATION_ID}},
                {"key": "dispute_id", "match": {"value": DISPUTE_ID}},
            ],
        ),
    ],
)
def test_qdrant_search_uses_org_and_exact_scope(scope, expected_filter):
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    store.client = FakeHttpClient()

    store.search_similar_chunks(
        query_embedding=[0.0] * 384,
        organization_id=ORGANIZATION_ID,
        **scope,
    )

    path, request = store.client.post_calls[0]
    assert path == "/collections/provider_documents/points/query"
    assert request["json"]["filter"]["must"] == expected_filter

    def matches(point):
        return all(
            point.get(condition["key"])
            == condition["match"]["value"]
            for condition in expected_filter
        )

    in_scope = {
        "organization_id": ORGANIZATION_ID,
        "document_id": DOCUMENT_ID,
        "dispute_id": DISPUTE_ID,
    }
    cross_organization = {**in_scope, "organization_id": "other-org"}
    cross_document = {**in_scope, "document_id": "other-document"}
    cross_dispute = {**in_scope, "dispute_id": "other-dispute"}
    assert matches(in_scope)
    assert not matches(cross_organization)
    if "document_id" in scope:
        assert not matches(cross_document)
    else:
        assert not matches(cross_dispute)


@pytest.mark.parametrize(
    "scope",
    [
        {},
        {"document_id": DOCUMENT_ID, "dispute_id": DISPUTE_ID},
        {"document_id": ""},
        {"document_id": "  "},
        {"dispute_id": ""},
        {"dispute_id": "  "},
    ],
)
def test_qdrant_search_rejects_invalid_scope_before_request(scope):
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    store.client = FakeHttpClient()

    with pytest.raises(ValueError):
        store.search_similar_chunks(
            query_embedding=[0.0] * 384,
            organization_id=ORGANIZATION_ID,
            **scope,
        )
    assert store.client.post_calls == []


def test_qdrant_results_preserve_metadata_and_legacy_missing_dispute():
    point = {
        "payload": {
            "document_id": DOCUMENT_ID,
            "organization_id": ORGANIZATION_ID,
            "source": "eob.pdf",
            "page_number": 2,
            "chunk_index": 4,
            "format": "pdf",
            "content": "Billed amount: $120.00",
            # Legacy points have no dispute_id.
        },
        "score": 0.91,
    }
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    store.client = FakeHttpClient(
        post_response=FakeResponse(body={"result": {"points": [point]}})
    )

    results = store.search_similar_chunks(
        query_embedding=[0.0] * 384,
        organization_id=ORGANIZATION_ID,
        document_id=DOCUMENT_ID,
    )

    assert results == [
        {
            "content": "Billed amount: $120.00",
            "document_id": DOCUMENT_ID,
            "dispute_id": None,
            "organization_id": ORGANIZATION_ID,
            "source": "eob.pdf",
            "page_number": 2,
            "chunk_index": 4,
            "score": 0.91,
            "similarity_score": 0.91,
        }
    ]


def test_indexing_stores_association_and_stable_point_id():
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    store.client = FakeHttpClient()
    embedded = [
        {
            "content": "Evidence text",
            "metadata": {
                "document_id": DOCUMENT_ID,
                "source": "eob.pdf",
                "page_number": 1,
                "chunk_index": 1,
                "format": "pdf",
            },
            "embedding": [0.25] * 384,
        }
    ]

    assert store.store_embeddings(embedded, ORGANIZATION_ID, DISPUTE_ID) == 1
    first_points = store.client.put_calls[-1][1]["json"]["points"]
    assert first_points[0]["payload"]["dispute_id"] == DISPUTE_ID
    assert first_points[0]["payload"]["organization_id"] == ORGANIZATION_ID
    expected_id = str(uuid5(NAMESPACE_URL, f"{DOCUMENT_ID}:1:1"))
    assert first_points[0]["id"] == expected_id

    # Upserting the same deterministic point again updates the same ID.
    replacement_dispute_id = "44444444-4444-4444-8444-444444444444"
    store.store_embeddings(embedded, ORGANIZATION_ID, replacement_dispute_id)
    second_points = store.client.put_calls[-1][1]["json"]["points"]
    assert second_points[0]["id"] == expected_id
    assert second_points[0]["payload"]["dispute_id"] == replacement_dispute_id


def test_unassociated_document_indexes_null_dispute_id():
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    store.client = FakeHttpClient()
    embedded = [
        {
            "content": "Evidence text",
            "metadata": {
                "document_id": DOCUMENT_ID,
                "source": "eob.pdf",
                "page_number": 1,
                "chunk_index": 1,
                "format": "pdf",
            },
            "embedding": [0.25] * 384,
        }
    ]

    store.store_embeddings(embedded, ORGANIZATION_ID, None)
    points = store.client.put_calls[-1][1]["json"]["points"]
    assert points[0]["payload"]["dispute_id"] is None


def test_existing_collection_indexes_only_missing_scope_field():
    schema = {"organization_id": {}, "document_id": {}}
    existing_collection = FakeResponse(
        body={"result": {"payload_schema": schema}}
    )
    index_response = FakeResponse()
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    store.client = FakeHttpClient(
        get_responses=[existing_collection, existing_collection],
        put_response=index_response,
    )

    store.create_collection()

    assert len(store.client.put_calls) == 1
    path, request = store.client.put_calls[0]
    assert path.endswith("/index?wait=true")
    assert request["json"] == {
        "field_name": "dispute_id",
        "field_schema": "keyword",
    }
    assert all("provider_documents" not in call[0] or "/index" in call[0] for call in store.client.put_calls)


def test_new_collection_keeps_existing_vector_configuration_and_adds_indexes():
    store = VectorStore.__new__(VectorStore)
    store.collection_name = "provider_documents"
    not_found = FakeResponse(404)
    empty_schema = FakeResponse(body={"result": {"payload_schema": {}}})
    store.client = FakeHttpClient(get_responses=[not_found, empty_schema])

    store.create_collection()

    collection_put = [
        call for call in store.client.put_calls
        if call[0] == "/collections/provider_documents"
    ]
    index_puts = [call for call in store.client.put_calls if "/index" in call[0]]
    assert collection_put[0][1]["json"] == {
        "vectors": {"size": 384, "distance": "Cosine"}
    }
    assert len(index_puts) == 3
    assert {call[1]["json"]["field_name"] for call in index_puts} == {
        "organization_id",
        "document_id",
        "dispute_id",
    }


def _load_module_with_stubs(monkeypatch, module_name, relative_path, modules):
    for name, stub in modules.items():
        monkeypatch.setitem(sys.modules, name, stub)

    path = ROOT / relative_path
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    monkeypatch.setitem(sys.modules, module_name, module)
    spec.loader.exec_module(module)
    return module


def _module(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    return module


def test_retrieval_service_returns_database_dispute_id(monkeypatch):
    class Repository:
        def find_by_id(self, **kwargs):
            assert kwargs == {
                "document_id": DOCUMENT_ID,
                "organization_id": ORGANIZATION_ID,
            }
            return {
                "document_id": DOCUMENT_ID,
                "organization_id": ORGANIZATION_ID,
                "dispute_id": DISPUTE_ID,
                "document_name": "eob.pdf",
                "mime_type": "application/pdf",
                "content_sha256": "checksum",
                "storage_uri": "key.pdf",
            }

    class Storage:
        def read(self, storage_key):
            assert storage_key == "key.pdf"
            return b"pdf bytes"

    retrieval_module = _load_module_with_stubs(
        monkeypatch,
        "_test_a09_retrieval_service",
        "backend/app/modules/provider_preidr/services/A09_document_intelligence/retrieval_service.py",
        {
            "backend.app.modules.provider_preidr.services.A08_document_processing.repository": _module(
                "repository_stub", DocumentRepository=Repository
            ),
            "backend.app.modules.provider_preidr.services.A08_document_processing.storage": _module(
                "storage_stub", LocalDocumentStorage=Storage
            ),
        },
    )

    result = retrieval_module.DocumentRetrievalService().retrieve_document(
        DOCUMENT_ID,
        ORGANIZATION_ID,
    )
    assert result["dispute_id"] == DISPUTE_ID
    assert result["file_bytes"] == b"pdf bytes"


def test_document_processing_passes_database_dispute_to_indexing(monkeypatch):
    class FakePage:
        def __init__(self):
            self.page_content = "Evidence text"
            self.metadata = {
                "document_id": DOCUMENT_ID,
                "source": "eob.pdf",
                "page_number": 1,
                "format": "pdf",
            }

    class Retrieval:
        def retrieve_document(self, **kwargs):
            assert kwargs == {
                "document_id": DOCUMENT_ID,
                "organization_id": ORGANIZATION_ID,
            }
            return {
                "document_id": DOCUMENT_ID,
                "organization_id": ORGANIZATION_ID,
                "dispute_id": DISPUTE_ID,
                "filename": "eob.pdf",
                "mime_type": "application/pdf",
                "file_bytes": b"pdf bytes",
            }

    class PDFExtractor:
        def extract(self, **kwargs):
            assert kwargs["file_bytes"] == b"pdf bytes"
            return [FakePage()]

    class Chunker:
        def chunk_documents(self, documents):
            return documents

    class Classifier:
        def classify(self, documents):
            return {"document_type": "OTHER", "confidence": 0.0}

    class Embedding:
        def embed_documents(self, chunks):
            return [{"content": "Evidence text", "metadata": chunks[0].metadata, "embedding": [0.0] * 384}]

        def embed_query(self, query):
            return [0.0] * 384

    class Vector:
        instances = []

        def __init__(self):
            self.instances.append(self)
            self.store_args = None

        def create_collection(self):
            pass

        def store_embeddings(self, **kwargs):
            self.store_args = kwargs
            return len(kwargs["embedded_chunks"])

        def close(self):
            pass

    service_module = _load_module_with_stubs(
        monkeypatch,
        "_test_a09_document_intelligence_service",
        "backend/app/modules/provider_preidr/services/A09_document_intelligence/document_intelligence_service.py",
        {
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_service": _module(
                "retrieval_stub", DocumentRetrievalService=Retrieval
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.pdf_extractor": _module(
                "pdf_stub", PDFExtractor=PDFExtractor
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.text_chunker": _module(
                "chunker_stub", TextChunker=Chunker
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.embedding_service": _module(
                "embedding_stub", EmbeddingService=Embedding
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.vector_store": _module(
                "vector_stub", VectorStore=Vector
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier": _module(
                "classifier_stub", DocumentClassifier=Classifier
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.metadata_extractor": _module(
                "metadata_stub", MetadataExtractor=type("Metadata", (), {})
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.financial_validator": _module(
                "financial_stub", FinancialValidator=type("Financial", (), {})
            ),
        },
    )

    service = service_module.DocumentIntelligenceService()
    result = service.process_document(DOCUMENT_ID, ORGANIZATION_ID)
    assert result["vectors_stored"] == 1
    assert Vector.instances[-1].store_args["dispute_id"] == DISPUTE_ID


def test_unassociated_document_is_indexed_with_null_dispute(monkeypatch):
    class FakePage:
        page_content = "Evidence text"
        metadata = {
            "document_id": DOCUMENT_ID,
            "source": "eob.pdf",
            "page_number": 1,
            "format": "pdf",
        }

    class Retrieval:
        def retrieve_document(self, **kwargs):
            return {
                "document_id": DOCUMENT_ID,
                "organization_id": ORGANIZATION_ID,
                "dispute_id": None,
                "filename": "eob.pdf",
                "mime_type": "application/pdf",
                "file_bytes": b"pdf bytes",
            }

    class PDFExtractor:
        def extract(self, **kwargs):
            return [FakePage()]

    class Chunker:
        def chunk_documents(self, documents):
            return documents

    class Classifier:
        def classify(self, documents):
            return {"document_type": "OTHER", "confidence": 0.0}

    class Embedding:
        def embed_documents(self, chunks):
            return [{"content": "Evidence text", "metadata": chunks[0].metadata, "embedding": [0.0] * 384}]

    class Vector:
        instances = []

        def __init__(self):
            self.instances.append(self)
            self.store_args = None

        def create_collection(self):
            pass

        def store_embeddings(self, **kwargs):
            self.store_args = kwargs
            return len(kwargs["embedded_chunks"])

        def close(self):
            pass

    service_module = _load_module_with_stubs(
        monkeypatch,
        "_test_a09_unassociated_document_intelligence_service",
        "backend/app/modules/provider_preidr/services/A09_document_intelligence/document_intelligence_service.py",
        {
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_service": _module(
                "retrieval_stub_unassociated", DocumentRetrievalService=Retrieval
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.pdf_extractor": _module(
                "pdf_stub_unassociated", PDFExtractor=PDFExtractor
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.text_chunker": _module(
                "chunker_stub_unassociated", TextChunker=Chunker
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.embedding_service": _module(
                "embedding_stub_unassociated", EmbeddingService=Embedding
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.vector_store": _module(
                "vector_stub_unassociated", VectorStore=Vector
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier": _module(
                "classifier_stub_unassociated", DocumentClassifier=Classifier
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.metadata_extractor": _module(
                "metadata_stub_unassociated", MetadataExtractor=type("Metadata", (), {})
            ),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.financial_validator": _module(
                "financial_stub_unassociated", FinancialValidator=type("Financial", (), {})
            ),
        },
    )

    service_module.DocumentIntelligenceService().process_document(
        DOCUMENT_ID,
        ORGANIZATION_ID,
    )
    assert Vector.instances[-1].store_args["dispute_id"] is None


def test_rag_requires_scope_and_preserves_source_attribution(monkeypatch):
    class ChatOllama:
        def __init__(self, **kwargs):
            pass

    class EmbeddingService:
        pass

    rag_module = _load_module_with_stubs(
        monkeypatch,
        "_test_a09_rag_service",
        "backend/app/modules/provider_preidr/services/A09_document_intelligence/rag_service.py",
        {
            "langchain_ollama": _module("ollama_stub", ChatOllama=ChatOllama),
            "backend.app.modules.provider_preidr.services.A09_document_intelligence.embedding_service": _module(
                "embedding_stub_rag", EmbeddingService=EmbeddingService
            ),
        },
    )

    class Embedding:
        def embed_query(self, question):
            return [0.1] * 384

    class Vectors:
        def __init__(self):
            self.args = None

        def search_similar_chunks(self, **kwargs):
            self.args = kwargs
            return [
                {
                    "content": "Billed amount: $120.00",
                    "document_id": DOCUMENT_ID,
                    "dispute_id": DISPUTE_ID,
                    "organization_id": ORGANIZATION_ID,
                    "source": "eob.pdf",
                    "page_number": 2,
                    "chunk_index": 4,
                    "score": 0.91,
                    "similarity_score": 0.91,
                }
            ]

        def close(self):
            pass

    rag = rag_module.RAGService.__new__(rag_module.RAGService)
    rag.embedding_service = Embedding()
    rag.vector_store = Vectors()
    rag.generate_answer = lambda question, context: "The evidence states $120.00."

    with pytest.raises(ValueError):
        rag.ask("Amount?", ORGANIZATION_ID)
    assert rag.vector_store.args is None

    result = rag.ask(
        "Amount?",
        ORGANIZATION_ID,
        document_id=DOCUMENT_ID,
    )
    assert rag.vector_store.args["document_id"] == DOCUMENT_ID
    assert rag.vector_store.args["dispute_id"] is None
    assert result["sources"] == [
        {
            "document_id": DOCUMENT_ID,
            "dispute_id": DISPUTE_ID,
            "organization_id": ORGANIZATION_ID,
            "page_number": 2,
            "chunk_index": 4,
            "similarity_score": 0.91,
            "content": "Billed amount: $120.00",
        }
    ]

    class LLM:
        prompt = None

        def invoke(self, prompt):
            self.prompt = prompt
            return types.SimpleNamespace(content="Evidence-based response")

    rag.llm = LLM()
    assert (
        rag_module.RAGService.generate_answer(
            rag,
            "Amount?",
            "source context",
        )
        == "Evidence-based response"
    )
    for required_instruction in (
        "ONLY the retrieved evidence",
        "Quote financial values exactly",
        "Never calculate, reconcile, normalize",
        "Do not make financial determinations or eligibility decisions",
        "If sources conflict",
        "Cite every material factual statement",
    ):
        assert required_instruction in rag.llm.prompt
