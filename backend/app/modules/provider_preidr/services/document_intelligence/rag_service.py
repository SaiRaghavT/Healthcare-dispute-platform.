
from langchain_ollama import ChatOllama

from backend.app.modules.provider_preidr.services.document_intelligence.embedding_service import (
    EmbeddingService,
)

from backend.app.modules.provider_preidr.services.document_intelligence.vector_store import (
    VectorStore,
)

import time


class RAGService:

    def __init__(self):
        self.llm = ChatOllama(
    model="qwen2.5:3b",
    temperature=0,
    num_predict=100,
    keep_alive="30m",
)

        self.embedding_service = EmbeddingService()
        self.vector_store = VectorStore()

    def generate_answer(self, question: str, context: str) -> str:

        prompt = f"""
You are a healthcare document intelligence assistant.

Answer the user's question using ONLY the provided document context.

Rules:
1. Do not invent or assume information.
2. If the answer is not present in the context, say:
   "The provided documents do not contain enough information to answer this question."
3. Do not calculate or modify financial amounts.
4. Preserve exact values and identifiers from the documents.
5. Keep the answer clear and concise.

DOCUMENT CONTEXT:
{context}

USER QUESTION:
{question}

ANSWER:
"""

        response = self.llm.invoke(prompt)

        return response.content

    def ask(self, question: str, organization_id: str, limit: int = 5) -> dict:

        timings = {}

        start = time.perf_counter()

        query_embedding = self.embedding_service.embed_query(question)

        timings["embedding"] = time.perf_counter() - start

        start = time.perf_counter()

        retrieved_chunks = self.vector_store.search_similar_chunks(
            query_embedding=query_embedding,
            organization_id=organization_id,
            limit=limit,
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
            context_parts.append(
                f"""
    Document ID: {chunk['document_id']}
    Page: {chunk['page_number']}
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
                "page_number": chunk["page_number"],
                "chunk_index": chunk["chunk_index"],
                "similarity_score": chunk["score"],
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
