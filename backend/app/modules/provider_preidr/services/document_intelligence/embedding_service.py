from sentence_transformers import SentenceTransformer
from langchain_core.documents import Document


class EmbeddingService:
    

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
    ):
        self.model = SentenceTransformer(model_name)

    def embed_documents(
        self,
        chunks: list[Document],
    ) -> list[dict]:

        # Step 1: Extract text from each chunk
        texts = [
            chunk.page_content
            for chunk in chunks
        ]

        # Step 2: Generate embeddings
        vectors = self.model.encode(
            texts,
            normalize_embeddings=True,
        )

        # Step 3: Combine embeddings with their source metadata
        embedded_chunks = []

        for chunk, vector in zip(chunks, vectors):

            embedded_chunks.append({
                "content": chunk.page_content,
                "metadata": chunk.metadata,
                "embedding": vector.tolist(),
            })

        return embedded_chunks
    
    def embed_query(self, query: str) -> list[float]:

        vector = self.model.encode(
            query,
            normalize_embeddings=True,
        )

        return vector.tolist()