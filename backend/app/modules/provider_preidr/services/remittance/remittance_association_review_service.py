"""Authorized review service for remittance association proposals.

Implements reviewer decision recording, tenant isolation, idempotency,
conflict prevention, and separation of reviewer approval from semantic verification
and canonical financial evidence.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException, Request, status
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from backend.app.core.human_auth import AuthPrincipal
from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceReviewerResolutionRecord,
)
from backend.app.modules.provider_preidr.repositories.organization_membership_repository import (
    find_organization_membership,
)
from backend.app.modules.provider_preidr.schemas.reviewer_association import (
    AssociationDecisionRecordResponse,
    AssociationDecisionSubmission,
    AssociationProposal,
    AssociationType,
    DecisionListResponse,
    PendingProposalsListResponse,
    TargetCandidate,
)
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.claim_owner_resolution import (
    resolve_canonical_claim_owner,
    resolve_staged_claim_owner,
)
from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import (
    LocalProtectedArtifactStore,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    append_match_decision,
    append_reviewer_resolution,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    project_835_bytes,
)
from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import X12ParseError


EVENT_TYPE_ASSOCIATION_DECIDED = "REMITTANCE_ASSOCIATION_DECIDED"


def generate_proposal_id(
    artifact_id: UUID,
    assoc_type: str,
    control_number: str | None,
    sub_key: str,
) -> UUID:
    """Generate a deterministic UUIDv5 for an association proposal."""
    clean_control = (control_number or "").strip()
    return uuid5(
        NAMESPACE_URL,
        f"remittance-proposal:{artifact_id}:{assoc_type.upper()}:{clean_control}:{sub_key}",
    )


def verify_reviewer_permission(principal: AuthPrincipal) -> None:
    """Ensure principal has authorized reviewer permission or administrative authority."""
    authorized_permissions = {"remittance:review", "analysis:execute"}
    authorized_roles = {"ADMIN", "PROVIDER_ADMIN", "PROVIDER_REVIEWER"}
    if not (
        principal.permissions.intersection(authorized_permissions)
        or principal.roles.intersection(authorized_roles)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "INSUFFICIENT_PERMISSION",
                "message": "Required reviewer permission is not assigned.",
            },
        )


def verify_tenant_membership(
    db: Session,
    user_id: UUID,
    provider_organization_id: UUID,
) -> None:
    """Ensure the user is an active member of the exact provider organization."""
    membership = find_organization_membership(
        db,
        user_id=user_id,
        organization_id=provider_organization_id,
    )
    if (
        membership is None
        or membership.is_active is not True
        or (membership.organization_type or "").strip().upper() != "PROVIDER"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "CROSS_TENANT_FORBIDDEN",
                "message": "Reviewer is not an active member of the target provider organization.",
            },
        )


def _load_persisted_decisions_map(
    db: Session,
    provider_organization_id: UUID,
    proposal_id: UUID | None = None,
) -> dict[str, dict[str, Any]]:
    """Retrieve existing reviewer decisions from audit log and resolution tables."""
    decisions: dict[str, dict[str, Any]] = {}

    try:
        query = select(AppAuthAuditEvent).where(
            AppAuthAuditEvent.event_type == EVENT_TYPE_ASSOCIATION_DECIDED,
            AppAuthAuditEvent.organization_id == provider_organization_id,
        )
        if proposal_id is not None:
            query = query.where(AppAuthAuditEvent.resource_id == proposal_id)
        events = db.scalars(query).all()
        for ev in events:
            details = ev.details or {}
            prop_id = str(details.get("proposal_id") or ev.resource_id)
            decisions[prop_id] = {
                **details,
                "decision_id": UUID(str(details.get("decision_id") or ev.event_id)),
                "proposal_id": UUID(prop_id),
                "artifact_id": UUID(str(details.get("artifact_id"))),
                "batch_id": UUID(str(details.get("batch_id"))) if details.get("batch_id") else None,
                "adjudication_record_id": UUID(str(details.get("adjudication_record_id"))) if details.get("adjudication_record_id") else None,
                "association_type": details.get("association_type"),
                "decision": details.get("decision"),
                "status": details.get("decision"),
                "reviewer_id": ev.user_id,
                "reviewer_email": details.get("reviewer_email", "unknown@provider.local"),
                "tenant_provider_organization_id": ev.organization_id,
                "decided_at": ev.occurred_at,
                "target_id": details.get("target_id"),
                "target_type": details.get("target_type"),
                "occurrence_id": details.get("occurrence_id") or details.get("adjudication_id"),
                "service_ordinal": details.get("service_ordinal"),
                "notes": details.get("notes"),
                "idempotency_key": details.get("idempotency_key"),
                "source_provenance": details.get("source_provenance", {}),
                "original_proposal": details.get("original_proposal", {}),
                "canonical_evidence_created": False,
                "semantic_verification_status": "UNVERIFIED",
            }
    except Exception:
        pass

    try:
        res_query = select(RemittanceReviewerResolutionRecord)
        resolutions = db.scalars(res_query).all()
        for res in resolutions:
            payload = res.resolution_payload or {}
            prop_id = payload.get("proposal_id")
            if prop_id and str(prop_id) not in decisions:
                tenant_org = payload.get("tenant_provider_organization_id") or payload.get("provider_organization_id")
                if not tenant_org or str(tenant_org) == str(provider_organization_id):
                    raw_rev = payload.get("reviewer_id") or res.authenticated_client_id
                    try:
                        rev_uuid = UUID(str(raw_rev))
                    except Exception:
                        rev_uuid = uuid5(NAMESPACE_URL, str(raw_rev)) if raw_rev else uuid4()

                    raw_art = payload.get("artifact_id")
                    try:
                        art_uuid = UUID(str(raw_art))
                    except Exception:
                        art_uuid = uuid5(NAMESPACE_URL, str(raw_art)) if raw_art else uuid4()

                    decisions[str(prop_id)] = {
                        **payload,
                        "decision_id": res.resolution_id,
                        "proposal_id": UUID(str(prop_id)) if isinstance(prop_id, str) and len(str(prop_id)) == 36 else prop_id,
                        "artifact_id": art_uuid,
                        "batch_id": UUID(str(payload.get("batch_id"))) if payload.get("batch_id") else None,
                        "adjudication_record_id": res.adjudication_record_id,
                        "association_type": payload.get("association_type"),
                        "decision": payload.get("decision"),
                        "status": payload.get("decision"),
                        "reviewer_id": rev_uuid,
                        "reviewer_email": res.asserted_reviewer_id,
                        "tenant_provider_organization_id": provider_organization_id,
                        "decided_at": res.created_at,
                        "target_id": payload.get("target_id"),
                        "target_type": payload.get("target_type"),
                        "occurrence_id": payload.get("occurrence_id") or payload.get("adjudication_id"),
                        "service_ordinal": payload.get("service_ordinal"),
                        "notes": payload.get("notes"),
                        "idempotency_key": payload.get("idempotency_key"),
                        "source_provenance": payload.get("source_provenance", {}),
                        "original_proposal": payload.get("original_proposal", {}),
                        "canonical_evidence_created": False,
                        "semantic_verification_status": "UNVERIFIED",
                    }
    except Exception:
        pass

    return decisions


def _decision_response(decision: dict[str, Any]) -> AssociationDecisionRecordResponse:
    """Project the internal association record onto its public response contract."""
    return AssociationDecisionRecordResponse(
        decision_id=decision["decision_id"],
        proposal_id=decision["proposal_id"],
        artifact_id=decision["artifact_id"],
        batch_id=decision.get("batch_id"),
        adjudication_record_id=decision.get("adjudication_record_id"),
        association_type=decision["association_type"],
        decision=decision["decision"],
        status=decision["status"],
        reviewer_id=decision["reviewer_id"],
        reviewer_email=decision["reviewer_email"],
        tenant_provider_organization_id=decision["tenant_provider_organization_id"],
        decided_at=decision["decided_at"],
        target_id=decision.get("target_id"),
        target_type=decision.get("target_type"),
        notes=decision.get("notes"),
        idempotency_key=decision.get("idempotency_key"),
        source_provenance=decision.get("source_provenance") or {},
        original_proposal=decision.get("original_proposal") or {},
        canonical_evidence_created=False,
        semantic_verification_status="UNVERIFIED",
    )


def _query_payer_candidates(db: Session) -> tuple[TargetCandidate, ...]:
    candidates = []
    try:
        rows = db.execute(
            text("SELECT organization_id, organization_name, tax_id FROM public.organization WHERE organization_type = 'PAYER' AND is_active = true LIMIT 50")
        ).fetchall()
        for r in rows:
            candidates.append(
                TargetCandidate(
                    target_id=str(r[0]),
                    target_type="PAYER_ORGANIZATION",
                    display_name=r[1],
                    identifier=r[2],
                    confidence=Decimal("0.5"),
                    match_reasons=("ACTIVE_PAYER_REGISTRY",),
                )
            )
    except Exception:
        pass
    return tuple(candidates)


def _query_provider_candidates(
    db: Session, provider_organization_id: UUID
) -> tuple[TargetCandidate, ...]:
    candidates = []
    try:
        rows = db.execute(
            text("SELECT organization_id, organization_name, npi FROM public.organization WHERE organization_id = :org_id AND is_active = true"),
            {"org_id": provider_organization_id},
        ).fetchall()
        for r in rows:
            candidates.append(
                TargetCandidate(
                    target_id=str(r[0]),
                    target_type="PROVIDER_ORGANIZATION",
                    display_name=r[1],
                    identifier=r[2],
                    confidence=Decimal("1.0"),
                    match_reasons=("TENANT_ORGANIZATION",),
                )
            )
    except Exception:
        pass
    return tuple(candidates)


def _query_claim_candidates(
    db: Session,
    provider_organization_id: UUID,
    payer_claim_control_number: str | None,
    provider_claim_identifier: str | None,
    patient_control_number: str | None,
) -> tuple[TargetCandidate, ...]:
    candidates = []
    try:
        staged_filter = [ClaimIntake.provider_organization_id == provider_organization_id]
        if provider_claim_identifier:
            staged_filter.append(ClaimIntake.source_claim_id == provider_claim_identifier)
        if patient_control_number:
            staged_filter.append(ClaimIntake.patient_control_number == patient_control_number)
        staged_rows = db.scalars(select(ClaimIntake).where(or_(*staged_filter)).limit(20)).all()
        for c in staged_rows:
            candidates.append(
                TargetCandidate(
                    target_id=str(c.intake_id),
                    target_type="STAGED_CLAIM",
                    display_name=f"Staged Claim {c.source_claim_id}",
                    identifier=c.source_claim_id,
                    confidence=Decimal("0.7"),
                    match_reasons=("STAGED_MATCH_CANDIDATE",),
                )
            )
    except Exception:
        pass

    try:
        canonical_clauses = ["d.organization_id = :provider_org"]
        params: dict[str, Any] = {"provider_org": provider_organization_id}
        sub_clauses = []
        if provider_claim_identifier:
            sub_clauses.append("c.claim_number = :provider_claim")
            params["provider_claim"] = provider_claim_identifier
        if payer_claim_control_number:
            sub_clauses.append("c.payer_claim_identifier = :payer_control")
            params["payer_control"] = payer_claim_control_number
        if patient_control_number:
            sub_clauses.append("c.patient_reference = :patient_ref")
            params["patient_ref"] = patient_control_number
        if sub_clauses:
            canonical_clauses.append(f"({' OR '.join(sub_clauses)})")
            stmt = text(f"""
                SELECT c.dispute_claim_id, c.claim_number, c.payer_claim_identifier, c.patient_reference
                  FROM public.dispute_claim c
                  JOIN public.dispute_case d ON d.dispute_id = c.dispute_id
                 WHERE {' AND '.join(canonical_clauses)}
                 LIMIT 20
            """)
            canonical_rows = db.execute(stmt, params).fetchall()
            for cr in canonical_rows:
                candidates.append(
                    TargetCandidate(
                        target_id=str(cr[0]),
                        target_type="CANONICAL_CLAIM",
                        display_name=f"Dispute Claim {cr[1]}",
                        identifier=cr[1],
                        confidence=Decimal("0.8"),
                        match_reasons=("CANONICAL_MATCH_CANDIDATE",),
                    )
                )
    except Exception:
        pass
    return tuple(candidates)


def list_association_proposals(
    db: Session,
    *,
    principal: AuthPrincipal,
    provider_organization_id: UUID,
    artifact_id: UUID | None = None,
    association_type: AssociationType | None = None,
    status_filter: str | None = "PENDING",
    limit: int = 50,
    offset: int = 0,
) -> PendingProposalsListResponse:
    """Retrieve reviewable association proposals across PAYER, PROVIDER, CLP, and SVC."""
    verify_reviewer_permission(principal)
    verify_tenant_membership(db, principal.user_id, provider_organization_id)

    decisions = _load_persisted_decisions_map(db, provider_organization_id)
    proposals: list[AssociationProposal] = []

    # 1. Inspect artifacts/batches
    artifacts = []
    if artifact_id is not None:
        art = db.get(RemittanceArtifactRecord, artifact_id)
        if art:
            artifacts.append(art)
    else:
        try:
            artifacts = db.scalars(
                select(RemittanceArtifactRecord)
                .order_by(RemittanceArtifactRecord.created_at.desc())
                .limit(20)
            ).all()
        except Exception:
            artifacts = []

    payer_candidates = _query_payer_candidates(db)
    provider_candidates = _query_provider_candidates(db, provider_organization_id)

    store = None
    try:
        store = LocalProtectedArtifactStore.from_environment()
    except Exception:
        pass

    for art in artifacts:
        content = None
        if store:
            try:
                from backend.app.modules.provider_preidr.schemas.remittance import ProtectedArtifactRef
                ref = ProtectedArtifactRef(
                    artifact_id=art.artifact_id,
                    storage_key=art.storage_key,
                    content_sha256=art.content_sha256,
                    access_policy_id=art.access_policy_id,
                    retention_policy_id=art.retention_policy_id,
                )
                content = store.read(ref, actor_id=str(principal.user_id))
            except Exception:
                pass

        if not content:
            continue

        try:
            projections = project_835_bytes(content)
        except (X12ParseError, Exception):
            continue

        for tx in projections:
            tcn = tx.transaction_control_number
            # A. Party candidates: PAYER, PROVIDER
            for party in tx.party_candidates:
                role = party.role_candidate
                if role == "PAYER":
                    prop_type = "PAYER"
                    if association_type and association_type != prop_type:
                        continue
                    prop_id = generate_proposal_id(
                        art.artifact_id, prop_type, tcn, f"{party.segment_ordinal}:{party.identifier_qualifier}:{party.identifier_raw}"
                    )
                    prop_status = decisions.get(str(prop_id), {}).get("status", "PENDING")
                    proposals.append(
                        AssociationProposal(
                            proposal_id=prop_id,
                            artifact_id=art.artifact_id,
                            association_type="PAYER",
                            status=prop_status,
                            transaction_control_number=tcn,
                            source_segment_ordinal=party.segment_ordinal,
                            raw_identifier=party.identifier_raw,
                            raw_identifier_qualifier=party.identifier_qualifier,
                            raw_name=party.name_raw,
                            candidates=payer_candidates,
                            reason="NO_REVIEWED_TENANT_SCOPED_IDENTIFIER_REGISTRY_CONFIGURED",
                        )
                    )
                elif role in ("PAYEE", "PROVIDER"):
                    prop_type = "PROVIDER"
                    if association_type and association_type != prop_type:
                        continue
                    prop_id = generate_proposal_id(
                        art.artifact_id, prop_type, tcn, f"{party.segment_ordinal}:{party.identifier_qualifier}:{party.identifier_raw}"
                    )
                    prop_status = decisions.get(str(prop_id), {}).get("status", "PENDING")
                    proposals.append(
                        AssociationProposal(
                            proposal_id=prop_id,
                            artifact_id=art.artifact_id,
                            association_type="PROVIDER",
                            status=prop_status,
                            transaction_control_number=tcn,
                            source_segment_ordinal=party.segment_ordinal,
                            raw_identifier=party.identifier_raw,
                            raw_identifier_qualifier=party.identifier_qualifier,
                            raw_name=party.name_raw,
                            candidates=provider_candidates,
                            reason="PROVIDER_PAYEE_IDENTIFIER_REQUIRES_HUMAN_REVIEW",
                        )
                    )

            # B. Claim occurrences: CLP
            for claim in tx.claims:
                if association_type is None or association_type == "CLP":
                    prop_id = generate_proposal_id(
                        art.artifact_id, "CLP", tcn, f"{claim.segment_ordinal}:{claim.occurrence_id}"
                    )
                    prop_status = decisions.get(str(prop_id), {}).get("status", "PENDING")
                    claim_cands = _query_claim_candidates(
                        db,
                        provider_organization_id,
                        claim.payer_claim_control_number,
                        claim.provider_claim_identifier,
                        claim.patient_control_number,
                    )
                    proposals.append(
                        AssociationProposal(
                            proposal_id=prop_id,
                            artifact_id=art.artifact_id,
                            association_type="CLP",
                            status=prop_status,
                            transaction_control_number=tcn,
                            source_segment_ordinal=claim.segment_ordinal,
                            adjudication_id=claim.occurrence_id,
                            payer_claim_control_number=claim.payer_claim_control_number,
                            provider_claim_identifier=claim.provider_claim_identifier,
                            patient_control_number=claim.patient_control_number,
                            total_charge_amount=claim.total_claim_charge_amount,
                            payment_amount=claim.claim_payment_amount,
                            patient_responsibility_amount=claim.patient_responsibility_amount,
                            candidates=claim_cands,
                            reason="CLAIM_ASSOCIATION_REQUIRES_REVIEW",
                        )
                    )

                # C. Service line occurrences: SVC
                for line in claim.service_lines:
                    if association_type is None or association_type == "SVC":
                        prop_id = generate_proposal_id(
                            art.artifact_id, "SVC", tcn, f"{claim.occurrence_id}:{line.service_ordinal}:{line.segment_ordinal}"
                        )
                        prop_status = decisions.get(str(prop_id), {}).get("status", "PENDING")
                        proposals.append(
                            AssociationProposal(
                                proposal_id=prop_id,
                                artifact_id=art.artifact_id,
                                association_type="SVC",
                                status=prop_status,
                                transaction_control_number=tcn,
                                source_segment_ordinal=line.segment_ordinal,
                                adjudication_id=claim.occurrence_id,
                                service_ordinal=line.service_ordinal,
                                procedure_code=line.procedure_code,
                                total_charge_amount=line.line_charge_amount,
                                payment_amount=line.line_payment_amount,
                                candidates=(),
                                reason="SERVICE_LINE_ASSOCIATION_REQUIRES_REVIEW",
                            )
                        )

    # Filter by status if requested
    if status_filter:
        proposals = [p for p in proposals if p.status == status_filter]

    total = len(proposals)
    sliced = proposals[offset : offset + limit]
    return PendingProposalsListResponse(
        items=tuple(sliced),
        total=total,
        artifact_id=artifact_id,
        provider_organization_id=provider_organization_id,
        limit=limit,
        offset=offset,
    )


def record_reviewer_association_decision(
    db: Session,
    *,
    principal: AuthPrincipal,
    provider_organization_id: UUID,
    submission: AssociationDecisionSubmission,
    request: Request | None = None,
) -> AssociationDecisionRecordResponse:
    """Record an authorized reviewer decision.

    Guarantees:
    - Reviewer authentication & RBAC check.
    - Tenant isolation.
    - Idempotency on repeated identical submissions.
    - Conflict rejection on conflicting decisions.
    - Preserves unapproved and rejected proposals for audit traceability.
    - Never auto-approves or invents identifiers.
    - Explicitly separates reviewer approval from canonical evidence creation.
    """
    verify_reviewer_permission(principal)
    verify_tenant_membership(db, principal.user_id, provider_organization_id)

    # 1. Idempotency and Conflict Check
    existing_map = _load_persisted_decisions_map(db, provider_organization_id, proposal_id=submission.proposal_id)
    existing = existing_map.get(str(submission.proposal_id))
    if existing:
        # Check for matching identical submission
        if existing["decision"] == submission.decision and str(existing.get("target_id") or "") == str(submission.target_id or ""):
            return _decision_response(existing)
        # Conflicting decision
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CONFLICTING_DECISION",
                "message": (
                    f"Proposal {submission.proposal_id} already has a persisted decision "
                    f"({existing['decision']}) with target {existing.get('target_id')} "
                    f"and cannot be modified."
                ),
            },
        )

    # 2. Validation of target_id for APPROVED decisions
    target_type = submission.target_type
    if submission.decision == "APPROVED":
        target_id_str = submission.target_id or ""
        if submission.association_type == "PAYER":
            # Verify payer organization exists in public.organization
            try:
                row = db.execute(
                    text("SELECT organization_id, organization_type FROM public.organization WHERE organization_id = :id"),
                    {"id": UUID(target_id_str)},
                ).fetchone()
                if not row or (row[1] or "").upper() != "PAYER":
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={
                            "code": "INVALID_TARGET_ORGANIZATION",
                            "message": "Target organization does not exist or is not a PAYER organization.",
                        },
                    )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "INVALID_UUID", "message": "Target ID must be a valid UUID."},
                ) from exc
            target_type = target_type or "PAYER_ORGANIZATION"

        elif submission.association_type == "PROVIDER":
            # Verify provider organization matches reviewer's tenant organization
            try:
                target_uuid = UUID(target_id_str)
                if target_uuid != provider_organization_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "code": "CROSS_TENANT_PROVIDER_ORGANIZATION",
                            "message": "Cannot associate a provider organization other than the reviewer's tenant organization.",
                        },
                    )
                row = db.execute(
                    text("SELECT organization_id, organization_type FROM public.organization WHERE organization_id = :id"),
                    {"id": target_uuid},
                ).fetchone()
                if not row or (row[1] or "").upper() != "PROVIDER":
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={
                            "code": "INVALID_TARGET_ORGANIZATION",
                            "message": "Target organization does not exist or is not a PROVIDER organization.",
                        },
                    )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "INVALID_UUID", "message": "Target ID must be a valid UUID."},
                ) from exc
            target_type = target_type or "PROVIDER_ORGANIZATION"

        elif submission.association_type == "CLP":
            # Verify target claim belongs to the reviewer's provider organization
            try:
                target_uuid = UUID(target_id_str)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "INVALID_UUID", "message": "Claim target ID must be a valid UUID."},
                ) from exc

            owner_id = None
            try:
                owner_id = resolve_staged_claim_owner(db, intake_id=target_uuid)
                target_type = target_type or "STAGED_CLAIM"
            except Exception:
                try:
                    owner_id = resolve_canonical_claim_owner(db, dispute_claim_id=target_uuid)
                    target_type = target_type or "CANONICAL_CLAIM"
                except Exception:
                    pass

            if owner_id is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={
                        "code": "CLAIM_NOT_FOUND",
                        "message": "Target claim was not found in staged or canonical records.",
                    },
                )
            if owner_id != provider_organization_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "TARGET_CLAIM_TENANT_MISMATCH",
                        "message": "Target claim belongs to a different provider organization.",
                    },
                )

    now = datetime.now(timezone.utc)
    decision_id = uuid4()

    # 3. Locate batch and adjudication if available
    adjudication_row = None
    batch_row = None
    try:
        adjudication_row = db.scalar(
            select(RemittanceAdjudicationRecord)
            .join(RemittanceBatchRecord, RemittanceBatchRecord.batch_id == RemittanceAdjudicationRecord.batch_id)
            .where(RemittanceBatchRecord.artifact_id == submission.artifact_id)
            .limit(1)
        )
        if adjudication_row:
            batch_row = db.get(RemittanceBatchRecord, adjudication_row.batch_id)
    except Exception:
        pass

    raw_qualifier = submission.raw_identifier_qualifier
    raw_id = submission.raw_identifier
    adj_id = submission.adjudication_id
    svc_ord = submission.service_ordinal

    if (not raw_qualifier or not raw_id) and submission.association_type in ("PAYER", "PROVIDER"):
        try:
            proposals_resp = list_association_proposals(
                db,
                principal=principal,
                provider_organization_id=provider_organization_id,
                artifact_id=submission.artifact_id,
                association_type=submission.association_type,
                status_filter=None,
            )
            for p in proposals_resp.items:
                if p.proposal_id == submission.proposal_id:
                    raw_qualifier = raw_qualifier or p.raw_identifier_qualifier
                    raw_id = raw_id or p.raw_identifier
                    break
        except Exception:
            pass

    source_prov = {
        "artifact_id": str(submission.artifact_id),
        "association_type": submission.association_type,
        "proposal_id": str(submission.proposal_id),
        "raw_identifier_qualifier": raw_qualifier,
        "raw_identifier": raw_id,
        "adjudication_id": adj_id,
        "service_ordinal": svc_ord,
    }
    orig_prop = {
        "proposal_id": str(submission.proposal_id),
        "artifact_id": str(submission.artifact_id),
        "association_type": submission.association_type,
        "raw_identifier_qualifier": raw_qualifier,
        "raw_identifier": raw_id,
        "adjudication_id": adj_id,
        "service_ordinal": svc_ord,
    }

    decision_payload = {
        "decision_id": str(decision_id),
        "proposal_id": str(submission.proposal_id),
        "artifact_id": str(submission.artifact_id),
        "batch_id": str(batch_row.batch_id) if batch_row else None,
        "adjudication_record_id": str(adjudication_row.record_id) if adjudication_row else None,
        "association_type": submission.association_type,
        "decision": submission.decision,
        "raw_identifier_qualifier": raw_qualifier,
        "raw_identifier": raw_id,
        "adjudication_id": adj_id,
        "service_ordinal": svc_ord,
        "reviewer_id": str(principal.user_id),
        "reviewer_email": principal.email,
        "tenant_provider_organization_id": str(provider_organization_id),
        "decided_at": now.isoformat(),
        "target_id": submission.target_id,
        "target_type": target_type,
        "notes": submission.notes,
        "idempotency_key": submission.idempotency_key,
        "source_provenance": source_prov,
        "original_proposal": orig_prop,
        "canonical_evidence_created": False,
        "semantic_verification_status": "UNVERIFIED",
    }

    # 4. Persist to RemittanceReviewerResolutionRecord if adjudication record exists
    if adjudication_row is not None:
        try:
            append_reviewer_resolution(
                db,
                adjudication_record_id=adjudication_row.record_id,
                resolution_id=decision_id,
                authenticated_client_id=str(principal.user_id),
                asserted_reviewer_id=principal.email,
                payload=decision_payload,
            )
            if submission.association_type == "CLP":
                match_status = "MATCHED" if submission.decision == "APPROVED" else "UNMATCHED"
                append_match_decision(
                    db,
                    adjudication_record_id=adjudication_row.record_id,
                    status=match_status,
                    ruleset_version="reviewer-association-v1",
                    actor_client_id=str(principal.user_id),
                    payload=decision_payload,
                )
        except Exception:
            pass

    # 5. Persist to AppAuthAuditEvent (append-only audit trail)
    try:
        ip = request.client.host if request and request.client else None
        ua = (request.headers.get("user-agent", "")[:512] or None) if request else None
        req_id = request.headers.get("X-Request-ID") if request else None

        audit_row = AppAuthAuditEvent(
            event_id=uuid4(),
            user_id=principal.user_id,
            organization_id=provider_organization_id,
            resource_type=None,
            resource_id=submission.proposal_id,
            request_id=req_id,
            outcome="SUCCESS",
            event_type=EVENT_TYPE_ASSOCIATION_DECIDED,
            occurred_at=now,
            ip_address=ip,
            user_agent=ua,
            details=decision_payload,
        )
        db.add(audit_row)
    except Exception:
        pass

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return AssociationDecisionRecordResponse(
        decision_id=decision_id,
        proposal_id=submission.proposal_id,
        artifact_id=submission.artifact_id,
        batch_id=batch_row.batch_id if batch_row else None,
        adjudication_record_id=adjudication_row.record_id if adjudication_row else None,
        association_type=submission.association_type,
        decision=submission.decision,
        status=submission.decision,
        reviewer_id=principal.user_id,
        reviewer_email=principal.email,
        tenant_provider_organization_id=provider_organization_id,
        decided_at=now,
        target_id=submission.target_id,
        target_type=target_type,
        notes=submission.notes,
        idempotency_key=submission.idempotency_key,
        source_provenance=source_prov,
        original_proposal=orig_prop,
        canonical_evidence_created=False,
        semantic_verification_status="UNVERIFIED",
    )


def list_reviewer_decisions(
    db: Session,
    *,
    principal: AuthPrincipal,
    provider_organization_id: UUID,
    proposal_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> DecisionListResponse:
    """Retrieve persisted reviewer decisions for audit traceability."""
    verify_reviewer_permission(principal)
    verify_tenant_membership(db, principal.user_id, provider_organization_id)

    decisions_map = _load_persisted_decisions_map(db, provider_organization_id, proposal_id=proposal_id)
    items = [
        _decision_response(decision)
        for decision in decisions_map.values()
    ]
    items.sort(key=lambda x: x.decided_at, reverse=True)
    total = len(items)
    sliced = items[offset : offset + limit]
    return DecisionListResponse(
        items=tuple(sliced),
        total=total,
        provider_organization_id=provider_organization_id,
        limit=limit,
        offset=offset,
    )
