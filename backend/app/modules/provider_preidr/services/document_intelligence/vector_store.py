import httpx

from uuid import uuid5, NAMESPACE_URL


class VectorStore:
    

    def __init__(self):

        self.base_url = "http://localhost:6333"

        self.collection_name = "provider_documents"

        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=30.0,
        )

    def create_collection(self):

        response = self.client.get(
            f"/collections/{self.collection_name}"
        )

        if response.status_code == 200:
            print("Collection already exists.")
            return

        if response.status_code != 404:
            response.raise_for_status()

        payload = {
            "vectors": {
                "size": 384,
                "distance": "Cosine",
            }
        }

        response = self.client.put(
            f"/collections/{self.collection_name}",
            json=payload,
        )

        response.raise_for_status()

        print("Collection created successfully.")

    def store_embeddings(
        self,
        embedded_chunks: list[dict],
        organization_id: str,
    ) -> int:

        points = []

        for chunk in embedded_chunks:

            metadata = chunk["metadata"]

            document_id = str(metadata["document_id"])
            page_number = metadata["page_number"]
            chunk_index = metadata["chunk_index"]

            # Generate a stable ID for this document chunk
            point_id = str(
                uuid5(
                    NAMESPACE_URL,
                    f"{document_id}:{page_number}:{chunk_index}",
                )
            )

            # Prepare metadata for Qdrant
            payload = {
                "document_id": document_id,
                "organization_id": organization_id,
                "source": metadata["source"],
                "page_number": page_number,
                "chunk_index": chunk_index,
                "format": metadata["format"],
                "content": chunk["content"],
            }

            points.append({
                "id": point_id,
                "vector": chunk["embedding"],
                "payload": payload,
            })

        if not points:
            return 0

        # Insert or update vectors in Qdrant
        response = self.client.put(
            f"/collections/{self.collection_name}/points?wait=true",
            json={
                "points": points,
            },
        )

        response.raise_for_status()

        return len(points)
    def create_payload_indexes(self):

        fields = [
            "organization_id",
            "document_id",
        ]

        for field in fields:

            response = self.client.put(
                f"/collections/{self.collection_name}/index",
                json={
                    "field_name": field,
                    "field_schema": "keyword",
                },
            )

            response.raise_for_status()

            print(f"Payload index created: {field}")
    
    def search_similar_chunks(
    self,
    query_embedding: list[float],
    organization_id: str,
    limit: int = 5,
) -> list[dict]:

        payload = {
            "query": query_embedding,
            "limit": limit,
            "with_payload": True,
            "filter": {
                "must": [
                    {
                        "key": "organization_id",
                        "match": {
                            "value": organization_id,
                        },
                    }
                ]
            },
        }

        response = self.client.post(
            f"/collections/{self.collection_name}/points/query",
            json=payload,
        )

        response.raise_for_status()

        results = response.json()["result"]["points"]

        return [
            {
                "content": point["payload"]["content"],
                "document_id": point["payload"]["document_id"],
                "page_number": point["payload"]["page_number"],
                "chunk_index": point["payload"]["chunk_index"],
                "score": point["score"],
            }
            for point in results
        ]

    def close(self):
        self.client.close()