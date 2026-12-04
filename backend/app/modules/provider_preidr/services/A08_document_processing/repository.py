
from datetime import datetime, timezone
from threading import Lock
from uuid import UUID

from sqlalchemy import MetaData, Table, Text, func, insert, literal, or_, select, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import Engine

from backend.app.core.database import get_engine


class DocumentRepository:

    _TABLE_NAMES = (
        "document",
        "document_version",
        "dispute_case",
        "dispute_party",
        "app_user",
        "user_organization",
        "canonical_claim",
        "claim_intake",
    )

    def __init__(self, engine_provider=get_engine):
        """Defer engine creation and schema reflection until a DB method runs."""
        self._engine_provider = engine_provider
        self._engine: Engine | None = None
        self._metadata = MetaData()
        self._tables: dict[str, Table] = {}
        self._reflection_lock = Lock()

    def _database(self, table_name: str) -> tuple[Engine, Table]:
        if table_name not in self._TABLE_NAMES:
            raise ValueError(f"Unsupported document repository table: {table_name}")
        if self._engine is None or table_name not in self._tables:
            with self._reflection_lock:
                if self._engine is None:
                    self._engine = self._engine_provider()
                if table_name not in self._tables:
                    self._tables[table_name] = Table(
                        table_name,
                        self._metadata,
                        autoload_with=self._engine,
                    )
        assert self._engine is not None
        return self._engine, self._tables[table_name]

    def dispute_exists(self, dispute_id: str) -> bool:
        engine, dispute_case_table = self._database("dispute_case")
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
        engine, dispute_party_table = self._database("dispute_party")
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
        engine, app_user_table = self._database("app_user")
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
        engine, user_organization_table = self._database("user_organization")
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

    def find_by_id(self, document_id: str, organization_id: str) -> dict | None:
        """Retrieve document metadata using document ID while enforcing organization-level access."""
        try:
            doc_uuid = UUID(str(document_id))
            org_uuid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return None

        engine, document_table = self._database("document")

        query = (
            select(document_table)
            .where(
                document_table.c.document_id == doc_uuid,
                document_table.c.organization_id == org_uuid,
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()

        return dict(result) if result else None

    def document_exists_for_any_org(self, document_id: str) -> bool:
        """Check if document exists under any tenant to distinguish 404 from 403."""
        try:
            doc_uuid = UUID(str(document_id))
        except (ValueError, TypeError, AttributeError):
            return False

        engine, document_table = self._database("document")
        query = select(document_table.c.document_id).where(document_table.c.document_id == doc_uuid)
        with engine.connect() as connection:
            return connection.execute(query).first() is not None

    def find_by_checksum(self, organization_id: str, checksum: str) -> dict | None:
        """Find an existing document with the same checksum belonging to the same organization."""
        try:
            org_uuid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return None

        engine, document_table = self._database("document")

        query = (
            select(document_table)
            .where(
                document_table.c.organization_id == org_uuid,
                document_table.c.content_sha256 == checksum,
            )
        )

        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()

        return dict(result) if result else None

    def find_claim_scope(self, claim_id: str, organization_id: str):
        """Look up the exact canonical claim and its existing dispute association."""
        from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
        from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake

        engine, _ = self._database("document")
        query = (
            select(CanonicalClaim.registration_version, ClaimIntake.linked_dispute_id)
            .join(ClaimIntake, ClaimIntake.intake_id == CanonicalClaim.intake_id)
            .where(
                CanonicalClaim.canonical_claim_id == UUID(claim_id),
                CanonicalClaim.provider_organization_id == UUID(organization_id),
                ClaimIntake.provider_organization_id == UUID(organization_id),
            )
        )
        with engine.connect() as connection:
            return connection.execute(query).one_or_none()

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
    ) -> str:
        """Save the document and its first version in a single database transaction."""
        engine, document_table = self._database("document")
        _, document_version_table = self._database("document_version")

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
        """Retrieve documents associated with a dispute while enforcing organization-level access."""
        try:
            disp_uuid = UUID(str(dispute_id))
            org_uuid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return []

        engine, document_table = self._database("document")

        query = (
            select(document_table)
            .where(
                document_table.c.dispute_id == disp_uuid,
                document_table.c.organization_id == org_uuid,
            )
            .order_by(document_table.c.created_at.desc())
        )

        with engine.connect() as connection:
            results = connection.execute(query).mappings().all()

        return [dict(result) for result in results]

    def append_document_intelligence_result(
        self,
        document_id: str,
        organization_id: str,
        result: dict,
    ) -> None:
        """Append an A09 result to the document's existing JSON metadata."""
        engine, document_table = self._database("document")

        metadata_value = func.coalesce(
            document_table.c.metadata,
            literal({}, type_=JSONB()),
        )
        existing_runs = func.coalesce(
            document_table.c.metadata["document_intelligence_runs"],
            literal([], type_=JSONB()),
        )
        updated_metadata = func.jsonb_set(
            metadata_value,
            literal(["document_intelligence_runs"], type_=ARRAY(Text)),
            existing_runs.op("||")(literal([result], type_=JSONB())),
            True,
        )
        statement = (
            update(document_table)
            .where(
                document_table.c.document_id == UUID(str(document_id)),
                document_table.c.organization_id == UUID(str(organization_id)),
            )
            .values(metadata=updated_metadata)
        )

        with engine.begin() as connection:
            updated = connection.execute(statement)
            if updated.rowcount != 1:
                raise ValueError("Document not found or access denied.")

    def remove_claim_document(
        self, *, claim_id: UUID, document_id: UUID, organization_id: UUID, user_id: UUID,
    ) -> bool:
        """Remove the claim association while retaining the source and its history."""
        engine, document = self._database("document")
        scope = (
            document.c.document_id == document_id,
            document.c.organization_id == organization_id,
        )
        with engine.begin() as connection:
            row = connection.execute(
                select(document.c.metadata).where(*scope).with_for_update()
            ).one_or_none()
            if row is None:
                return False
            metadata = dict(row[0] or {})
            fields = ("claim_id", "canonical_claim_id")
            removed = {field: metadata[field] for field in fields if metadata.get(field) == str(claim_id)}
            if not removed:
                return False
            for field in removed:
                del metadata[field]
            metadata.setdefault("claim_document_removals", []).append({
                "association": removed,
                "removed_by": str(user_id),
                "removed_at": datetime.now(timezone.utc).isoformat(),
            })
            connection.execute(update(document).where(*scope).values(metadata=metadata))
        return True

    def find_by_claim_id(
        self,
        claim_id: str,
        organization_id: str,
    ) -> list[dict]:
        """Retrieve documents associated with a canonical claim ID stored in metadata."""
        str_claim_id = str(claim_id)
        try:
            org_uuid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return []

        engine, document_table = self._database("document")

        try:
            query = (
                select(document_table)
                .where(
                    document_table.c.organization_id == org_uuid,
                    or_(
                        document_table.c.metadata["claim_id"].astext == str_claim_id,
                        document_table.c.metadata["canonical_claim_id"].astext == str_claim_id,
                    ),
                )
                .order_by(document_table.c.created_at.desc())
            )
            with engine.connect() as connection:
                results = connection.execute(query).mappings().all()
            return [dict(result) for result in results]
        except Exception:
            # Fallback for non-PostgreSQL dialects or test mocks lacking .astext
            query = (
                select(document_table)
                .where(document_table.c.organization_id == org_uuid)
                .order_by(document_table.c.created_at.desc())
            )
            with engine.connect() as connection:
                results = connection.execute(query).mappings().all()
            matched = []
            for r in results:
                m = r.get("metadata") or {}
                if m.get("claim_id") == str_claim_id or m.get("canonical_claim_id") == str_claim_id:
                    matched.append(dict(r))
            return matched

    def validate_canonical_claim_ownership(
        self,
        claim_id: str,
        organization_id: str,
    ) -> dict | None:
        """Verify that a canonical claim (or intake) exists and belongs to the specified provider."""
        try:
            cid = UUID(str(claim_id))
            oid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return None

        # 1. Check canonical_claim
        try:
            engine, canonical_table = self._database("canonical_claim")
            query = select(
                canonical_table.c.canonical_claim_id,
                canonical_table.c.provider_organization_id,
                canonical_table.c.source_claim_id,
                canonical_table.c.registration_version,
            ).where(
                canonical_table.c.canonical_claim_id == cid,
                canonical_table.c.provider_organization_id == oid,
            )
            with engine.connect() as connection:
                row = connection.execute(query).mappings().first()
                if row:
                    return dict(row)
        except Exception:
            pass

        # 2. Check claim_intake
        try:
            engine, intake_table = self._database("claim_intake")
            query = select(
                intake_table.c.intake_id,
                intake_table.c.provider_organization_id,
                intake_table.c.source_claim_id,
                intake_table.c.intake_status,
            ).where(
                intake_table.c.intake_id == cid,
                intake_table.c.provider_organization_id == oid,
            )
            with engine.connect() as connection:
                row = connection.execute(query).mappings().first()
                if row:
                    return dict(row)
        except Exception:
            pass

        return None

    def claim_exists_for_any_org(self, claim_id: str) -> bool:
        """Check if claim exists under any tenant to distinguish 404 from 403."""
        try:
            cid = UUID(str(claim_id))
        except (ValueError, TypeError, AttributeError):
            return False

        try:
            engine, canonical_table = self._database("canonical_claim")
            with engine.connect() as connection:
                if connection.execute(
                    select(canonical_table.c.canonical_claim_id).where(canonical_table.c.canonical_claim_id == cid)
                ).first() is not None:
                    return True
        except Exception:
            pass

        try:
            engine, intake_table = self._database("claim_intake")
            with engine.connect() as connection:
                if connection.execute(
                    select(intake_table.c.intake_id).where(intake_table.c.intake_id == cid)
                ).first() is not None:
                    return True
        except Exception:
            pass

        return False

    def find_versions_by_document_id(
        self,
        document_id: str,
        organization_id: str,
    ) -> list[dict]:
        """Retrieve all versions of a document under the organization scope."""
        try:
            doc_uuid = UUID(str(document_id))
            org_uuid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return []

        engine, document_table = self._database("document")
        _, version_table = self._database("document_version")

        query = (
            select(version_table)
            .select_from(
                document_table.join(
                    version_table,
                    document_table.c.document_id == version_table.c.document_id,
                )
            )
            .where(
                document_table.c.document_id == doc_uuid,
                document_table.c.organization_id == org_uuid,
            )
            .order_by(version_table.c.version_number.desc())
        )
        with engine.connect() as connection:
            results = connection.execute(query).mappings().all()
        return [dict(r) for r in results]

    def list_documents_by_organization(
        self,
        organization_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        """List documents owned by the organization."""
        try:
            org_uuid = UUID(str(organization_id))
        except (ValueError, TypeError, AttributeError):
            return []

        engine, document_table = self._database("document")
        query = (
            select(document_table)
            .where(document_table.c.organization_id == org_uuid)
            .order_by(document_table.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        with engine.connect() as connection:
            results = connection.execute(query).mappings().all()
        return [dict(r) for r in results]

    def find_evidence_version(self, document_id: UUID, organization_id: UUID, version: int):
        """Resolve an immutable evidence version under the document owner's scope."""
        engine, document = self._database("document")
        _, versions = self._database("document_version")
        query = select(
            document.c.dispute_id, versions.c.metadata, versions.c.content_sha256,
        ).select_from(document.join(versions, document.c.document_id == versions.c.document_id)).where(
            document.c.document_id == document_id,
            document.c.organization_id == organization_id,
            versions.c.version_number == version,
        )
        with engine.connect() as connection:
            return connection.execute(query).mappings().one_or_none()
