
from uuid import UUID

from sqlalchemy import MetaData, Table, insert, select

from backend.app.core.database import engine


metadata = MetaData()

# Existing document tables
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

# Tables used for dispute and user authorization
dispute_case_table = Table(
    "dispute_case",
    metadata,
    autoload_with=engine,
)

dispute_party_table = Table(
    "dispute_party",
    metadata,
    autoload_with=engine,
)

app_user_table = Table(
    "app_user",
    metadata,
    autoload_with=engine,
)

user_organization_table = Table(
    "user_organization",
    metadata,
    autoload_with=engine,
)


class DocumentRepository:

    def dispute_exists(self, dispute_id: str) -> bool:
        query = (
            select(dispute_case_table.c.dispute_id)
            .where(
                dispute_case_table.c.dispute_id == UUID(str(dispute_id))
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).first()

        return result is not None

    def is_active_dispute_party(
        self,
        dispute_id: str,
        organization_id: str,
    ) -> bool:
        query = (
            select(dispute_party_table.c.dispute_id)
            .where(
                dispute_party_table.c.dispute_id == UUID(str(dispute_id)),
                dispute_party_table.c.organization_id == UUID(str(organization_id)),
                dispute_party_table.c.is_active.is_(True),
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).first()

        return result is not None

    def is_active_user(self, uploaded_by: str) -> bool:
        query = (
            select(app_user_table.c.user_id)
            .where(
                app_user_table.c.user_id == UUID(str(uploaded_by)),
                app_user_table.c.is_active.is_(True),
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).first()

        return result is not None

    def has_active_organization_membership(
        self,
        uploaded_by: str,
        organization_id: str,
    ) -> bool:
        query = (
            select(user_organization_table.c.user_id)
            .where(
                user_organization_table.c.user_id == UUID(str(uploaded_by)),
                user_organization_table.c.organization_id == UUID(str(organization_id)),
                user_organization_table.c.is_active.is_(True),
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).first()

        return result is not None

    def find_by_id(self, document_id: str, organization_id: str):
        """Retrieve document metadata using document ID
        while enforcing organization-level access."""

        query = (
            select(document_table)
            .where(
                document_table.c.document_id == UUID(str(document_id)),
                document_table.c.organization_id == UUID(str(organization_id)),
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()

        return dict(result) if result else None

    def find_by_checksum(self, organization_id: str, checksum: str):
        """Find an existing document with the same checksum
        belonging to the same organization."""

        query = (
            select(document_table)
            .where(
                document_table.c.organization_id == UUID(str(organization_id)),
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
        dispute_id: str | None = None,
        metadata: dict | None = None,
    ):
        """Save the document and its first version
        in a single database transaction."""

        document_values = {
            "organization_id": UUID(str(organization_id)),
            "document_type": document_type,
            "document_name": document_name,
            "storage_uri": storage_uri,
            "content_sha256": checksum,
            "mime_type": mime_type,
            "visibility": "ORGANIZATION_PRIVATE",
            "dispute_id": UUID(str(dispute_id)) if dispute_id else None,
            "metadata": metadata or {},
        }

        if uploaded_by:
            document_values["uploaded_by"] = UUID(str(uploaded_by))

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
                "metadata": metadata or {},
            }

            if uploaded_by:
                version_values["uploaded_by_user_id"] = UUID(str(uploaded_by))

            connection.execute(
                insert(document_version_table)
                .values(**version_values)
            )

        return str(document_id)
    
    def find_by_dispute_id(
        self,
        dispute_id: str,
        organization_id: str,
    ) -> list[dict]:
        """Retrieve documents associated with a dispute
        while enforcing organization-level access."""

        query = (
            select(document_table)
            .where(
                document_table.c.dispute_id == UUID(str(dispute_id)),
                document_table.c.organization_id == UUID(str(organization_id)),
            )
        )

        with engine.connect() as connection:
            results = connection.execute(query).mappings().all()

        return [dict(result) for result in results]

    def find_by_claim_id(
        self,
        claim_id: str,
        organization_id: str,
    ) -> list[dict]:
        """Retrieve documents associated with a canonical claim ID stored in metadata."""
        query = (
            select(document_table)
            .where(
                document_table.c.organization_id == UUID(str(organization_id)),
                document_table.c.metadata["claim_id"].astext == str(claim_id),
            )
            .order_by(document_table.c.created_at.desc())
        )

        with engine.connect() as connection:
            results = connection.execute(query).mappings().all()

        return [dict(result) for result in results]

    def find_by_id(
        self,
        document_id: str,
        organization_id: str,
    ) -> dict | None:
        """Find a document by ID with organization-level isolation."""
        query = (
            select(document_table)
            .where(
                document_table.c.document_id == UUID(str(document_id)),
                document_table.c.organization_id == UUID(str(organization_id)),
            )
        )
        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()
        return dict(result) if result else None

