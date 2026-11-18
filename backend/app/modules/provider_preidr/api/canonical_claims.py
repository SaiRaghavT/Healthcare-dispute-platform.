"""Authenticated integration and dispute-independent A01 → canonical DB → A02."""
from datetime import date
from typing import Literal
from uuid import UUID
from subprocess import SubprocessError
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, false, func, select, text, true
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.models import AppAuthAuditEvent, CanonicalClaim, CanonicalClaimAnalysis, ClaimIntake
from backend.app.modules.provider_preidr.schemas.api import (
    ClaimIntakeRequest, ClaimIntakeDetailResponse, ClaimIntakeSummaryResponse,
)
from backend.app.modules.provider_preidr.models.organization_membership import organization_role, user_organization
from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_deployment import configured_sources
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_canonical_remittance_claim_ids, accepted_remittance_snapshot,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import parse_original_request, source_is_authorized
from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service as service
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    organization_membership_allows_claim_approval, organization_membership_allows_a02,
)

router = APIRouter(prefix="/api/v1/provider-preidr", tags=["Canonical claims"])


def _intake_provider_ids(principal):
    return select(user_organization.c.organization_id).select_from(
        user_organization.join(organization_role,
            (user_organization.c.role_id == organization_role.c.role_id)
            & (user_organization.c.organization_type == organization_role.c.organization_type))
    ).where(
        user_organization.c.user_id == principal.user_id,
        user_organization.c.is_active.is_(True),
        user_organization.c.organization_type == "PROVIDER",
    )


@router.get("/registered-claims")
def registered_claims(
    search: str = Query("", max_length=255),
    date_from: date | None = None,
    date_to: date | None = None,
    analysis_status: Literal["COMPLETED", "FAILED", "NOT_ANALYZED"] | None = None,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
    db: Session = Depends(get_db),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "Service date From must be on or before To.")
    can_view_analysis = "analysis:view" in principal.permissions
    if analysis_status and not can_view_analysis:
        raise HTTPException(403, "Analysis viewing permission is required.")
    require_storage(db)
    claim = CanonicalClaim
    latest = select(
        claim.canonical_claim_id, claim.intake_id, claim.provider_organization_id,
        claim.source_system, claim.source_claim_id, claim.normalized_claim,
        claim.registration_version, claim.registered_at,
        func.row_number().over(
            partition_by=(claim.provider_organization_id, claim.source_system, claim.source_claim_id),
            order_by=(claim.registration_version.desc(), claim.canonical_claim_id),
        ).label("revision_rank"),
    ).where(claim.provider_organization_id.in_(_intake_provider_ids(principal))).subquery()
    analysis = CanonicalClaimAnalysis
    latest_analysis = select(
        analysis.analysis_id, analysis.analysis_version,
        analysis.result["analysis_status"].astext.label("analysis_status"),
    ).where(analysis.canonical_claim_id == latest.c.canonical_claim_id).order_by(
        analysis.analysis_version.desc(),
    ).limit(1).lateral()
    service_date = latest.c.normalized_claim["date_of_service"].astext
    external_id = func.coalesce(
        latest.c.normalized_claim["selected_business_identifier"]["value"].astext,
        latest.c.source_claim_id,
    )
    filters = [latest.c.revision_rank == 1]
    if search.strip():
        filters.append(external_id.icontains(search.strip(), autoescape=True)
                       | latest.c.source_claim_id.icontains(search.strip(), autoescape=True))
    if date_from:
        filters.append(service_date >= date_from.isoformat())
    if date_to:
        filters.append(service_date <= date_to.isoformat())
    if analysis_status == "NOT_ANALYZED":
        filters.append(latest_analysis.c.analysis_id.is_(None))
    elif analysis_status:
        filters.append(latest_analysis.c.analysis_status == analysis_status)

    query = select(
        latest.c.canonical_claim_id, latest.c.intake_id, latest.c.provider_organization_id,
        latest.c.source_system, latest.c.source_claim_id, latest.c.registration_version,
        latest.c.registered_at, external_id.label("external_claim_id"), service_date.label("date_of_service"),
        latest.c.normalized_claim["payer_organization_id"].astext.label("payer_organization_id"),
        latest.c.normalized_claim["billed_amount"].astext.label("billed_amount"),
        latest.c.normalized_claim["currency"].astext.label("currency"),
        ClaimIntake.linked_dispute_id, ClaimIntake.linked_dispute_claim_id,
        latest_analysis.c.analysis_id, latest_analysis.c.analysis_version, latest_analysis.c.analysis_status,
    ).select_from(latest).outerjoin(latest_analysis, true() if can_view_analysis else false()).outerjoin(
        ClaimIntake, (ClaimIntake.intake_id == latest.c.intake_id)
        & (ClaimIntake.provider_organization_id == latest.c.provider_organization_id),
    ).where(*filters)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(
        latest.c.registered_at.desc(), latest.c.canonical_claim_id,
    ).limit(limit).offset(offset)).mappings().all()
    ready = accepted_canonical_remittance_claim_ids(
        db, [row["canonical_claim_id"] for row in rows], source_type="CANONICAL_CLAIM",
    )
    return {"total": total, "items": [
        {**row, "a02_ready": row["canonical_claim_id"] in ready} for row in rows
    ]}


