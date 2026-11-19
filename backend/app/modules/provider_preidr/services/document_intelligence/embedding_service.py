"""Embedding service supporting SentenceTransformer with deterministic fallback."""

from __future__ import annotations

import hashlib
import math
from typing import Any

from langchain_core.documents import Document

try:
    from sentence_transformers import SentenceTransformer
    _HAVE_SENTENCE_TRANSFORMERS = True
except ImportError:
    _HAVE_SENTENCE_TRANSFORMERS = False


class EmbeddingService:

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
    ):
        self.model_name = model_name
        if _HAVE_SENTENCE_TRANSFORMERS:
            try:
                self.model = SentenceTransformer(model_name)
            except Exception:
                self.model = None
        else:
            self.model = None

    def _deterministic_embedding(self, text: str, dim: int = 384) -> list[float]:
        """Generate a deterministic normalized pseudo-vector of dimension dim."""
        if not text:
            return [0.0] * dim
        # Hash text to seed floats
        values: list[float] = []
        for i in range(dim):
            h = hashlib.sha256(f"{text}:{i}".encode("utf-8")).digest()
            val = (int.from_bytes(h[:4], "big") / 0xFFFFFFFF) * 2.0 - 1.0
            values.append(val)
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        return [v / norm for v in values]

    def embed_documents(
        self,
        chunks: list[Document],
    ) -> list[dict]:
        texts = [chunk.page_content for chunk in chunks]

        if self.model is not None:
            vectors = self.model.encode(texts, normalize_embeddings=True)
            return [
                {
                    "content": chunk.page_content,
                    "metadata": chunk.metadata,
                    "embedding": vector.tolist(),
                }
                for chunk, vector in zip(chunks, vectors)
            ]

        return [
            {
                "content": chunk.page_content,
                "metadata": chunk.metadata,
                "embedding": self._deterministic_embedding(chunk.page_content),
            }
            for chunk in chunks
        ]

    def embed_query(self, query: str) -> list[float]:
        if self.model is not None:
            vector = self.model.encode(query, normalize_embeddings=True)
            return vector.tolist()
        return self._deterministic_embedding(query)
