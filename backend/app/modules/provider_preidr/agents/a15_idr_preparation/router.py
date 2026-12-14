"""Authenticated A15 package preparation and human approval endpoints."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from backend.app.core.database import get_db
from backend.app.core.human_auth import require_permission
from backend.app.modules.provider_preidr.services.A15_idr_preparation.export import build_idr_export, validate_current_package
from backend.app.modules.provider_preidr.services.A15_idr_preparation.repository import (
    get_package, lock_package, record_handoff, record_sign_off,
)
from backend.app.modules.provider_preidr.services.A15_idr_preparation.service import (
    IdrPreparationBlocked, save_idr_draft,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext, get_provider_context, require_active_dispute_party,
)

from .schemas import (
    PrepareIdrPackageRequest, RecordIdrHandoff, ReviseIdrPackageRequest,
    SavedIdrPackage, SignOffIdrPackage,
)


router = APIRouter(prefix="/idr-preparation", tags=["IDR Preparation"])
Provider = Annotated[ProviderContext, Depends(get_provider_context)]
Database = Annotated[Session, Depends(get_db)]
Version = Annotated[int, Path(ge=1)]
CanRead = Depends(require_permission("underpayment:view"))
CanPrepare = Depends(require_permission("underpayment:execute"))
CanReview = Depends(require_permission("idr:review"))


def _save(
    db: Session, request: PrepareIdrPackageRequest, provider: ProviderContext,
    package_id: UUID, version: int, expected_claim_id: UUID | None = None,
) -> SavedIdrPackage:
    if request.dispute_id is not None:
        require_active_dispute_party(dispute_id=request.dispute_id, organization_id=provider.organization_id)
    try:
        saved = save_idr_draft(
            db, request=request, organization_id=provider.organization_id, created_by=provider.user_id,
            package_id=package_id, version=version, expected_claim_id=expected_claim_id,
        )
    except IdrPreparationBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.commit()
    return saved


def _read(db: Session, provider: ProviderContext, package_id: UUID, version: int | None) -> SavedIdrPackage:
    saved = get_package(db, organization_id=provider.organization_id, package_id=package_id, version=version)
    if saved is None:
        raise HTTPException(status_code=404, detail="IDR package version not found.")
    if saved.draft.manifest.dispute_id is not None:
        require_active_dispute_party(
            dispute_id=saved.draft.manifest.dispute_id, organization_id=provider.organization_id,
        )
    return saved


def _latest_for_write(db: Session, provider: ProviderContext, package_id: UUID) -> SavedIdrPackage:
    if not lock_package(db, organization_id=provider.organization_id, package_id=package_id):
        raise HTTPException(status_code=404, detail="IDR package not found.")
    return _read(db, provider, package_id, None)


@router.post("/packages", status_code=201, dependencies=[CanPrepare])
def create_draft(request: PrepareIdrPackageRequest, provider: Provider, db: Database) -> SavedIdrPackage:
    """Prepare a single-claim draft from current A05, A06, A10 and A12 results and exact A08 exhibits."""
    return _save(db, request, provider, uuid4(), 1)


@router.post("/packages/{package_id}/versions", status_code=201, dependencies=[CanPrepare])
def revise_draft(
    package_id: UUID, request: ReviseIdrPackageRequest, provider: Provider, db: Database,
) -> SavedIdrPackage:
    """Append a draft version for the same claim and dispute using the latest expected version."""
    latest = _latest_for_write(db, provider, package_id)
    if latest.version != request.expected_version:
        raise HTTPException(status_code=409, detail="A newer package version already exists.")
    prior = latest.draft.manifest
    if request.dispute_id != prior.dispute_id:
        raise HTTPException(status_code=409, detail="A revision must retain the original dispute.")
    draft_request = PrepareIdrPackageRequest.model_validate(
        request.model_dump(exclude={"expected_version"}),
    )
    return _save(db, draft_request, provider, package_id, latest.version + 1, prior.claim_id)


@router.get("/packages/{package_id}/versions/{version}", dependencies=[CanRead])
def read_version(package_id: UUID, version: Version, provider: Provider, db: Database) -> SavedIdrPackage:
    """Retrieve a saved package version and any recorded sign-off and handoff."""
    return _read(db, provider, package_id, version)


@router.post("/packages/{package_id}/versions/{version}/sign-off", dependencies=[CanRead, CanReview])
def sign_off_version(
    package_id: UUID, version: Version, request: SignOffIdrPackage, provider: Provider, db: Database,
) -> SavedIdrPackage:
    """Certify the exact manifest checksum after reviewing the initiation checklist and exhibits."""
    saved = _latest_for_write(db, provider, package_id)
    if saved.version != version or request.manifest_sha256 != saved.manifest_sha256:
        raise HTTPException(status_code=409, detail="Review the latest exact package version and manifest checksum.")
    try:
        validate_current_package(db, saved=saved, authorized_organization_id=provider.organization_id)
    except IdrPreparationBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if saved.sign_off is not None:
        return saved
    approval = record_sign_off(db, saved=saved, reviewer_id=provider.user_id)
    db.commit()
    return saved.model_copy(update={"status": "APPROVED", "sign_off": approval})


@router.get(
    "/packages/{package_id}/versions/{version}/export",
    dependencies=[CanRead, CanReview],
    response_class=StreamingResponse,
    responses={200: {
        "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        "headers": {"X-A15-Bundle-SHA256": {
            "description": "SHA-256 of the downloaded ZIP. Use this checksum when recording the manual handoff.",
            "schema": {"type": "string"},
        }},
    }},
)
def export_version(package_id: UUID, version: Version, provider: Provider, db: Database) -> StreamingResponse:
    """Download the latest signed package with its manifest, review record, summary, exhibit index and files."""
    saved = _latest_for_write(db, provider, package_id)
    if saved.version != version:
        raise HTTPException(status_code=409, detail="Only the latest package version can be exported.")
    try:
        bundle = build_idr_export(db, saved=saved, authorized_organization_id=provider.organization_id)
    except IdrPreparationBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        db.commit()
    except BaseException:
        bundle.file.close()
        raise
    return StreamingResponse(
        iter(lambda: bundle.file.read(64 * 1024), b""),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="idr-package-{package_id}-v{version}.zip"',
            "Content-Length": str(bundle.size_bytes),
            "Cache-Control": "no-store",
            "X-A15-Bundle-SHA256": bundle.sha256,
        },
        background=BackgroundTask(bundle.file.close),
    )


@router.post("/packages/{package_id}/versions/{version}/handoff", dependencies=[CanRead, CanReview])
def handoff_version(
    package_id: UUID, version: Version, request: RecordIdrHandoff, provider: Provider, db: Database,
) -> SavedIdrPackage:
    """Record the reviewer's manual handoff of the approved export to Provider CRM."""
    latest = _latest_for_write(db, provider, package_id)
    saved = latest if latest.version == version else _read(db, provider, package_id, version)
    if saved.handoff is not None:
        if request.bundle_sha256 != saved.handoff.bundle_sha256:
            raise HTTPException(status_code=409, detail="A handoff is already recorded for a different ZIP checksum.")
        return saved
    if latest.version != version:
        raise HTTPException(status_code=409, detail="Only the latest package version can be handed off.")
    try:
        bundle = build_idr_export(db, saved=saved, authorized_organization_id=provider.organization_id)
    except IdrPreparationBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    bundle.file.close()
    if request.bundle_sha256 != bundle.sha256:
        raise HTTPException(status_code=409, detail="The ZIP checksum does not match the approved package export.")
    handoff = record_handoff(db, saved=saved, released_by=provider.user_id, bundle_sha256=bundle.sha256)
    db.commit()
    return saved.model_copy(update={"handoff": handoff})