@router.get("/claim-intake-monitor")
def intake_monitor(limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
                   explorer: bool = Query(False, description="Return one eligible receipt per provider source claim."),
                   principal: AuthPrincipal = Depends(require_permission("claim:view")),
                   db: Session = Depends(get_db)):
    provider_ids = set(db.scalars(_intake_provider_ids(principal)))
    owned = ClaimIntake.provider_organization_id.in_(provider_ids)
    if explorer:
        registered = ClaimIntake.intake_status == "APPROVED"
        usable = ClaimIntake.intake_status.in_(("PENDING_REVIEW", "READY_FOR_REVIEW", "READY_TO_LINK", "LINKED", "VALIDATED"))
        flagged = ClaimIntake.duplicate_result["is_duplicate"].astext == "true"
        rank = func.row_number().over(
            partition_by=(ClaimIntake.provider_organization_id, ClaimIntake.source_system, ClaimIntake.source_claim_id),
            order_by=(
                case((registered, 0), (usable, 1), else_=2),
                case((registered, ClaimIntake.claim_received_date)).desc().nulls_last(),
                ClaimIntake.claim_received_date.asc(), ClaimIntake.intake_id.asc(),
            ),
        )
        candidates = select(ClaimIntake.intake_id, rank.label("receipt_rank")).where(
            owned, ClaimIntake.intake_status != "DUPLICATE_REVIEW",
            registered | ~func.coalesce(flagged, false()),
        ).subquery()
        selected_ids = select(candidates.c.intake_id).where(candidates.c.receipt_rank == 1)
        total = db.scalar(select(func.count()).select_from(selected_ids.subquery()))
        rows = db.scalars(select(ClaimIntake).where(ClaimIntake.intake_id.in_(selected_ids)).order_by(
            ClaimIntake.claim_received_date.desc(), ClaimIntake.intake_id.desc(),
        ).offset(offset).limit(limit)).all()
        return {"items": [ClaimIntakeSummaryResponse.model_validate(row) for row in rows], "total": total}

    counts = dict(db.execute(select(ClaimIntake.intake_status, func.count())
                             .where(owned).group_by(ClaimIntake.intake_status)).all())
    latest = func.max(AppAuthAuditEvent.occurred_at)
    receipts = dict(((provider, source), received) for provider, source, received in db.execute(
        select(ClaimIntake.provider_organization_id, ClaimIntake.source_system, latest)
        .join(AppAuthAuditEvent, (AppAuthAuditEvent.resource_id == ClaimIntake.intake_id)
              & (AppAuthAuditEvent.organization_id == ClaimIntake.provider_organization_id))
        .where(owned, AppAuthAuditEvent.event_type == "A01_CLAIM_IMPORTED",
               AppAuthAuditEvent.outcome == "SUCCESS")
        .group_by(ClaimIntake.provider_organization_id, ClaimIntake.source_system)
    ))
    observed = set(db.execute(select(ClaimIntake.provider_organization_id, ClaimIntake.source_system)
                              .where(owned).distinct()).tuples())
    configuration_available = True
    try:
        configured = {(provider, source) for source, provider in configured_sources().items()
                      if provider in provider_ids}
    except (OSError, ValueError):
        configuration_available = False
        configured = set()
    sources = [
        {"provider_organization_id": provider, "source_system": source,
         "configured": (provider, source) in configured if configuration_available else None,
         "last_successful_receipt": receipts.get((provider, source))}
        for provider, source in sorted(configured | observed)
    ]
    rows = db.scalars(select(ClaimIntake).where(owned).order_by(
        ClaimIntake.claim_received_date.desc(), ClaimIntake.intake_id.desc()
    ).offset(offset).limit(limit)).all()
    return {"items": [ClaimIntakeSummaryResponse.model_validate(row) for row in rows],
            "counts": counts, "total": sum(counts.values()), "sources": sources,
            "configuration_available": configuration_available}


