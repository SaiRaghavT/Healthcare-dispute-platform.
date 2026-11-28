"""Remittance evidence and review API.

Normalized Contract v1.0 evidence remains the only persistence path for
authoritative adjudications. Raw uploads are structurally parsed and projected
for review, with every semantic result explicitly marked unverified.
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, get_current_principal, require_permission
from backend.app.modules.provider_preidr.schemas.reviewer_association import (
    AssociationDecisionRecordResponse,
    AssociationDecisionSubmission,
    AssociationProposal,
    AssociationType,
    CanonicalRemittanceIntegrationRequest,
    CanonicalRemittanceIntegrationResponse,
    DecisionListResponse,
    PendingProposalsListResponse,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_canonical_integration_service import (
    AssociationRequirementError,
    CanonicalRemittanceIntegrationError,
    CanonicalTenantBoundaryError,
    SemanticVerificationGateError,
    integrate_reviewed_remittance_to_canonical,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity_resolution import (
    load_reviewed_organization_identifiers,
    resolve_party_identity,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_association_review_service import (
    _load_persisted_decisions_map,
    generate_proposal_id,
    list_association_proposals,
    list_reviewer_decisions,
    record_reviewer_association_decision,
)
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReconciliationRecord,
    RemittanceReviewerResolutionRecord,
    RemittanceBatchReviewRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.schemas.remittance import (
    CanonicalClaimTarget,
    RemittanceBatch,
    ReviewerResolution,
    StagedClaimTarget,
    ValidatedRemittanceEvidenceSubmission,
    RemittanceBatchReview,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import file_idempotency_key
from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import (
    active_lineage_is_valid,
    batch_eligibility,
    evidence_acceptance_status,
    target_identity,
    validation_fingerprint,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_matching import (
    ClaimCandidate,
    match_adjudication,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    X12SemanticMappingError,
    project_835_bytes,
    projection_payload,
)
from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import X12ParseError
from backend.app.modules.provider_preidr.services.remittance.correction_chain import (
    resolve_cross_batch_chain,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    CorrectionLineageConflict,
    DuplicateRemittanceError,
    InvalidPersistedRemittanceEvidence,
    append_match_decision,
    append_reviewer_resolution,
    persist_transaction_reconciliation,
    persist_validated_batch,
)
from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import (
    ArtifactAuthorizationError,
    LocalProtectedArtifactStore,
)
from backend.app.modules.provider_preidr.schemas.remittance import ProtectedArtifactRef

router = APIRouter(prefix="/api/v1/provider-preidr", tags=["Remittance Evidence"])


@dataclass(frozen=True)
class AuthenticatedClient:
    client_id: str
    scopes: frozenset[str]


def require_remittance_token(authorization: str | None = Header(default=None)) -> AuthenticatedClient:
    expected = os.getenv("REMITTANCE_API_TOKEN")
    client_id = os.getenv("REMITTANCE_API_CLIENT_ID", "").strip()
    if not expected or not client_id:
        raise HTTPException(status_code=503, detail={"code": "AUTH_NOT_CONFIGURED", "message": "Remittance client authentication is not configured."})
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "A valid bearer token is required."}, headers={"WWW-Authenticate": "Bearer"})
    scopes = frozenset(value.strip() for value in os.getenv("REMITTANCE_API_SCOPES", "").split(",") if value.strip())
    return AuthenticatedClient(client_id=client_id, scopes=scopes)


def require_scope(scope: str):
    def dependency(client: AuthenticatedClient = Depends(require_remittance_token)) -> AuthenticatedClient:
        if scope not in client.scopes:
            raise HTTPException(status_code=403, detail={"code": "INSUFFICIENT_SCOPE", "message": f"Required client scope: {scope}"})
        return client
    return dependency


@router.post("/remittance-batches", status_code=status.HTTP_201_CREATED)
def create_remittance_batch(
    submission: RemittanceBatch | ValidatedRemittanceEvidenceSubmission,
    sender_id: str | None = Header(default=None, alias="X-Remittance-Sender"),
    client: AuthenticatedClient = Depends(require_scope("remittance:ingest")),
    db: Session = Depends(get_db),
):
    if sender_id and sender_id != client.client_id:
        raise HTTPException(status_code=403, detail={"code": "SENDER_ID_MISMATCH", "message": "Sender identity is derived from the authenticated API client."})
    sender_id = client.client_id
    batch = submission.batch if isinstance(submission, ValidatedRemittanceEvidenceSubmission) else submission
    reconciliations = submission.reconciliations if isinstance(submission, ValidatedRemittanceEvidenceSubmission) else ()
    artifact_record = db.get(RemittanceArtifactRecord, batch.provenance.artifact.artifact_id)
    if artifact_record is None or artifact_record.content_sha256 != batch.provenance.artifact.content_sha256:
        raise HTTPException(status_code=422, detail={"code": "ARTIFACT_REFERENCE_INVALID", "message": "Batch must reference a previously uploaded protected artifact with a matching hash."})
    try:
        artifact_store = LocalProtectedArtifactStore.from_environment()
        if not artifact_store.exists(batch.provenance.artifact):
            raise HTTPException(status_code=422, detail={"code": "ARTIFACT_INTEGRITY_FAILURE", "message": "Protected artifact is missing or its content hash does not match."})
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail={"code": "ARTIFACT_STORAGE_NOT_CONFIGURED", "message": str(exc)}) from exc
    try:
        persisted = persist_validated_batch(
            db,
            batch=batch,
            sender_id=sender_id,
            artifact_metadata=batch.provenance.artifact.model_dump(mode="json"),
            reconciliations=reconciliations,
        )
        db.commit()
    except DuplicateRemittanceError as exc:
        db.rollback()
        return {"batch_id": str(exc.batch_id), "status": "DUPLICATE", "idempotency_key": file_idempotency_key(sender_id, batch.provenance.artifact.content_sha256)}
    except CorrectionLineageConflict as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={
                "code": "CORRECTION_LINEAGE_CONFLICT",
                "message": "Adjudication correction lineage conflicts with persisted evidence.",
                "findings": exc.findings,
            },
        ) from exc
    except Exception:
        db.rollback()
        raise
    return {"batch_id": str(persisted.batch_id), "status": batch.ingestion.disposition, "correction_lineage": persisted.correction_lineage, "validation": batch.validation.model_dump(mode="json"), "transaction_count": len(batch.transactions), "adjudication_count": sum(len(tx.claims) for tx in batch.transactions)}


@router.post("/remittance-artifacts", status_code=201)
async def upload_remittance_artifact(
    request: Request,
    filename: str = Header(alias="X-Artifact-Filename"),
    client: AuthenticatedClient = Depends(require_scope("remittance:ingest")),
    db: Session = Depends(get_db),
):
    try:
        store = LocalProtectedArtifactStore.from_environment()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail={"code": "ARTIFACT_STORAGE_NOT_CONFIGURED", "message": str(exc)}) from exc
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            content_length_value = int(content_length)
            if content_length_value < 0:
                raise ValueError("Content-Length cannot be negative.")
            if content_length_value > store.max_file_bytes:
                raise HTTPException(status_code=413, detail={"code": "ARTIFACT_TOO_LARGE", "message": "Artifact exceeds configured maximum size."})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_CONTENT_LENGTH", "message": "Content-Length must be numeric."}) from exc
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > store.max_file_bytes:
            raise HTTPException(status_code=413, detail={"code": "ARTIFACT_TOO_LARGE", "message": "Artifact exceeds configured maximum size."})
    try:
        artifact = store.store(bytes(data), filename=filename, content_type=request.headers.get("content-type"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_ARTIFACT", "message": str(exc)}) from exc
    prior = db.scalar(select(RemittanceArtifactRecord).where(RemittanceArtifactRecord.content_sha256 == artifact.content_sha256))
    if prior is None:
        db.add(RemittanceArtifactRecord(
            artifact_id=artifact.artifact_id,
            storage_key=artifact.storage_key,
            content_sha256=artifact.content_sha256,
            access_policy_id=artifact.access_policy_id,
            retention_policy_id=artifact.retention_policy_id,
            uploaded_by_client_id=client.client_id,
        ))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            prior = db.scalar(select(RemittanceArtifactRecord).where(RemittanceArtifactRecord.content_sha256 == artifact.content_sha256))
            if prior is None:
                raise
            artifact = ProtectedArtifactRef(
                artifact_id=prior.artifact_id,
                storage_key=prior.storage_key,
                content_sha256=prior.content_sha256,
                access_policy_id=prior.access_policy_id,
                retention_policy_id=prior.retention_policy_id,
            )
        except Exception:
            db.rollback()
            raise
    else:
        artifact = ProtectedArtifactRef(
            artifact_id=prior.artifact_id,
            storage_key=prior.storage_key,
            content_sha256=prior.content_sha256,
            access_policy_id=prior.access_policy_id,
            retention_policy_id=prior.retention_policy_id,
        )
    # Projection runs only after structural 835 validation. Raw bytes remain
    # authoritative source; candidate output is never normalized or accepted.
    try:
        projections = project_835_bytes(bytes(data))
    except X12ParseError as exc:
        return {
            "artifact_id": str(artifact.artifact_id),
            "content_sha256": artifact.content_sha256,
            "size_bytes": len(data),
            "stored": True,
            "structural_status": "INVALID",
            "transaction_count": 0,
            "structural_findings": [str(exc)],
            "semantic_mapping_status": "NOT_PROJECTED",
        }
    except X12SemanticMappingError as exc:
        return {
            "artifact_id": str(artifact.artifact_id),
            "content_sha256": artifact.content_sha256,
            "size_bytes": len(data),
            "stored": True,
            "structural_status": "VALID",
            "transaction_count": None,
            "structural_findings": [],
            "semantic_mapping_status": "UNVERIFIED_REVIEW_REQUIRED",
            "projection_findings": [str(exc)],
        }

    return {
        "artifact_id": str(artifact.artifact_id),
        "content_sha256": artifact.content_sha256,
        "size_bytes": len(data),
        "stored": True,
        "structural_status": "VALID",
        "transaction_count": len(projections),
        "structural_findings": [],
        "semantic_mapping_status": "UNVERIFIED_PROJECTED",
        "projection_summary": {
            "claim_occurrences": sum(len(item.claims) for item in projections),
            "service_line_candidates": sum(
                len(claim.service_lines) for item in projections for claim in item.claims
            ),
            "adjustments": sum(
                len(claim.claim_adjustments)
                + sum(len(line.adjustments) for line in claim.service_lines)
                for item in projections for claim in item.claims
            ),
            "provider_adjustment_segments": sum(
                len(item.provider_adjustment_segments) for item in projections
            ),
            "mapping_status": "UNVERIFIED",
        },
    }


@router.get("/remittance-artifacts/{artifact_id}/projection")
def get_remittance_artifact_projection(
    artifact_id: UUID,
    provider_organization_id: UUID | None = Query(None),
    client: AuthenticatedClient = Depends(require_scope("remittance:review")),
    db: Session = Depends(get_db),
):
    """Recompute an unverified projection from an immutable artifact for its uploader."""
    row = db.get(RemittanceArtifactRecord, artifact_id)
    if row is None:
        raise HTTPException(404, detail={"code": "ARTIFACT_NOT_FOUND", "message": "Protected artifact was not found."})
    if row.uploaded_by_client_id != client.client_id:
        raise HTTPException(403, detail={"code": "ARTIFACT_FORBIDDEN", "message": "Artifact access is not authorized."})
    artifact = ProtectedArtifactRef(
        artifact_id=row.artifact_id,
        storage_key=row.storage_key,
        content_sha256=row.content_sha256,
        access_policy_id=row.access_policy_id,
        retention_policy_id=row.retention_policy_id,
    )
    try:
        store = LocalProtectedArtifactStore.from_environment(
            authorizer=lambda actor, requested: actor == client.client_id and requested == artifact_id
        )
        content = store.read(artifact, actor_id=client.client_id)
        projections = project_835_bytes(content)
    except ArtifactAuthorizationError as exc:
        raise HTTPException(403, detail={"code": "ARTIFACT_FORBIDDEN", "message": "Artifact access is not authorized."}) from exc
    except X12ParseError as exc:
        raise HTTPException(422, detail={"code": "STRUCTURAL_VALIDATION_FAILED", "message": str(exc)}) from exc
    except X12SemanticMappingError as exc:
        raise HTTPException(422, detail={"code": "PROJECTION_REQUIRES_REVIEW", "mapping_status": "UNVERIFIED_REVIEW_REQUIRED", "message": str(exc)}) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(503, detail={"code": "ARTIFACT_STORAGE_ERROR", "message": "Protected artifact storage is unavailable or failed integrity verification."}) from exc

    # Load reviewed mappings and association decisions if provider org tenant is supplied
    mappings = ()
    decisions = {}
    if provider_organization_id is not None:
        mappings = load_reviewed_organization_identifiers(
            db, tenant_provider_organization_id=provider_organization_id
        )
        decisions = _load_persisted_decisions_map(db, provider_organization_id)

    identity_resolution = []
    party_status_by_role = {}
    for item in projections:
        for party in item.party_candidates:
            if party.role_candidate in {"PAYER", "PAYEE"}:
                if provider_organization_id is not None and mappings:
                    org_type = "PAYER" if party.role_candidate == "PAYER" else "PROVIDER"
                    res = resolve_party_identity(
                        party,
                        mappings,
                        organization_type=org_type,
                        tenant_provider_organization_id=provider_organization_id,
                    )
                    party_status_by_role[(item.transaction_control_number, party.role_candidate)] = res
                    identity_resolution.append({
                        "transaction_control_number": item.transaction_control_number,
                        "role_candidate": party.role_candidate,
                        "status": res.status,
                        "organization_id": str(res.organization_id) if res.organization_id else None,
                        "reason": res.reason,
                        "source_segment_ordinal": party.segment_ordinal,
                        "mapping_ids": list(res.mapping_ids),
                        "mapping_sources": list(res.mapping_sources),
                        "mapping_status": "UNVERIFIED",
                        "canonical_evidence_eligible": False,
                    })
                else:
                    identity_resolution.append({
                        "transaction_control_number": item.transaction_control_number,
                        "role_candidate": party.role_candidate,
                        "status": "REVIEW_REQUIRED",
                        "reason": "NO_REVIEWED_TENANT_SCOPED_IDENTIFIER_REGISTRY_CONFIGURED",
                        "source_segment_ordinal": party.segment_ordinal,
                        "mapping_status": "UNVERIFIED",
                    })

    claim_associations = []
    service_line_associations = []
    for item in projections:
        payer_res = party_status_by_role.get((item.transaction_control_number, "PAYER"))
        provider_res = party_status_by_role.get((item.transaction_control_number, "PAYEE"))
        both_identities_matched = bool(
            payer_res and payer_res.status == "MATCHED" and provider_res and provider_res.status == "MATCHED"
        )

        for claim in item.claims:
            clp_prop_id = str(generate_proposal_id(artifact_id, "CLP", item.transaction_control_number, f"{claim.segment_ordinal}:{claim.occurrence_id}"))
            clp_dec = decisions.get(clp_prop_id)
            if clp_dec is not None:
                if clp_dec["decision"] == "APPROVED":
                    claim_associations.append({
                        "transaction_control_number": item.transaction_control_number,
                        "occurrence_id": claim.occurrence_id,
                        "status": "MATCHED",
                        "target_id": clp_dec.get("target_id"),
                        "target_type": clp_dec.get("target_type"),
                        "reason": "REVIEWER_APPROVED_CLAIM_ASSOCIATION",
                        "reviewer_id": str(clp_dec["reviewer_id"]),
                        "decided_at": clp_dec["decided_at"].isoformat() if hasattr(clp_dec["decided_at"], "isoformat") else str(clp_dec["decided_at"]),
                        "source_segment_ordinal": claim.segment_ordinal,
                        "canonical_evidence_eligible": False,
                    })
                else:
                    claim_associations.append({
                        "transaction_control_number": item.transaction_control_number,
                        "occurrence_id": claim.occurrence_id,
                        "status": "UNMATCHED",
                        "reason": "REVIEWER_REJECTED_CLAIM_ASSOCIATION",
                        "reviewer_id": str(clp_dec["reviewer_id"]),
                        "decided_at": clp_dec["decided_at"].isoformat() if hasattr(clp_dec["decided_at"], "isoformat") else str(clp_dec["decided_at"]),
                        "source_segment_ordinal": claim.segment_ordinal,
                        "canonical_evidence_eligible": False,
                    })
            elif not both_identities_matched:
                claim_associations.append({
                    "transaction_control_number": item.transaction_control_number,
                    "occurrence_id": claim.occurrence_id,
                    "status": "REVIEW_REQUIRED",
                    "reason": "PAYER_AND_PAYEE_IDENTITIES_MUST_BE_RESOLVED_FIRST",
                    "source_segment_ordinal": claim.segment_ordinal,
                })
            else:
                claim_associations.append({
                    "transaction_control_number": item.transaction_control_number,
                    "occurrence_id": claim.occurrence_id,
                    "status": "REVIEW_REQUIRED",
                    "reason": "CLAIM_ASSOCIATION_REQUIRES_REVIEW",
                    "source_segment_ordinal": claim.segment_ordinal,
                })

            for line in claim.service_lines:
                svc_prop_id = str(generate_proposal_id(artifact_id, "SVC", item.transaction_control_number, f"{claim.occurrence_id}:{line.service_ordinal}:{line.segment_ordinal}"))
                svc_dec = decisions.get(svc_prop_id)
                parent_is_matched = bool(clp_dec and clp_dec["decision"] == "APPROVED")
                if svc_dec is not None:
                    if svc_dec["decision"] == "APPROVED":
                        service_line_associations.append({
                            "transaction_control_number": item.transaction_control_number,
                            "claim_occurrence_id": claim.occurrence_id,
                            "service_ordinal": line.service_ordinal,
                            "status": "MATCHED",
                            "target_id": svc_dec.get("target_id"),
                            "reason": "REVIEWER_APPROVED_SERVICE_LINE_ASSOCIATION",
                            "reviewer_id": str(svc_dec["reviewer_id"]),
                            "decided_at": svc_dec["decided_at"].isoformat() if hasattr(svc_dec["decided_at"], "isoformat") else str(svc_dec["decided_at"]),
                            "source_segment_ordinal": line.segment_ordinal,
                            "canonical_evidence_eligible": False,
                        })
                    else:
                        service_line_associations.append({
                            "transaction_control_number": item.transaction_control_number,
                            "claim_occurrence_id": claim.occurrence_id,
                            "service_ordinal": line.service_ordinal,
                            "status": "UNMATCHED",
                            "reason": "REVIEWER_REJECTED_SERVICE_LINE_ASSOCIATION",
                            "reviewer_id": str(svc_dec["reviewer_id"]),
                            "decided_at": svc_dec["decided_at"].isoformat() if hasattr(svc_dec["decided_at"], "isoformat") else str(svc_dec["decided_at"]),
                            "source_segment_ordinal": line.segment_ordinal,
                            "canonical_evidence_eligible": False,
                        })
                elif not parent_is_matched:
                    service_line_associations.append({
                        "transaction_control_number": item.transaction_control_number,
                        "claim_occurrence_id": claim.occurrence_id,
                        "service_ordinal": line.service_ordinal,
                        "status": "REVIEW_REQUIRED",
                        "reason": "PARENT_CLAIM_AND_SOURCE_LINE_IDENTIFIERS_ARE_NOT_RESOLVED",
                        "source_segment_ordinal": line.segment_ordinal,
                    })
                else:
                    service_line_associations.append({
                        "transaction_control_number": item.transaction_control_number,
                        "claim_occurrence_id": claim.occurrence_id,
                        "service_ordinal": line.service_ordinal,
                        "status": "REVIEW_REQUIRED",
                        "reason": "SERVICE_LINE_ASSOCIATION_REQUIRES_REVIEW",
                        "source_segment_ordinal": line.segment_ordinal,
                    })

    return JSONResponse(
        content={
            "artifact_id": str(artifact_id),
            "content_sha256": artifact.content_sha256,
            "structural_status": "VALID",
            "semantic_mapping_status": "UNVERIFIED_PROJECTED",
            "transactions": [projection_payload(item) for item in projections],
            "identity_resolution": identity_resolution,
            "claim_associations": claim_associations,
            "service_line_associations": service_line_associations,
            "authoritative_evidence_created": False,
        },
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/remittance-artifacts/{artifact_id}")
def retrieve_remittance_artifact(
    artifact_id: UUID,
    client: AuthenticatedClient = Depends(require_scope("remittance:review")),
    db: Session = Depends(get_db),
):
    row = db.get(RemittanceArtifactRecord, artifact_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "ARTIFACT_NOT_FOUND", "message": "Protected artifact was not found."})
    artifact = ProtectedArtifactRef(
        artifact_id=row.artifact_id,
        storage_key=row.storage_key,
        content_sha256=row.content_sha256,
        access_policy_id=row.access_policy_id,
        retention_policy_id=row.retention_policy_id,
    )
    try:
        store = LocalProtectedArtifactStore.from_environment(
            authorizer=lambda actor, requested: actor == client.client_id and requested == artifact_id
        )
        content = store.read(artifact, actor_id=client.client_id)
    except ArtifactAuthorizationError as exc:
        raise HTTPException(status_code=403, detail={"code": "ARTIFACT_FORBIDDEN", "message": "Artifact access is not authorized."}) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail={"code": "ARTIFACT_STORAGE_ERROR", "message": "Protected artifact storage is unavailable or failed integrity verification."}) from exc
    return Response(content=content, media_type="application/edi-x12", headers={"Content-Disposition": f'attachment; filename="{artifact_id}.x12"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/remittance-batches", dependencies=[Depends(require_scope("remittance:read"))])
def list_remittance_batches(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    rows = db.scalars(select(RemittanceBatchRecord).order_by(RemittanceBatchRecord.received_at.desc()).offset(offset).limit(limit)).all()
    return {"items": [{"batch_id": str(row.batch_id), "sender_id": row.sender_id, "received_at": row.received_at.isoformat(), "source_file_sha256": row.source_file_sha256, "validation": row.contract_payload["validation"]} for row in rows], "limit": limit, "offset": offset}


@router.get("/remittance-batches/{batch_id}", dependencies=[Depends(require_scope("remittance:read"))])
def get_remittance_batch(batch_id: UUID, db: Session = Depends(get_db)):
    row = db.get(RemittanceBatchRecord, batch_id)
    if row is None:
        raise HTTPException(404, detail={"code": "BATCH_NOT_FOUND", "message": "Remittance batch was not found."})
    payload = row.contract_payload
    provenance = payload["provenance"]
    safe_provenance = {key: provenance[key] for key in ("source_format", "parser_name", "parser_version", "implementation_guide", "ruleset_name", "ruleset_version")}
    lifecycle = _batch_lifecycle_status(db, row)
    return {"batch_id": str(row.batch_id), "sender_id": row.sender_id, "received_at": row.received_at.isoformat(), "source_file_sha256": row.source_file_sha256, "provenance": safe_provenance, "validation": payload["validation"], "transaction_count": len(payload["transactions"]), "adjudication_count": sum(len(tx["claims"]) for tx in payload["transactions"]), "lifecycle": lifecycle}


@router.get("/remittance-transactions/{transaction_id}")
def get_remittance_transaction(
    transaction_id: UUID,
    client: AuthenticatedClient = Depends(require_scope("remittance:read")),
    db: Session = Depends(get_db),
):
    """Retrieve persisted transaction and adjudication evidence without storage metadata."""
    transaction = db.get(RemittanceTransactionRecord, transaction_id)
    if transaction is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "TRANSACTION_NOT_FOUND", "message": "Remittance transaction was not found."},
        )
    adjudications = db.scalars(
        select(RemittanceAdjudicationRecord)
        .where(RemittanceAdjudicationRecord.transaction_id == transaction_id)
        .order_by(RemittanceAdjudicationRecord.adjudication_id)
    ).all()
    return {
        "transaction_id": str(transaction.transaction_id),
        "batch_id": str(transaction.batch_id),
        "transaction_control_number": transaction.transaction_control_number,
        "evidence": transaction.evidence_payload,
        "adjudications": [
            {
                "adjudication_id": row.adjudication_id,
                "evidence": row.evidence_payload,
            }
            for row in adjudications
        ],
    }


@router.get("/remittance-batches/{batch_id}/validation-findings", dependencies=[Depends(require_scope("remittance:read"))])
def validation_findings(batch_id: UUID, db: Session = Depends(get_db)):
    row = _require_batch(db, batch_id)
    return row.contract_payload["validation"]


@router.get("/remittance-batches/{batch_id}/reconciliations", dependencies=[Depends(require_scope("remittance:read"))])
def reconciliation_results(batch_id: UUID, db: Session = Depends(get_db)):
    _require_batch(db, batch_id)
    records = db.scalars(select(RemittanceReconciliationRecord).where(RemittanceReconciliationRecord.batch_id == batch_id).order_by(RemittanceReconciliationRecord.reconciliation_id)).all()
    return {"items": [
        {**record.evidence_payload, "evaluation": "DERIVED" if record.evidence_payload.get("status") in {"BALANCED", "DISCREPANCY"} else "NOT_EVALUABLE"}
        for record in records
    ]}


@router.post("/remittance-transactions/{transaction_id}/reconcile")
def reconcile_persisted_transaction(
    transaction_id: UUID,
    client: AuthenticatedClient = Depends(require_scope("remittance:review")),
    db: Session = Depends(get_db),
):
    """Explicitly recalculate from persisted transaction and correction evidence."""
    try:
        record = persist_transaction_reconciliation(db, transaction_id=transaction_id)
        db.commit()
    except LookupError as exc:
        db.rollback()
        raise HTTPException(
            status_code=404,
            detail={"code": "TRANSACTION_NOT_FOUND", "message": "Remittance transaction was not found."},
        ) from exc
    except InvalidPersistedRemittanceEvidence as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "PERSISTED_EVIDENCE_INVALID", "message": str(exc)},
        ) from exc
    except Exception:
        db.rollback()
        raise
    status_value = record.evidence_payload.get("status")
    return {
        **record.evidence_payload,
        "evaluation": "DERIVED" if status_value in {"BALANCED", "DISCREPANCY"} else "NOT_EVALUABLE",
    }


@router.get("/remittance-batches/{batch_id}/correction-history", dependencies=[Depends(require_scope("remittance:read"))])
def correction_history(batch_id: UUID, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    row = _require_batch(db, batch_id)
    events = []
    for transaction in row.contract_payload["transactions"]:
        for claim in transaction["claims"]:
            events.append({"transaction_control_number": transaction["transaction_control_number"], "adjudication_id": claim["adjudication_id"], "lineage": claim["lineage"]})
    return {"items": events[offset:offset + limit], "limit": limit, "offset": offset}


@router.get("/remittance-adjudications/{adjudication_id}/correction-history", dependencies=[Depends(require_scope("remittance:read"))])
def cross_batch_correction_history(adjudication_id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    rows = _lineage_records(db, adjudication_id)
    events = []
    for record in rows:
        batch = _require_batch(db, record.batch_id)
        transaction = db.get(RemittanceTransactionRecord, record.transaction_id)
        events.append({
            "batch_id": str(record.batch_id),
            "transaction_id": str(record.transaction_id),
            "transaction_control_number": transaction.transaction_control_number if transaction else None,
            "adjudication_id": record.adjudication_id,
            "lineage": record.evidence_payload["lineage"],
        })
    result = resolve_cross_batch_chain(events, adjudication_id)
    result["total"] = len(result["events"])
    result["events"] = result["events"][offset:offset + limit]
    result["limit"] = limit
    result["offset"] = offset
    return result


@router.get("/remittance-batches/{batch_id}/unmatched-claims", dependencies=[Depends(require_scope("remittance:read"))])
def list_unmatched(batch_id: UUID, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    _require_batch(db, batch_id)
    rows = db.scalars(select(RemittanceAdjudicationRecord).where(RemittanceAdjudicationRecord.batch_id == batch_id).order_by(RemittanceAdjudicationRecord.record_id).offset(offset).limit(limit)).all()
    unmatched = []
    for row in rows:
        decision = _latest_decision(db, row.record_id)
        if decision is None or decision.status in {"UNMATCHED", "AMBIGUOUS", "CONFLICT", "DUPLICATE_REVIEW", "NEEDS_REVIEW"}:
            unmatched.append({"adjudication_ref": str(row.record_id), "adjudication_id": row.adjudication_id, "status": decision.status if decision else "UNMATCHED", "evidence": row.evidence_payload})
    return {"items": unmatched, "limit": limit, "offset": offset}


@router.post("/remittance-adjudications/{record_id}/match")
def run_adjudication_match(record_id: UUID, client: AuthenticatedClient = Depends(require_scope("remittance:match")), db: Session = Depends(get_db)):
    record = db.get(RemittanceAdjudicationRecord, record_id)
    if record is None:
        raise HTTPException(404, detail={"code": "ADJUDICATION_NOT_FOUND", "message": "Remittance adjudication was not found."})
    batch_record = _require_batch(db, record.batch_id)
    approval = _latest_batch_review(db, record.batch_id)
    eligible, reason = batch_eligibility(batch_record.contract_payload, approval)
    # Ineligible evidence may be evaluated for diagnostic candidates, but cannot
    # receive an effective MATCHED decision.
    evidence = record.evidence_payload
    # Rebuild the immutable Contract object from its persisted JSON payload.
    claim = _claim_contract_from_record(db, record)
    candidates = _load_candidates(db, record)
    decision = match_adjudication(claim, candidates)
    lineage_chain = _lineage_chain_for_record(db, record)
    lineage_valid = active_lineage_is_valid(lineage_chain, record.adjudication_id, record.evidence_payload.get("lineage", {}))
    final_status = decision.status
    if decision.status == "MATCHED" and (not eligible or not lineage_valid):
        final_status = "NEEDS_REVIEW"
        if not eligible:
            reason = f"{reason}; correction lineage is not currently active" if lineage_valid is False else reason
        else:
            reason = "CORRECTION_LINEAGE_NOT_ACTIVE"
    persisted = append_match_decision(db, adjudication_record_id=record_id, status=final_status, ruleset_version=decision.result.matching_ruleset_version, actor_client_id=client.client_id, payload={"result": decision.result.model_dump(mode="json"), "reason": decision.reason, "eligibility": reason})
    db.commit()
    return {"decision_id": str(persisted.decision_id), "status": final_status, "reason": decision.reason, "eligibility": reason, "result": decision.result.model_dump(mode="json")}


@router.get("/remittance-adjudications/{record_id}/match-candidates", dependencies=[Depends(require_scope("remittance:read"))])
def get_match_candidates(record_id: UUID, db: Session = Depends(get_db)):
    record = db.get(RemittanceAdjudicationRecord, record_id)
    if record is None:
        raise HTTPException(404, detail={"code": "ADJUDICATION_NOT_FOUND", "message": "Remittance adjudication was not found."})
    decision = _latest_decision(db, record_id)
    if decision is None:
        return {"status": "NOT_EVALUATED", "candidates": []}
    return decision.decision_payload


@router.post("/remittance-adjudications/{record_id}/match-resolution")
def resolve_match(record_id: UUID, resolution: ReviewerResolution, client: AuthenticatedClient = Depends(require_scope("remittance:review")), db: Session = Depends(get_db)):
    record = db.get(RemittanceAdjudicationRecord, record_id)
    if record is None:
        raise HTTPException(404, detail={"code": "ADJUDICATION_NOT_FOUND", "message": "Remittance adjudication was not found."})
    latest = _latest_decision(db, record_id)
    if latest is None:
        raise HTTPException(409, detail={"code": "MATCH_REQUIRED", "message": "Evaluate candidates before resolving a match."})
    result = latest.decision_payload.get("result", {})
    if str(resolution.match_id) != str(result.get("match_id")):
        raise HTTPException(409, detail={"code": "MATCH_SNAPSHOT_MISMATCH", "message": "Resolution must reference the current match evaluation."})
    if getattr(latest, "status", None) == "CONFLICT" and resolution.decision in {"ACCEPT", "SELECT_CANDIDATE"}:
        raise HTTPException(409, detail={"code": "MATCH_CONFLICT", "message": "Conflicting candidates cannot be accepted."})
    if resolution.decision in {"ACCEPT", "SELECT_CANDIDATE"}:
        batch_record = _require_batch(db, record.batch_id)
        eligible, eligibility_reason = batch_eligibility(batch_record.contract_payload, _latest_batch_review(db, record.batch_id))
        if not eligible:
            raise HTTPException(409, detail={"code": "EVIDENCE_NOT_ELIGIBLE", "message": eligibility_reason})
    candidate_targets = {
        target_identity(item.get("target"))
        for item in result.get("candidates", [])
        if isinstance(item, dict)
    }
    selected = resolution.selected_target
    selected_identity = target_identity(selected.model_dump(mode="json")) if selected else None
    if resolution.decision in {"ACCEPT", "SELECT_CANDIDATE"} and selected_identity not in candidate_targets:
        raise HTTPException(422, detail={"code": "INVALID_CANDIDATE", "message": "Selected target was not among the recorded candidates."})
    if resolution.decision in {"ACCEPT", "SELECT_CANDIDATE"} and not active_lineage_is_valid(_lineage_chain_for_record(db, record), record.adjudication_id, record.evidence_payload.get("lineage", {})):
        raise HTTPException(409, detail={"code": "LINEAGE_NOT_ACCEPTABLE", "message": "Only an active adjudication with validated correction lineage can be matched."})
    resolution_payload = {**resolution.model_dump(mode="json"), "authenticated_client_id": client.client_id, "asserted_reviewer_id": resolution.reviewer_id, "reviewer_identity_verified": False}
    resolution_row = append_reviewer_resolution(db, adjudication_record_id=record_id, resolution_id=resolution.resolution_id, authenticated_client_id=client.client_id, asserted_reviewer_id=resolution.reviewer_id, payload=resolution_payload)
    new_status = "MATCHED" if resolution.decision in {"ACCEPT", "SELECT_CANDIDATE"} else "UNMATCHED"
    result_payload = dict(latest.decision_payload)
    result_payload["reviewer_resolution"] = resolution_payload
    result_payload["accepted_target"] = selected.model_dump(mode="json") if selected and new_status == "MATCHED" else None
    append_match_decision(db, adjudication_record_id=record_id, status=new_status, ruleset_version=latest.ruleset_version, actor_client_id=client.client_id, payload=result_payload)
    db.commit()
    return {"resolution_id": str(resolution_row.resolution_id), "status": new_status}


@router.post("/remittance-batches/{batch_id}/review", dependencies=[Depends(require_scope("remittance:review"))])
def review_remittance_batch(batch_id: UUID, review: RemittanceBatchReview, client: AuthenticatedClient = Depends(require_scope("remittance:review")), db: Session = Depends(get_db)):
    # Current auth resolves only a shared API client, not a human reviewer.
    # Do not persist that service identity as a reviewer or authorize approval.
    raise HTTPException(status_code=503, detail={"code": "HUMAN_REVIEWER_AUTH_UNAVAILABLE", "message": "Warning review is disabled until a trusted human reviewer principal is configured."})


def _latest_batch_review(db, batch_id):
    row = db.scalar(select(RemittanceBatchReviewRecord).where(RemittanceBatchReviewRecord.batch_id == batch_id).order_by(RemittanceBatchReviewRecord.created_at.desc()).limit(1))
    return {"decision": row.decision, "validation_fingerprint": row.validation_fingerprint, "reason": row.reason, "authenticated_client_id": row.authenticated_client_id} if row else None


@router.get("/claim-intakes/{intake_id}/remittance-evidence", dependencies=[Depends(require_scope("remittance:read"))])
def staged_claim_evidence(intake_id: UUID, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    claim = db.get(ClaimIntake, intake_id)
    if claim is None:
        raise HTTPException(404, detail={"code": "CLAIM_NOT_FOUND", "message": "Staged claim was not found."})
    return _accepted_evidence(db, "STAGED", str(intake_id), limit, offset)


@router.get("/dispute-claims/{claim_id}/remittance-evidence", dependencies=[Depends(require_scope("remittance:read"))])
def canonical_claim_evidence(claim_id: UUID, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    return _accepted_evidence(db, "CANONICAL", str(claim_id), limit, offset)


@router.get("/claim-intakes/{intake_id}/remittance-service-line-evidence", dependencies=[Depends(require_scope("remittance:read"))])
def staged_service_line_evidence(intake_id: UUID, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    if db.get(ClaimIntake, intake_id) is None:
        raise HTTPException(404, detail={"code": "CLAIM_NOT_FOUND", "message": "Staged claim was not found."})
    return _accepted_service_lines(db, "STAGED", str(intake_id), limit, offset)


@router.get("/dispute-claims/{claim_id}/remittance-service-line-evidence", dependencies=[Depends(require_scope("remittance:read"))])
def canonical_service_line_evidence(claim_id: UUID, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    return _accepted_service_lines(db, "CANONICAL", str(claim_id), limit, offset)


@router.get("/remittance-batches/{batch_id}/provider-adjustments", dependencies=[Depends(require_scope("remittance:read"))])
def provider_adjustments(batch_id: UUID, db: Session = Depends(get_db)):
    row = _require_batch(db, batch_id)
    return {"items": [
        {"transaction_control_number": tx["transaction_control_number"], "provider_adjustments": tx["provider_adjustments"]}
        for tx in row.contract_payload["transactions"] if tx.get("provider_adjustments")
    ]}


def _require_batch(db, batch_id):
    row = db.get(RemittanceBatchRecord, batch_id)
    if row is None:
        raise HTTPException(404, detail={"code": "BATCH_NOT_FOUND", "message": "Remittance batch was not found."})
    return row


def _latest_decision(db, record_id):
    return db.scalar(select(RemittanceMatchDecisionRecord).where(RemittanceMatchDecisionRecord.adjudication_record_id == record_id).order_by(RemittanceMatchDecisionRecord.decision_number.desc()).limit(1))


def _claim_contract_from_record(db, record):
    batch = _require_batch(db, record.batch_id)
    for transaction in batch.contract_payload["transactions"]:
        for claim in transaction["claims"]:
            if claim["adjudication_id"] == record.adjudication_id:
                from backend.app.modules.provider_preidr.schemas.remittance import RemittanceClaimAdjudication
                return RemittanceClaimAdjudication.model_validate(claim)
    raise HTTPException(500, detail={"code": "EVIDENCE_CORRUPT", "message": "Stored adjudication was not found in its immutable batch contract."})


def _load_candidates(db, record):
    from sqlalchemy import text
    contract = _claim_contract_from_record(db, record)
    provider_claim = record.provider_claim_identifier
    resolved_payer = contract.payer_identifier.resolved_organization_id if contract.payer_identifier else None
    staged_filter = []
    if provider_claim:
        staged_filter.append(ClaimIntake.source_claim_id == provider_claim)
    if resolved_payer:
        staged_filter.append(ClaimIntake.payer_organization_id == resolved_payer)
    rows = db.scalars(select(ClaimIntake).where(or_(*staged_filter)).limit(500)).all() if staged_filter else []
    candidates = [ClaimCandidate("STAGED", row.intake_id, str(row.payer_organization_id) if row.payer_organization_id else None, None, row.source_claim_id, None, str(row.provider_organization_id) if row.provider_organization_id else None) for row in rows]
    # Canonical identifiers come from existing dispute tables; query read-only.
    clauses = []
    params = {}
    if provider_claim:
        clauses.append("c.claim_number = :provider_claim")
        params["provider_claim"] = provider_claim
    if record.payer_claim_control_number:
        clauses.append("c.payer_claim_identifier = :payer_control")
        params["payer_control"] = record.payer_claim_control_number
    if contract.patient_control_number:
        clauses.append("c.patient_reference = :patient_reference")
        params["patient_reference"] = contract.patient_control_number
    if resolved_payer:
        clauses.append("d.opposing_organization_id = :payer_id")
        params["payer_id"] = resolved_payer
    if not clauses:
        return candidates
    canonical_rows = db.execute(text("""
        SELECT c.dispute_claim_id, c.claim_number, c.payer_claim_identifier,
               c.patient_reference, d.opposing_organization_id, d.organization_id
          FROM public.dispute_claim c
          JOIN public.dispute_case d ON d.dispute_id = c.dispute_id
         WHERE """ + " OR ".join(clauses) + " LIMIT 500"), params).mappings().all()
    candidates.extend(ClaimCandidate("CANONICAL", row["dispute_claim_id"], str(row["opposing_organization_id"]) if row["opposing_organization_id"] else None, row["payer_claim_identifier"], row["claim_number"], row["patient_reference"], str(row["organization_id"]) if row["organization_id"] else None) for row in canonical_rows)
    return candidates


def _accepted_evidence(db, source_type, source_id, limit, offset):
    adjudication = RemittanceAdjudicationRecord
    decisions = RemittanceMatchDecisionRecord
    latest = (
        select(decisions.decision_number)
        .where(decisions.adjudication_record_id == adjudication.record_id)
        .order_by(decisions.decision_number.desc())
        .limit(1)
        .correlate(adjudication)
        .scalar_subquery()
    )
    target = func.coalesce(
        func.nullif(
            func.nullif(decisions.decision_payload["accepted_target"], text("'{}'::jsonb")),
            text("'null'::jsonb"),
        ),
        decisions.decision_payload["result"]["target"],
    )
    target_key = "claim_intake_id" if source_type == "STAGED" else "dispute_claim_id"
    matches = db.execute(
        select(adjudication, decisions)
        .join(decisions, (decisions.adjudication_record_id == adjudication.record_id)
              & (decisions.decision_number == latest))
        .where(decisions.status == "MATCHED",
               target.op("->>")("source_type") == source_type,
               target.op("->>")(target_key) == str(source_id))
        .order_by(adjudication.record_id)
    ).all()
    accepted = []
    excluded = []
    for record, decision in matches:
        target = decision.decision_payload.get("accepted_target") or decision.decision_payload.get("result", {}).get("target")
        if not target:
            continue
        target_id = target.get("claim_intake_id") if source_type == "STAGED" else target.get("dispute_claim_id")
        target_type = target.get("source_type")
        if target_type == source_type and str(target_id) == source_id:
            batch = _require_batch(db, record.batch_id)
            eligible, eligibility_reason = batch_eligibility(batch.contract_payload, _latest_batch_review(db, record.batch_id))
            if not eligible:
                excluded.append({"batch_id": str(record.batch_id), "adjudication_id": record.adjudication_id, "status": "EXCLUDED", "reason": eligibility_reason})
                continue
            chain = _lineage_chain_for_record(db, record)
            if not active_lineage_is_valid(chain, record.adjudication_id, record.evidence_payload.get("lineage", {})):
                excluded.append({"batch_id": str(record.batch_id), "adjudication_id": record.adjudication_id, "status": "EXCLUDED", "reason": "CORRECTION_LINEAGE_NOT_ACTIVE", "lineage": chain})
                continue
            transaction = db.get(RemittanceTransactionRecord, record.transaction_id)
            accepted.append({"status": "ACCEPTED", "batch_id": str(record.batch_id), "batch_sha256": batch.source_file_sha256, "contract_version": batch.contract_payload["contract_version"], "transaction_control_number": transaction.transaction_control_number if transaction else None, "adjudication_id": record.adjudication_id, "evidence": record.evidence_payload, "matching_decision": decision.decision_payload})
    return {"items": accepted[offset:offset + limit], "excluded": excluded, "limit": limit, "offset": offset}


def _lineage_chain_for_record(db, record):
    rows = _lineage_records(db, record.adjudication_id)
    return _lineage_chain_from_rows(rows, record)


def _lineage_records(db, adjudication_id):
    # Traverse both directions and retain missing predecessor IDs so that
    # sibling events sharing an unresolved predecessor are still detected.
    statement = text("""
        WITH RECURSIVE lineage(event_id) AS (
            SELECT CAST(:adjudication_id AS text)
            UNION
            SELECT related.event_id
            FROM lineage current_event
            CROSS JOIN LATERAL (
                SELECT predecessor.event_id
                FROM public.provider_preidr_remittance_adjudication a
                CROSS JOIN LATERAL jsonb_array_elements_text(
                    a.evidence_payload->'lineage'->'predecessor_event_ids'
                ) predecessor(event_id)
                WHERE a.adjudication_id = current_event.event_id
                UNION
                SELECT a.adjudication_id
                FROM public.provider_preidr_remittance_adjudication a
                WHERE a.evidence_payload->'lineage'->'predecessor_event_ids' ? current_event.event_id
            ) related
        )
        SELECT a.*
        FROM public.provider_preidr_remittance_adjudication a
        JOIN lineage ON lineage.event_id = a.adjudication_id
        ORDER BY a.batch_id, a.adjudication_id, a.record_id
    """)
    return db.scalars(
        select(RemittanceAdjudicationRecord).from_statement(statement),
        {"adjudication_id": adjudication_id},
    ).all()


def _lineage_chain_from_rows(rows, record):
    events = [{"batch_id": str(row.batch_id), "adjudication_id": row.adjudication_id,
               "lineage": row.evidence_payload.get("lineage", {})} for row in rows]
    return resolve_cross_batch_chain(events, record.adjudication_id)


def _batch_lifecycle_status(db, batch):
    validation = batch.contract_payload.get("validation", {})
    review = _latest_batch_review(db, batch.batch_id)
    review_status = (
        "NOT_REQUIRED"
        if validation.get("status") == "VALID"
        else "UNAVAILABLE_HUMAN_REVIEW_AUTH"
        if validation.get("status") == "VALID_WITH_WARNINGS"
        else "NOT_APPLICABLE"
    )
    rows = db.scalars(
        select(RemittanceAdjudicationRecord)
        .where(RemittanceAdjudicationRecord.batch_id == batch.batch_id)
        .order_by(RemittanceAdjudicationRecord.adjudication_id)
    ).all()
    all_rows = db.scalars(select(RemittanceAdjudicationRecord)).all()
    items = []
    for record in rows:
        decision = _latest_decision(db, record.record_id)
        match_status = decision.status if decision else None
        decision_payload = decision.decision_payload if decision else {}
        target = decision_payload.get("accepted_target") or decision_payload.get("result", {}).get("target")
        chain = _lineage_chain_from_rows(all_rows, record)
        acceptance, reason = evidence_acceptance_status(
            batch.contract_payload,
            match_status=match_status,
            target=target,
            lineage_chain=chain,
            adjudication_id=record.adjudication_id,
            lineage=record.evidence_payload.get("lineage", {}),
            approval=review,
        )
        items.append({
            "adjudication_id": record.adjudication_id,
            "status": acceptance,
            "match_status": match_status or "NOT_EVALUATED",
            "target": target,
            "review_status": review_status,
            "exclusion_reason": reason,
            "validation_issues": validation.get("issues", []),
        })
    statuses = {item["status"] for item in items}
    if "ACCEPTED" in statuses:
        overall = "ACCEPTED"
    elif "NEEDS_REVIEW" in statuses:
        overall = "NEEDS_REVIEW"
    elif items and statuses == {"EXCLUDED"}:
        overall = "EXCLUDED"
    else:
        overall = "RETAINED"
    return {
        "batch_status": "RETAINED",
        "ingestion_disposition": batch.contract_payload.get("ingestion", {}).get("disposition", "UNKNOWN"),
        "validation_status": validation.get("status", "UNKNOWN"),
        "review_status": review_status,
        "acceptance_status": overall,
        "adjudications": items,
    }


def _accepted_service_lines(db, source_type, source_id, limit, offset):
    parent = _accepted_evidence(db, source_type, source_id, 200, 0)
    lines = []
    for item in parent["items"]:
        claim = item["evidence"]
        for line in claim.get("service_lines", []):
            lines.append({"adjudication_id": item["adjudication_id"], "service_line": line})
    return {"items": lines[offset:offset + limit], "limit": limit, "offset": offset}


def accepted_remittance_snapshot(db, source_type: str, source_id: UUID) -> dict:
    """Return only accepted matched evidence for explicit A02 execution."""
    evidence = _accepted_evidence(db, source_type, str(source_id), 200, 0)["items"]
    return {"remittance_evidence_version": 1, "accepted_remittance_adjudications": evidence}


# ---------------------------------------------------------------------------
# Authorized Reviewer Association Workflow Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/remittance-associations/pending",
    response_model=PendingProposalsListResponse,
)
def get_pending_association_proposals(
    provider_organization_id: UUID = Query(...),
    artifact_id: UUID | None = Query(None),
    association_type: AssociationType | None = Query(None),
    status: str | None = Query("PENDING"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    """Retrieve pending association proposals requiring human reviewer action."""
    return list_association_proposals(
        db,
        principal=principal,
        provider_organization_id=provider_organization_id,
        artifact_id=artifact_id,
        association_type=association_type,
        status_filter=status,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/remittance-associations/{proposal_id}/decision",
    response_model=AssociationDecisionRecordResponse,
)
def submit_association_decision(
    proposal_id: UUID,
    submission: AssociationDecisionSubmission,
    provider_organization_id: UUID = Query(...),
    request: Request = None,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    """Submit an authorized review decision for an association proposal."""
    if submission.proposal_id != proposal_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "PROPOSAL_ID_MISMATCH",
                "message": "Path proposal_id does not match submission body proposal_id.",
            },
        )
    return record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_organization_id,
        submission=submission,
        request=request,
    )


@router.get(
    "/remittance-associations/decisions",
    response_model=DecisionListResponse,
)
def get_reviewer_decisions(
    provider_organization_id: UUID = Query(...),
    proposal_id: UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    """Retrieve persisted reviewer decisions for audit traceability."""
    return list_reviewer_decisions(
        db,
        principal=principal,
        provider_organization_id=provider_organization_id,
        proposal_id=proposal_id,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/remittance-artifacts/{artifact_id}/integrate-canonical",
    response_model=CanonicalRemittanceIntegrationResponse,
    status_code=status.HTTP_200_OK,
)
def integrate_artifact_to_canonical_remittance(
    artifact_id: UUID,
    request_data: CanonicalRemittanceIntegrationRequest,
    provider_organization_id: UUID = Query(...),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    """Integrate reviewed and semantically verified 835 evidence into the canonical remittance pipeline."""
    if principal.organization_id is not None and principal.organization_id != provider_organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "CROSS_TENANT_ACCESS_DENIED",
                "message": "Authenticated user is not authorized for this provider organization.",
            },
        )
    try:
        result = integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=artifact_id,
            provider_organization_id=provider_organization_id,
            authenticated_client_id=str(principal.user_id),
            semantic_specification_version=request_data.specification_version,
            lineage_overrides=request_data.lineage_overrides,
        )
        db.commit()
        return result
    except LookupError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ARTIFACT_NOT_FOUND", "message": str(exc)},
        ) from exc
    except SemanticVerificationGateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "SEMANTIC_VERIFICATION_FAILED", "message": str(exc)},
        ) from exc
    except AssociationRequirementError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "ASSOCIATION_REQUIREMENT_FAILED", "message": str(exc)},
        ) from exc
    except CanonicalTenantBoundaryError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "TENANT_BOUNDARY_VIOLATION", "message": str(exc)},
        ) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "INTEGRATION_ERROR", "message": str(exc)},
        ) from exc


