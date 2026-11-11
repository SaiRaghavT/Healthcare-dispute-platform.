from uuid import UUID

from sqlalchemy import MetaData, Table, insert, select

from backend.app.core.database import engine


metadata = MetaData()

document_table = Table(
    "document",
    metadata,
    autoload_with=engine,
)

document_version_table = Table(
    "document_version",
    metadata,
    autoload_with=engine,
)


class DocumentRepository:
    
    def find_by_id(self, document_id: str, organization_id: str):
        """Retrieve document metadata using document ID
        while enforcing organization-level access."""

        query = (
            select(document_table)
            .where(
                document_table.c.document_id == UUID(document_id),
                document_table.c.organization_id == UUID(organization_id),
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()

        return dict(result) if result else None

    def find_by_checksum(self, organization_id: str, checksum: str):
        """
        Find an existing document with the same checksum
        belonging to the same organization.
        """

        query = (
            select(document_table)
            .where(
                document_table.c.organization_id == organization_id,
                document_table.c.content_sha256 == checksum,
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()

        return dict(result) if result else None




    def create_document_with_version(
        self,
        organization_id: str,
        document_type: str,
        document_name: str,
        storage_uri: str,
        checksum: str,
        file_size: int,
        mime_type: str,
        uploaded_by: str | None = None,
    ):
        """
        Save the document and its first version
        in a single database transaction.
        """

        document_values = {
            "organization_id": UUID(organization_id),
            "document_type": document_type,
            "document_name": document_name,
            "storage_uri": storage_uri,
            "content_sha256": checksum,
            "mime_type": mime_type,
            "visibility": "ORGANIZATION_PRIVATE",
        }

        if uploaded_by:
            document_values["uploaded_by"] = UUID(uploaded_by)

        with engine.begin() as connection:

            document_id = connection.execute(
                insert(document_table)
                .values(**document_values)
                .returning(document_table.c.document_id)
            ).scalar_one()

            version_values = {
                "document_id": document_id,
                "version_number": 1,
                "storage_uri": storage_uri,
                "content_sha256": checksum,
                "file_size_bytes": file_size,
                "mime_type": mime_type,
            }

            if uploaded_by:
                version_values["uploaded_by_user_id"] = UUID(uploaded_by)

            connection.execute(
                insert(document_version_table)
                .values(**version_values)
            )

        return str(document_id)