@router.get("/claim-intake-monitor/{intake_id}")
def intake_monitor_detail(intake_id: UUID,
                          principal: AuthPrincipal = Depends(require_permission("claim:view")),
                          db: Session = Depends(get_db)):
    intake = db.scalar(select(ClaimIntake).options(selectinload(ClaimIntake.lines)).where(
        ClaimIntake.intake_id == intake_id,
        ClaimIntake.provider_organization_id.in_(_intake_provider_ids(principal))))
    if intake is None:
        raise HTTPException(404, "Claim intake not found.")
    proof = (intake.validation_result or {}).get("_a01_source", {})
    normalized = proof.get("normalized_claim") or {}
    source_claim = {key: normalized[key] for key in (
        "provenance", "source_references", "patient_reference", "provider_reference",
        "payer_reference", "diagnoses", "lines", "selected_business_identifier",
        "date_of_service", "billed_amount", "currency",
    ) if key in normalized}
    registrations = []
    if db.scalar(text("SELECT to_regclass('public.canonical_claim')")) is not None:
        require_storage(db)
        registrations = db.scalars(select(CanonicalClaim).where(
            CanonicalClaim.provider_organization_id == intake.provider_organization_id,
            CanonicalClaim.source_system == intake.source_system,
            CanonicalClaim.source_claim_id == intake.source_claim_id,
        ).order_by(CanonicalClaim.registration_version.desc())).all()
    registration = next((row for row in registrations if row.intake_id == intake_id), None)
    related = db.execute(select(ClaimIntake.intake_id, ClaimIntake.intake_status,
                                ClaimIntake.claim_received_date).where(
        ClaimIntake.provider_organization_id == intake.provider_organization_id,
        ClaimIntake.source_system == intake.source_system,
        ClaimIntake.source_claim_id == intake.source_claim_id,
    ).order_by(ClaimIntake.claim_received_date.desc(), ClaimIntake.intake_id.desc())).mappings().all()
    evidence_type, evidence_id = (
        ("CANONICAL_CLAIM", registration.canonical_claim_id) if registration else
        ("CANONICAL", intake.linked_dispute_claim_id) if intake.linked_dispute_claim_id else
        ("STAGED", intake_id)
    )
    evidence = accepted_remittance_snapshot(db, source_type=evidence_type, source_id=evidence_id)
    adjudications = [
        {key: item["adjudication"].get(key) for key in
         ("adjudication_id", "active_for_payment", "evidence")}
        for item in evidence["adjudications"]
    ]
    review_events = db.execute(select(AppAuthAuditEvent.event_type, AppAuthAuditEvent.occurred_at,
                                     AppAuthAuditEvent.outcome,
                                     AppAuthAuditEvent.details["automatic_registration"].as_boolean().label(
                                         "automatic_registration")).where(
        AppAuthAuditEvent.organization_id == intake.provider_organization_id,
        AppAuthAuditEvent.resource_id.in_([intake_id] + ([registration.canonical_claim_id] if registration else [])),
        AppAuthAuditEvent.event_type.in_(["A01_CLAIM_REGISTERED", "A01_CLAIM_APPROVAL_DECIDED"]),
    ).order_by(AppAuthAuditEvent.occurred_at, AppAuthAuditEvent.event_id)).mappings().all()
    return {
        "intake": ClaimIntakeDetailResponse.model_validate(intake),
        "source_claim": source_claim,
        "related_receipts": [dict(row) for row in related],
        "review_events": [dict(row) for row in review_events],
        "registrations": [{
            "intake_id": row.intake_id, "canonical_claim_id": row.canonical_claim_id,
            "registration_version": row.registration_version, "resource_version": row.resource_version,
            "registered_at": row.registered_at, "supersedes_canonical_claim_id": row.supersedes_canonical_claim_id,
        } for row in registrations],
        "adjudications": adjudications,
        "a02_ready": bool(registration and evidence["active_adjudications"]),
    }


