"""Store and approve immutable, provider-scoped A15 package versions."""

from hashlib import sha256
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import (
    IdrPackageDraft, IdrPackageHandoff, PackageSignOff, SavedIdrPackage,
)
from backend.app.modules.provider_preidr.models.idr_preparation import (
    IdrPackageHandoffRecord, IdrPackageRecord, IdrPackageSignOffRecord,
)


def manifest_bytes(draft: IdrPackageDraft) -> bytes:
    manifest = draft.manifest.model_dump(mode="json")
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def manifest_digest(draft: IdrPackageDraft) -> str:
    return sha256(manifest_bytes(draft)).hexdigest()


def _saved(
    row: IdrPackageRecord, approval: IdrPackageSignOffRecord | None,
    handoff: IdrPackageHandoffRecord | None = None,
) -> SavedIdrPackage:
    return SavedIdrPackage(
        package_id=row.package_id, version=row.version, created_by=row.created_by, created_at=row.created_at,
        manifest_sha256=row.manifest_sha256, draft=IdrPackageDraft.model_validate(row.draft),
        status="APPROVED" if approval else "DRAFT",
        sign_off=PackageSignOff(
            reviewer_id=approval.reviewer_id, reviewed_at=approval.reviewed_at, manifest_sha256=row.manifest_sha256,
        ) if approval else None,
        handoff=IdrPackageHandoff.model_validate(handoff, from_attributes=True) if handoff else None,
    )


def lock_package(db: Session, *, organization_id: UUID, package_id: UUID) -> bool:
    """Serialize revisions, approvals and handoffs using the immutable first version."""
    package = IdrPackageRecord
    return db.scalar(select(package.package_id).where(
        package.organization_id == organization_id, package.package_id == package_id, package.version == 1,
    ).with_for_update()) is not None


def get_package(
    db: Session, *, organization_id: UUID, package_id: UUID, version: int | None = None,
) -> SavedIdrPackage | None:
    package, approval = IdrPackageRecord, IdrPackageSignOffRecord
    handoff = IdrPackageHandoffRecord
    query = select(package, approval, handoff).outerjoin_from(package, approval).outerjoin_from(approval, handoff).where(
        package.organization_id == organization_id, package.package_id == package_id,
    )
    if version is None:
        query = query.order_by(package.version.desc()).limit(1)
    else:
        query = query.where(package.version == version)
    row = db.execute(query).one_or_none()
    return _saved(*row) if row is not None else None


def append_package(
    db: Session, *, package_id: UUID, version: int, created_by: UUID, draft: IdrPackageDraft,
) -> SavedIdrPackage:
    row = IdrPackageRecord(
        organization_id=draft.manifest.organization_id, package_id=package_id, version=version,
        created_by=created_by, manifest_sha256=manifest_digest(draft), draft=draft.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    return _saved(row, None)


def record_sign_off(db: Session, *, saved: SavedIdrPackage, reviewer_id: UUID) -> PackageSignOff:
    row = IdrPackageSignOffRecord(
        organization_id=saved.draft.manifest.organization_id,
        package_id=saved.package_id, version=saved.version, reviewer_id=reviewer_id,
    )
    db.add(row)
    db.flush()
    return PackageSignOff(reviewer_id=reviewer_id, reviewed_at=row.reviewed_at, manifest_sha256=saved.manifest_sha256)


def record_handoff(
    db: Session, *, saved: SavedIdrPackage, released_by: UUID, bundle_sha256: str,
) -> IdrPackageHandoff:
    row = IdrPackageHandoffRecord(
        organization_id=saved.draft.manifest.organization_id, package_id=saved.package_id,
        version=saved.version, released_by=released_by, bundle_sha256=bundle_sha256,
    )
    db.add(row)
    db.flush()
    return IdrPackageHandoff.model_validate(row, from_attributes=True)
