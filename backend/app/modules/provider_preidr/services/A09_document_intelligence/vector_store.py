import httpx

from uuid import UUID, uuid5, NAMESPACE_URL

from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_scope import (
    validate_organization_id,
    validate_retrieval_scope,
)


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
            self.create_payload_indexes()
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
        self.create_payload_indexes()

    def store_embeddings(
        self,
        embedded_chunks: list[dict],
        organization_id: str,
        dispute_id: str | None = None,
    ) -> int:

        organization_id = validate_organization_id(organization_id)
        if dispute_id is not None:
            dispute_id = dispute_id.strip()
            if not dispute_id:
                raise ValueError("dispute_id cannot be empty.")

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
                "dispute_id": dispute_id,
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
            "dispute_id",
        ]

        collection_response = self.client.get(
            f"/collections/{self.collection_name}"
        )
        collection_response.raise_for_status()
        payload_schema = (
            collection_response.json()
            .get("result", {})
            .get("payload_schema")
            or {}
        )

        for field in fields:
            if field in payload_schema:
                continue

            response = self.client.put(
                f"/collections/{self.collection_name}/index?wait=true",
                json={
                    "field_name": field,
                    "field_schema": "keyword",
                },
            )

            if response.is_error:
                # An index may have been created concurrently after the
                # collection schema was read. Accept only that safe case.
                refreshed = self.client.get(
                    f"/collections/{self.collection_name}"
                )
                refreshed.raise_for_status()
                refreshed_schema = (
                    refreshed.json()
                    .get("result", {})
                .get("payload_schema")
                or {}
                )
                if field not in refreshed_schema:
                    response.raise_for_status()

            print(f"Payload index created: {field}")
    
    def search_similar_chunks(
        self,
        query_embedding: list[float],
        organization_id: str,
        limit: int = 5,
        document_id: str | None = None,
        dispute_id: str | None = None,
    ) -> list[dict]:

        organization_id = validate_organization_id(organization_id)
        document_id, dispute_id = validate_retrieval_scope(
            document_id,
            dispute_id,
        )

        must = [
            {
                "key": "organization_id",
                "match": {"value": organization_id},
            }
        ]
        if document_id is not None:
            must.append({"key": "document_id", "match": {"value": document_id}})
        else:
            must.append({"key": "dispute_id", "match": {"value": dispute_id}})

        payload = {
            "query": query_embedding,
            "limit": limit,
            "with_payload": True,
            "filter": {"must": must},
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
                "dispute_id": point["payload"].get("dispute_id"),
                "organization_id": point["payload"]["organization_id"],
                "source": point["payload"].get("source"),
                "page_number": point["payload"]["page_number"],
                "chunk_index": point["payload"]["chunk_index"],
                "score": point["score"],
                "similarity_score": point["score"],
            }
            for point in results
        ]

    def close(self):
        self.client.close()

    def _scroll_chunks(
        self,
        query_filter: dict,
        *,
        organization_id: str,
        page_size: int = 100,
        dispute_id: str | None = None,
        document_ids: set[str] | None = None,
    ) -> list[dict]:
        all_chunks: list[dict] = []
        offset = None

        while True:
            payload = {
                "filter": query_filter,
                "limit": page_size,
                "with_payload": True,
                "with_vector": False,
            }
            if offset is not None:
                payload["offset"] = offset

            response = self.client.post(
                f"/collections/{self.collection_name}/points/scroll",
                json=payload,
            )
            response.raise_for_status()

            result = response.json()["result"]
            points = result.get("points", [])

            for point in points:
                metadata = point.get("payload") or {}
                if metadata.get("organization_id") != organization_id:
                    continue
                if dispute_id is not None and metadata.get("dispute_id") != dispute_id:
                    continue
                if document_ids is not None and str(metadata.get("document_id")) not in document_ids:
                    continue

                all_chunks.append({
                    "point_id": str(point["id"]),
                    "document_id": metadata["document_id"],
                    "organization_id": metadata["organization_id"],
                    "dispute_id": metadata.get("dispute_id"),
                    "source": metadata.get("source"),
                    "page_number": metadata["page_number"],
                    "chunk_index": metadata["chunk_index"],
                    "format": metadata.get("format"),
                    "content": metadata["content"],
                })

            next_offset = result.get("next_page_offset")
            if next_offset is None:
                break
            offset = next_offset

        return all_chunks

    def retrieve_all_dispute_chunks(
        self,
        organization_id: str,
        dispute_id: str,
        page_size: int = 100,
    ) -> list[dict]:

        organization_id = validate_organization_id(organization_id)
        _, dispute_id = validate_retrieval_scope(
            None,
            dispute_id,
        )

        if page_size < 1 or page_size > 1000:
            raise ValueError("page_size must be between 1 and 1000.")

        query_filter = {
            "must": [
                {
                    "key": "organization_id",
                    "match": {"value": organization_id},
                },
                {
                    "key": "dispute_id",
                    "match": {"value": dispute_id},
                },
            ]
        }
        return self._scroll_chunks(
            query_filter,
            organization_id=organization_id,
            page_size=page_size,
            dispute_id=dispute_id,
        )

    def retrieve_chunks_for_documents(
        self,
        organization_id: str,
        document_ids: list[str],
        page_size: int = 100,
    ) -> list[dict]:
        """Retrieve Qdrant chunks strictly scoped to organization_id and document_ids."""
        organization_id = validate_organization_id(organization_id)
        clean_doc_ids = sorted({str(UUID(str(doc_id))) for doc_id in document_ids})
        if not clean_doc_ids:
            return []
        if page_size < 1 or page_size > 1000:
            raise ValueError("page_size must be between 1 and 1000.")

        query_filter = {
            "must": [
                {
                    "key": "organization_id",
                    "match": {"value": organization_id},
                },
                {
                    "key": "document_id",
                    "match": {"any": clean_doc_ids},
                },
            ]
        }
        return self._scroll_chunks(
            query_filter,
            organization_id=organization_id,
            page_size=page_size,
            document_ids=set(clean_doc_ids),
        )