@router.post("/organizations/{provider_id}/claim-submissions", status_code=201)
async def submit_claim(provider_id: UUID, source_system: str, request: Request,
                       principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    """Authenticate a provider submission, then register eligible receipts atomically."""
    authorize(db, principal, provider_id, "claim:import")
    try:
        allowed = source_is_authorized(principal.user_id, source_system)
    except (ValueError, OSError):
        raise HTTPException(503, "A01 source configuration is unavailable.") from None
    if not allowed:
        raise HTTPException(403, "The import principal is not bound to this source namespace.")
    body = await request.body()
    if not body or len(body) > 2 * 1024 * 1024:
        raise HTTPException(413, "Submission must contain at most 2 MB of source data.")
    try:
        envelope = parse_original_request(body)
        parsed = ClaimIntakeRequest.model_validate(envelope)
        if parsed.source_system.strip() != source_system.strip():
            raise ValueError("Source namespace mismatch")
    except ValueError:
        from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_quarantine import RejectedSubmissionStore
        try:
            reference = RejectedSubmissionStore.configured().store(body, provider_id=provider_id,
                principal_id=principal.user_id, source_system=source_system.strip())
        except (ValueError, OSError, SubprocessError):
            raise HTTPException(503, "Invalid submission; protected quarantine is unavailable.") from None
        raise HTTPException(422, {"code": "INVALID_FHIR_SUBMISSION", "quarantine_id": str(reference)}) from None
    require_storage(db)
    try:
        intake = service.import_external_claim(db, provider_id=provider_id, user_id=principal.user_id,
            source_system=source_system.strip(), payload=envelope["claim"], original_body=body,
            request=request, auto_register=True)
    except ValueError:
        raise HTTPException(422, "The source claim cannot be registered for this provider.") from None
    canonical_id = db.scalar(select(CanonicalClaim.canonical_claim_id).where(
        CanonicalClaim.intake_id == intake.intake_id,
        CanonicalClaim.provider_organization_id == provider_id,
    )) if intake.intake_status == "APPROVED" else None
    return {"intake_id": intake.intake_id, "intake_status": intake.intake_status,
            "registration_required": canonical_id is None, "canonical_claim_id": canonical_id}


class NoSourcePayload(BaseModel):
    """Execution accepts no client-supplied replacement financial or source data."""
    model_config = ConfigDict(extra="forbid")


class RemittanceAssociationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    adjudication_record_id: UUID


class DisputeLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispute_id: UUID
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link")
def link_dispute(provider_id: UUID, claim_id: UUID, payload: DisputeLinkRequest, request: Request,
    principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        return service.link_registered_claim_to_dispute(db, canonical_claim_id=claim_id, provider_id=provider_id,
            dispute_id=payload.dispute_id, user_id=principal.user_id, reason=payload.reason, request=request)
    except LookupError:
        raise HTTPException(404, "Registered claim not found.") from None
    except (ValueError, KeyError):
        raise HTTPException(409, "Linkage requires an approved claim, intact source proof and a matching provider/payer dispute.") from None


@router.post("/organizations/{provider_id}/canonical-claims/{claim_id}/remittance-associations")
def associate_remittance(provider_id: UUID, claim_id: UUID, payload: RemittanceAssociationRequest,
    request: Request, principal: AuthPrincipal = Depends(require_permission("claim:import")),
    db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    from backend.app.modules.provider_preidr.services.remittance.independent_remittance import associate_adjudication
    try:
        row = associate_adjudication(db, provider_id=provider_id, canonical_claim_id=claim_id,
            adjudication_record_id=payload.adjudication_record_id, user_id=principal.user_id, request=request)
        return {"decision_id": row.decision_id, "status": row.status, "canonical_claim_id": claim_id}
    except LookupError:
        raise HTTPException(404, "Claim or adjudication not found.") from None
    except ValueError:
        raise HTTPException(409, "Adjudication must have accepted provenance and matching provider, payer and claim identity.") from None


class RegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comments: str | None = Field(default=None, max_length=2000)


class DuplicateReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str
    reason: str = Field(min_length=1, max_length=2000)


class RevisionRegistrationRequest(RegistrationRequest):
    expected_previous_claim_id: UUID


def require_storage(db):
    deployed = db.execute(text("SELECT to_regclass('public.canonical_claim'), to_regclass('public.canonical_claim_analysis')")).one()
    if not all(deployed):
        raise HTTPException(503, "Dispute-independent registration requires migration 20261117_0012. No fallback registration was performed.")
    columns = db.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='canonical_claim' AND column_name IN ('registration_version','supersedes_canonical_claim_id','resource_version')")).scalar_one()
    if columns != 3:
        raise HTTPException(503, "Versioned canonical registration requires migration 20261117_0015.")


def authorize(db, principal, provider_id, action):
    allowed = (organization_membership_allows_claim_approval(
        db, user_id=principal.user_id, provider_organization_id=provider_id,
    ) if action in {"claim:approve", "claim:import"} else organization_membership_allows_a02(
        db, user_id=principal.user_id, provider_organization_id=provider_id, action=action,
    ))
    if not allowed:
        raise HTTPException(404, "Provider claim resource not found.")


def serialize_claim(row):
    return {"canonical_claim_id": row.canonical_claim_id, "intake_id": row.intake_id,
            "provider_organization_id": row.provider_organization_id,
            "source_system": row.source_system, "source_claim_id": row.source_claim_id,
            "registration_comment": row.registration_comment,
            "registered_at": row.registered_at, "claim": row.normalized_claim,
            "registration_version": row.registration_version,
            "supersedes_canonical_claim_id": row.supersedes_canonical_claim_id,
            "resource_version": row.resource_version}


def serialize_analysis(row):
    return {**row.result, "analysis_id": row.analysis_id,
            "analysis_version": row.analysis_version, "created_at": row.created_at}


@router.post("/organizations/{provider_id}/claim-imports", status_code=201)
async def import_claim(provider_id: UUID, payload: ClaimIntakeRequest, request: Request,
                 principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    """FHIR API and JSON-file imports share this A01 contract; no direct DB writes by connectors."""
    authorize(db, principal, provider_id, "claim:import")
    try:
        source_allowed = source_is_authorized(principal.user_id, payload.source_system)
    except (ValueError, OSError):
        raise HTTPException(503, "A01 source configuration is unavailable.") from None
    if not source_allowed:
        raise HTTPException(403, "The import principal is not bound to this source namespace.")
    require_storage(db)
    try:
        original_body = await request.body()
        if len(original_body) > 2 * 1024 * 1024:
            raise HTTPException(413, "Claim import exceeds the supported 2 MB limit.")
        envelope = parse_original_request(original_body)
        intake = service.import_external_claim(
            db, provider_id=provider_id, user_id=principal.user_id,
            source_system=payload.source_system,
            payload=envelope["claim"], request=request, original_body=original_body,
        )
        return {"intake_id": intake.intake_id, "intake_status": intake.intake_status,
                "registration_required": True, "canonical_claim_id": None}
    except ValueError:
        raise HTTPException(422, "The source claim must resolve to the authorized provider and pass input validation.") from None


@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/duplicate-review")
def review_duplicate(provider_id: UUID, intake_id: UUID, payload: DuplicateReviewRequest, request: Request,
                     principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        intake = service.resolve_duplicate_review(db, intake_id=intake_id, provider_id=provider_id,
            user_id=principal.user_id, decision=payload.decision, reason=payload.reason, request=request)
        return {"intake_id": intake.intake_id, "intake_status": intake.intake_status}
    except LookupError:
        raise HTTPException(404, "Claim intake not found.") from None
    except ValueError:
        raise HTTPException(409, "Duplicate review requires a supported decision and an eligible receipt.") from None


@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/registration")
def register_claim(provider_id: UUID, intake_id: UUID, request: Request,
                   payload: RegistrationRequest = Body(default_factory=RegistrationRequest),
                   principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        return serialize_claim(service.register_canonical_claim(
            db, intake_id=intake_id, provider_id=provider_id, user_id=principal.user_id,
            request=request, comments=payload.comments,
        ))
    except LookupError:
        raise HTTPException(404, "Claim intake not found.") from None
    except ValueError:
        raise HTTPException(409, "Registration requires a pending, validated claim without unresolved duplicates.") from None


@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/revision-registration")
def register_revision(provider_id: UUID, intake_id: UUID, payload: RevisionRegistrationRequest, request: Request,
                      principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        return serialize_claim(service.register_canonical_claim(db, intake_id=intake_id, provider_id=provider_id,
            user_id=principal.user_id, request=request, comments=payload.comments,
            expected_previous_claim_id=payload.expected_previous_claim_id))
    except LookupError:
        raise HTTPException(404, "Claim intake not found.") from None
    except ValueError:
        raise HTTPException(409, "Revision approval requires the exact latest registration and a distinct validated resource version.") from None


@router.get("/organizations/{provider_id}/claim-intakes/duplicate-review")
def duplicate_queue(provider_id: UUID, principal: AuthPrincipal = Depends(require_permission("claim:view")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "analysis:view")
    require_storage(db)
    rows = db.scalars(select(ClaimIntake).where(ClaimIntake.provider_organization_id == provider_id,
        ClaimIntake.intake_status == "DUPLICATE_REVIEW").order_by(ClaimIntake.claim_received_date, ClaimIntake.intake_id).limit(100)).all()
    return {"items": [{"intake_id": row.intake_id, "source_system": row.source_system,
        "source_claim_id": row.source_claim_id, "intake_status": row.intake_status,
        "resource_version": ((row.validation_result or {}).get("_a01_source", {}).get("normalized_claim", {}).get("provenance", {}).get("resource_version"))} for row in rows]}


@router.get("/organizations/{provider_id}/canonical-claims")
def list_claims(provider_id: UUID, principal: AuthPrincipal = Depends(require_permission("claim:view")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "analysis:view")
    require_storage(db)
    rows = db.scalars(select(CanonicalClaim).where(CanonicalClaim.provider_organization_id == provider_id)
                      .order_by(CanonicalClaim.registered_at.desc(), CanonicalClaim.registration_version.desc(), CanonicalClaim.canonical_claim_id).limit(100)).all()
    return {"items": [serialize_claim(row) for row in rows]}


@router.get("/organizations/{provider_id}/claim-intakes/{intake_id}/history")
def intake_history(provider_id: UUID, intake_id: UUID,
                   principal: AuthPrincipal = Depends(require_permission("claim:view")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "analysis:view")
    require_storage(db)
    intake = db.scalar(select(ClaimIntake).where(ClaimIntake.intake_id == intake_id,
                                                ClaimIntake.provider_organization_id == provider_id))
    if intake is None:
        raise HTTPException(404, "Claim intake not found.")
    canonical = db.scalar(select(CanonicalClaim).where(CanonicalClaim.intake_id == intake_id,
                                                       CanonicalClaim.provider_organization_id == provider_id))
    resources = [intake_id] + ([canonical.canonical_claim_id] if canonical else [])
    events = db.scalars(select(AppAuthAuditEvent).where(
        AppAuthAuditEvent.organization_id == provider_id, AppAuthAuditEvent.resource_id.in_(resources),
        AppAuthAuditEvent.event_type.in_(["A01_CLAIM_IMPORTED", "A01_CLAIM_REGISTERED", "A01_CLAIM_APPROVAL_DECIDED"]),
    ).order_by(AppAuthAuditEvent.occurred_at, AppAuthAuditEvent.event_id)).all()
    return {"intake_id": intake_id, "intake_status": intake.intake_status,
            "registration": serialize_claim(canonical) if canonical else None,
            "events": [{"event_type": event.event_type, "outcome": event.outcome,
                        "occurred_at": event.occurred_at, "metadata": event.details} for event in events]}


@router.post("/organizations/{provider_id}/canonical-claims/{claim_id}/analysis")
def analyze_claim(provider_id: UUID, claim_id: UUID, request: Request,
                  payload: NoSourcePayload | None = Body(default=None),
                  principal: AuthPrincipal = Depends(require_permission("analysis:execute")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "analysis:execute")
    require_storage(db)
    try:
        return serialize_analysis(service.analyze_registered_claim(
            db, canonical_claim_id=claim_id, provider_id=provider_id, user_id=principal.user_id, request=request,
        ))
    except LookupError:
        raise HTTPException(404, "Canonical claim not found.") from None
    except service.RemittanceRequired as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError:
        raise HTTPException(422, "Registered claim data is not suitable for analysis.") from None


@router.get("/organizations/{provider_id}/canonical-claims/{claim_id}/analysis/history")
def analysis_history(provider_id: UUID, claim_id: UUID,
                     principal: AuthPrincipal = Depends(require_permission("analysis:view")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "analysis:view")
    require_storage(db)
    owner = db.scalar(select(CanonicalClaim).where(CanonicalClaim.canonical_claim_id == claim_id,
                                                   CanonicalClaim.provider_organization_id == provider_id))
    if owner is None:
        raise HTTPException(404, "Canonical claim not found.")
    rows = db.scalars(select(CanonicalClaimAnalysis).where(CanonicalClaimAnalysis.canonical_claim_id == claim_id)
                      .order_by(CanonicalClaimAnalysis.analysis_version.desc()).limit(100)).all()
    return {"canonical_claim_id": claim_id, "items": [serialize_analysis(row) for row in rows]}
