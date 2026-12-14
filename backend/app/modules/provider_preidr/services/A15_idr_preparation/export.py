"""Build a review-approved, downloadable IDR handoff bundle."""

from dataclasses import dataclass
from datetime import timezone
from hashlib import file_digest
import json
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from uuid import UUID
from zipfile import ZipFile, ZipInfo

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import SavedIdrPackage
from backend.app.modules.provider_preidr.services.A08_document_processing.storage import LocalDocumentStorage

from .exhibits import ExhibitVerificationError, read_verified_exhibit
from .repository import manifest_bytes, manifest_digest
from .service import IdrPreparationBlocked, prepare_idr_draft


EXHIBIT_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/tiff": ".tiff",
}


@dataclass(frozen=True)
class IdrPackageExport:
    file: BinaryIO
    sha256: str
    size_bytes: int


def validate_current_package(
    db: Session, *, saved: SavedIdrPackage, authorized_organization_id: UUID,
) -> None:
    current = prepare_idr_draft(
        db, request=saved.draft.manifest.inputs, authorized_organization_id=authorized_organization_id,
    )
    if current.unresolved_deficiencies or saved.draft.unresolved_deficiencies:
        raise IdrPreparationBlocked("Resolve the package deficiencies and save a new version.")
    if manifest_digest(current) != saved.manifest_sha256 or manifest_digest(saved.draft) != saved.manifest_sha256:
        raise IdrPreparationBlocked("The package inputs changed. Save a new draft and obtain sign-off.")


def build_idr_export(
    db: Session, *, saved: SavedIdrPackage, authorized_organization_id: UUID,
) -> IdrPackageExport:
    manifest = saved.draft.manifest
    approval = saved.sign_off
    if manifest.organization_id != authorized_organization_id:
        raise IdrPreparationBlocked("The package is unavailable for this organization.")
    if saved.status != "APPROVED" or approval is None or approval.manifest_sha256 != saved.manifest_sha256:
        raise IdrPreparationBlocked("Human sign-off on the exact package version is required before export.")
    validate_current_package(db, saved=saved, authorized_organization_id=authorized_organization_id)

    storage = LocalDocumentStorage()
    bundle = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    try:
        with ZipFile(bundle, "w") as archive:
            _write_member(archive, "manifest.json", manifest_bytes(saved.draft))
            utc_approval = approval.model_copy(update={"reviewed_at": approval.reviewed_at.astimezone(timezone.utc)})
            _write_member(archive, "review-sign-off.json", utc_approval.model_dump_json(indent=2))
            _write_member(archive, "case-summary.txt", _case_summary(saved))
            index = []
            claim_ids = tuple(item.reference.claim_id for item in manifest.batch_claims) or (manifest.claim_id,)
            for number, exhibit in enumerate(manifest.verified_exhibits, start=1):
                reference = exhibit.reference
                contents, mime_type = read_verified_exhibit(
                    db, reference=reference, storage=storage, organization_id=authorized_organization_id,
                    claim_id=manifest.claim_id, dispute_id=manifest.dispute_id,
                    claim_ids=claim_ids,
                )
                extension = EXHIBIT_EXTENSIONS.get(mime_type, ".bin")
                path = f"exhibits/{number:02d}-{reference.document_id}-v{reference.document_version}{extension}"
                _write_member(archive, path, contents)
                index.append({
                    "path": path, "size_bytes": len(contents), "mime_type": mime_type,
                    **reference.model_dump(mode="json"),
                })
            _write_member(archive, "exhibit-index.json", json.dumps({
                "schema_version": "1.0",
                "package_id": str(saved.package_id),
                "package_version": saved.version,
                "manifest_sha256": saved.manifest_sha256,
                "exhibits": index,
            }, indent=2))
        size = bundle.tell()
        bundle.seek(0)
        digest = file_digest(bundle, "sha256").hexdigest()
        bundle.seek(0)
        return IdrPackageExport(file=bundle, sha256=digest, size_bytes=size)
    except ExhibitVerificationError as exc:
        bundle.close()
        raise IdrPreparationBlocked(str(exc)) from exc
    except BaseException:
        bundle.close()
        raise


def _write_member(archive: ZipFile, path: str, contents: bytes | str) -> None:
    # Fixed metadata and stored bytes make the bundle hash reproducible.
    member = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
    member.create_system = 3
    member.external_attr = 0o100600 << 16
    archive.writestr(member, contents)


def _case_summary(saved: SavedIdrPackage) -> str:
    manifest = saved.draft.manifest
    claims = manifest.batch_claims or (manifest.claim_financials,)
    billed = sum(item.billed for item in claims)
    allowed = sum(item.allowed for item in claims)
    paid = sum(item.paid for item in claims)
    underpayment = sum(item.potential_underpayment for item in claims)
    claim_line = (
        f"Batch ({len(claims)} claims): {', '.join(str(item.reference.claim_id) for item in claims)}"
        if len(claims) > 1
        else f"Claim {manifest.claim_id}"
    )
    return "\n".join((
        "Federal IDR case summary for Provider CRM",
        f"Package {saved.package_id}, version {saved.version}",
        f"Dispute {manifest.dispute_id}" if manifest.dispute_id else "Pre-IDR Draft (no dispute linked)",
        claim_line,
        "",
        f"Filing window {manifest.filing_window_start} through {manifest.filing_window_end}",
        f"Filing window checked on {manifest.filing_window_checked_on}",
        f"A05 eligibility determination {manifest.inputs.eligibility_determination_id}",
        f"A06 deadline assessment {manifest.inputs.deadline_assessment_id}",
        f"A12 financial consolidation {manifest.inputs.consolidation_id}, version {manifest.inputs.consolidation_version}",
        "",
        f"Billed amount {manifest.currency} {billed}",
        f"Allowed amount {manifest.currency} {allowed}",
        f"Paid amount {manifest.currency} {paid}",
        f"Potential underpayment {manifest.currency} {underpayment}",
        "",
        f"Verified exhibits {len(manifest.verified_exhibits)}",
        f"Manifest SHA-256 {saved.manifest_sha256}",
        "",
    ))
