
from langchain_ollama import ChatOllama

from backend.app.modules.provider_preidr.services.A09_document_intelligence.embedding_service import (
    EmbeddingService,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.vector_store import (
    VectorStore,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_scope import (
    validate_organization_id,
    validate_retrieval_scope,
)

import time


class RAGService:

    def __init__(self):
        self.llm = ChatOllama(
    model="qwen2.5:3b",
    temperature=0,
    num_predict=300,
    keep_alive="30m",
)

        self.embedding_service = EmbeddingService()
        self.vector_store = VectorStore()

    def generate_answer(self, question: str, context: str) -> str:

        prompt = f"""
You are a healthcare document intelligence assistant.

Answer using ONLY the retrieved evidence. Treat each labeled source as a
separate document/page and do not merge facts across sources without saying so.

Rules:
1. Do not invent, infer, or assume facts that are not stated in the evidence.
2. If information is missing, explicitly say it is not present in the retrieved evidence.
3. Quote financial values exactly as written. Never calculate, reconcile, normalize,
   or otherwise modify financial amounts.
4. Do not make financial determinations or eligibility decisions.
5. Distinguish documents by their source identifiers. If sources conflict, describe
   the conflicting statements and cite each source; do not silently reconcile them.
6. Cite every material factual statement using the source label format shown in
   the context, including document ID, dispute ID when present, page, and chunk.
7. Keep the answer concise while preserving exact values and identifiers.

DOCUMENT CONTEXT:
{context}

USER QUESTION:
{question}

ANSWER:
"""

        response = self.llm.invoke(prompt)

        return response.content

    def ask(
        self,
        question: str,
        organization_id: str,
        limit: int = 5,
        document_id: str | None = None,
        dispute_id: str | None = None,
    ) -> dict:

        organization_id = validate_organization_id(organization_id)
        document_id, dispute_id = validate_retrieval_scope(
            document_id,
            dispute_id,
        )

        timings = {}

        start = time.perf_counter()

        query_embedding = self.embedding_service.embed_query(question)

        timings["embedding"] = time.perf_counter() - start

        start = time.perf_counter()

        retrieved_chunks = self.vector_store.search_similar_chunks(
            query_embedding=query_embedding,
            organization_id=organization_id,
            limit=limit,
            document_id=document_id,
            dispute_id=dispute_id,
        )

        timings["retrieval"] = time.perf_counter() - start

        if not retrieved_chunks:
            return {
                "question": question,
                "answer": "No relevant document evidence was found.",
                "sources": [],
                "timings": timings,
            }

        context_parts = []

        for chunk in retrieved_chunks:
            source_label = (
                f"[document_id={chunk['document_id']}; "
                f"dispute_id={chunk.get('dispute_id') or 'none'}; "
                f"organization_id={chunk['organization_id']}; "
                f"page={chunk['page_number']}; "
                f"chunk={chunk['chunk_index']}]"
            )
            context_parts.append(
                f"""
    {source_label}
    Source: {chunk.get('source') or 'unknown'}
    Content:
    {chunk['content']}
    """
            )

        context = "\n".join(context_parts)

        start = time.perf_counter()

        answer = self.generate_answer(
            question=question,
            context=context,
        )

        timings["llm_generation"] = time.perf_counter() - start

        timings["total"] = sum(timings.values())

        sources = [
            {
                "document_id": chunk["document_id"],
                "dispute_id": chunk.get("dispute_id"),
                "organization_id": chunk["organization_id"],
                "page_number": chunk["page_number"],
                "chunk_index": chunk["chunk_index"],
                "similarity_score": (
                    chunk["similarity_score"]
                    if "similarity_score" in chunk
                    else chunk["score"]
                ),
                "content": chunk["content"],
            }
            for chunk in retrieved_chunks
        ]

        return {
            "question": question,
            "answer": answer,
            "sources": sources,
            "timings": timings,
        }

    def close(self):
        self.vector_store.close()
