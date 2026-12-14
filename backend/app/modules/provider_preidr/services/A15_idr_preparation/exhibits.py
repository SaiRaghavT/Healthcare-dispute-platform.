"""Resolve scoped document versions and verify their stored bytes."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import ExhibitReference, VerifiedIdrExhibit
from backend.app.modules.provider_preidr.services.A08_document_processing.checksum import calculate_sha256
from backend.app.modules.provider_preidr.services.A08_document_processing.storage import LocalDocumentStorage
from backend.app.modules.provider_preidr.services.A08_document_processing.validator import DocumentValidator


class ExhibitVerificationError(ValueError):
    """An exhibit is unavailable or differs from the reviewed version."""


def read_verified_exhibit(
    db: Session, *, reference: ExhibitReference, storage: LocalDocumentStorage,
    organization_id: UUID, claim_id: UUID, dispute_id: UUID | None,
    reviewed_at: datetime | None = None,
    claim_ids: tuple[UUID, ...] | None = None,
) -> tuple[bytes, str | None]:
    label = f"Exhibit {reference.document_id} version {reference.document_version}"
    scoped_ids = tuple(dict.fromkeys(claim_ids)) if claim_ids else (claim_id,)
    dispute_clause = "d.dispute_id = :dispute_id" if dispute_id is not None else "d.dispute_id IS NULL"
    params: dict[str, object] = {
        "document_id": reference.document_id,
        "version": reference.document_version,
        "organization_id": organization_id,
        "dispute_id": dispute_id,
    }
    if len(scoped_ids) == 1:
        claim_clause = "v.metadata->>'claim_id' = :claim_id"
        params["claim_id"] = str(scoped_ids[0])
    else:
        placeholders = []
        for idx, cid in enumerate(scoped_ids):
            key = f"claim_id_{idx}"
            placeholders.append(f":{key}")
            params[key] = str(cid)
        claim_clause = f"v.metadata->>'claim_id' IN ({', '.join(placeholders)})"
    row = db.execute(text(f"""
        SELECT v.storage_uri, v.content_sha256, v.file_size_bytes, v.mime_type, v.created_at
        FROM public.document_version AS v
        JOIN public.document AS d ON d.document_id = v.document_id
        WHERE d.document_id = :document_id AND v.version_number = :version
          AND d.organization_id = :organization_id AND {dispute_clause}
          AND {claim_clause}
          AND NOT EXISTS (
              SELECT 1 FROM public.document_version AS newer
              WHERE newer.document_id = v.document_id AND newer.version_number > v.version_number
          )
    """), params).one_or_none()
    if row is None:
        raise ExhibitVerificationError(f"{label} is unavailable for this claim and dispute.")
    if reviewed_at is not None and (row.created_at is None or row.created_at > reviewed_at):
        raise ExhibitVerificationError(f"{label} requires a new A10 review of this version.")
    if (
        row.content_sha256 != reference.sha256 or row.file_size_bytes is None
        or not 0 < row.file_size_bytes <= DocumentValidator.MAX_FILE_SIZE
    ):
        raise ExhibitVerificationError(f"{label} has a mismatched checksum or an unsupported recorded size.")
    try:
        contents = storage.read(row.storage_uri)
    except (OSError, ValueError) as exc:
        raise ExhibitVerificationError(f"{label} could not be read from document storage.") from exc
    if len(contents) != row.file_size_bytes or calculate_sha256(contents) != reference.sha256:
        raise ExhibitVerificationError(f"{label} failed file size or SHA-256 verification.")
    return contents, row.mime_type


def verify_exhibits(
    db: Session, *, references: tuple[ExhibitReference, ...],
    organization_id: UUID, claim_id: UUID, dispute_id: UUID | None,
    review_dates: dict[UUID, datetime] | None = None,
    claim_ids: tuple[UUID, ...] | None = None,
) -> tuple[tuple[VerifiedIdrExhibit, ...], tuple[str, ...]]:
    if not references:
        return (), ("Select the exact document versions to include as exhibits.",)
    storage = LocalDocumentStorage()
    verified = []
    deficiencies = []
    for reference in references:
        try:
            contents, _ = read_verified_exhibit(
                db, reference=reference, storage=storage, organization_id=organization_id,
                claim_id=claim_id, dispute_id=dispute_id,
                reviewed_at=(review_dates or {}).get(reference.document_id),
                claim_ids=claim_ids,
            )
        except ExhibitVerificationError as exc:
            deficiencies.append(str(exc))
            continue
        verified.append(VerifiedIdrExhibit(reference=reference, size_bytes=len(contents)))
    return tuple(verified), tuple(deficiencies)
