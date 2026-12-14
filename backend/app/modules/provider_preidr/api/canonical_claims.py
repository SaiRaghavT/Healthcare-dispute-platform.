"""Authenticated integration and dispute-independent A01 → canonical DB → A02."""
from datetime import date
from typing import Literal
from uuid import UUID
from subprocess import SubprocessError
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, false, func, select, text, true
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.models import AppAuthAuditEvent, CanonicalClaim, CanonicalClaimAnalysis, ClaimIntake
from backend.app.modules.provider_preidr.schemas.api import (
    ClaimIntakeRequest, ClaimIntakeDetailResponse, ClaimIntakeSummaryResponse, NormalizedClaimResponse,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult, DuplicateDetectionResult, ResolvedClaimReferences, ReferenceIssue,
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

from backend.app.modules.provider_preidr.api.canonical_storage import require_storage


router = APIRouter(prefix="/api/v1/provider-preidr", tags=["Canonical claims"])
association_router = APIRouter(prefix="/api/v1/provider-preidr", tags=["Canonical associations"])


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
    provider_organization_id: UUID | None = None,
    canonical_claim_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    analysis_status: Literal["COMPLETED", "FAILED", "NOT_ANALYZED", "PENDING_REVIEW"] | None = None,
    remittance_first: bool = False,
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
        func.coalesce(analysis.review_status, analysis.result["analysis_status"].astext).label("analysis_status"),
    ).where(analysis.canonical_claim_id == latest.c.canonical_claim_id).order_by(
        analysis.analysis_version.desc(),
    ).limit(1).lateral()
    service_date = latest.c.normalized_claim["date_of_service"].astext
    external_id = func.coalesce(
        latest.c.normalized_claim["selected_business_identifier"]["value"].astext,
        latest.c.source_claim_id,
    )
    filters = [latest.c.canonical_claim_id == canonical_claim_id] if canonical_claim_id else [latest.c.revision_rank == 1]
    if provider_organization_id:
        filters.append(latest.c.provider_organization_id == provider_organization_id)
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
        latest.c.normalized_claim["lines"].label("lines"),
        ClaimIntake.linked_dispute_id, ClaimIntake.linked_dispute_claim_id,
        latest_analysis.c.analysis_id, latest_analysis.c.analysis_version, latest_analysis.c.analysis_status,
    ).select_from(latest).outerjoin(latest_analysis, true() if can_view_analysis else false()).outerjoin(
        ClaimIntake, (ClaimIntake.intake_id == latest.c.intake_id)
        & (ClaimIntake.provider_organization_id == latest.c.provider_organization_id),
    ).where(*filters)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    order = (latest.c.registered_at.desc(), latest.c.canonical_claim_id)
    if remittance_first:
        matching_ids = db.scalars(query.with_only_columns(latest.c.canonical_claim_id)).all()
        ready = accepted_canonical_remittance_claim_ids(db, matching_ids, source_type="CANONICAL_CLAIM")
        if ready:
            order = (latest.c.canonical_claim_id.in_(ready).desc(), *order)
    rows = db.execute(query.order_by(*order).limit(limit).offset(offset)).mappings().all()
    if not remittance_first:
        ready = accepted_canonical_remittance_claim_ids(
            db, [row["canonical_claim_id"] for row in rows], source_type="CANONICAL_CLAIM",
        )
    payer_ids = list({row["payer_organization_id"] for row in rows if row.get("payer_organization_id")})
    payer_names = {}
    if payer_ids:
        org_rows = db.execute(
            text("SELECT organization_id::text AS id, organization_name FROM public.organization WHERE organization_id::text = ANY(:ids)"),
            {"ids": payer_ids},
        ).mappings().all()
        payer_names = {org["id"]: org["organization_name"] for org in org_rows if org.get("organization_name")}
    return {"total": total, "items": [
        {**row, "payer_name": payer_names.get(row.get("payer_organization_id")), "a02_ready": row["canonical_claim_id"] in ready} for row in rows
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
    if registration and isinstance(registration.normalized_claim, dict):
        reg_norm = registration.normalized_claim
        for key in (
            "provenance", "source_references", "patient_reference", "provider_reference",
            "payer_reference", "diagnoses", "lines", "selected_business_identifier",
            "date_of_service", "billed_amount", "currency",
        ):
            if key not in source_claim and key in reg_norm:
                source_claim[key] = reg_norm[key]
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
        {
            **{key: item["adjudication"].get(key) for key in
               ("adjudication_id", "active_for_payment", "evidence")},
            "payment": {
                "date": item["transaction"].get("payment_date"),
                "method": item["transaction"].get("payment_method_code"),
                "trace_number": (item["transaction"].get("trace") or {}).get("trace_number"),
                "transaction_control_number": item["transaction"].get("transaction_control_number"),
                "amount": item["transaction"].get("payment_amount_evidence"),
                "provider_adjustments": item["transaction"].get("provider_adjustments", []),
            },
        }
        for item in evidence["adjudications"]
    ]
    adjudicated_service_line_count = (
        sum(len(item["adjudication"]["evidence"]["service_lines"]) for item in evidence["active_adjudications"])
        if evidence["active_adjudications"] and all(
            isinstance(item["adjudication"].get("evidence", {}).get("service_lines"), list)
            for item in evidence["active_adjudications"]
        ) else None
    )
    review_events = db.execute(select(AppAuthAuditEvent.event_type, AppAuthAuditEvent.occurred_at,
                                     AppAuthAuditEvent.outcome,
                                     AppAuthAuditEvent.details["automatic_registration"].as_boolean().label(
                                         "automatic_registration")).where(
        AppAuthAuditEvent.organization_id == intake.provider_organization_id,
        AppAuthAuditEvent.resource_id.in_([intake_id] + ([registration.canonical_claim_id] if registration else [])),
        AppAuthAuditEvent.event_type.in_(["A01_CLAIM_REGISTERED", "A01_CLAIM_APPROVAL_DECIDED"]),
    ).order_by(AppAuthAuditEvent.occurred_at, AppAuthAuditEvent.event_id)).mappings().all()
    intake_payload = ClaimIntakeDetailResponse.model_validate(intake).model_dump(mode="json")
    if not intake_payload.get("lines") and source_claim.get("lines"):
        intake_payload["lines"] = [
            {
                "line_number": ln.get("line_number") or (idx + 1),
                "service_code": ln.get("service_code") or "",
                "service_description": ln.get("service_description"),
                "place_of_service": ln.get("place_of_service"),
                "modifiers": ln.get("modifiers") or ln.get("modifier_concepts") or [],
                "units": float(ln.get("units") or 1),
                "billed_amount": float(ln.get("source_net_amount") if ln.get("source_net_amount") is not None else (ln.get("billed_amount") or 0)),
                "service_date": ln.get("service_date"),
                "currency": ln.get("currency") or source_claim.get("currency") or "USD",
            }
            for idx, ln in enumerate(source_claim["lines"])
            if isinstance(ln, dict)
        ]
    elif intake_payload.get("lines") and source_claim.get("lines"):
        mods_by_num = {
            ln.get("line_number") or (idx + 1): (ln.get("modifiers") or ln.get("modifier_concepts") or [])
            for idx, ln in enumerate(source_claim["lines"])
            if isinstance(ln, dict)
        }
        for idx, ln in enumerate(intake_payload["lines"]):
            if not ln.get("modifiers"):
                ln["modifiers"] = mods_by_num.get(ln.get("line_number") or (idx + 1), [])
    return {
        "intake": intake_payload,
        "review": service.review_state(intake),
        "saved_validation": _saved_intake_validation(intake, registration),
        "processing_history": ((intake.validation_result or {}).get("_a01_workflow") or {}).get("validation_history", []),
        "source_claim": source_claim,
        "related_receipts": [dict(row) for row in related],
        "review_events": [dict(row) for row in review_events],
        "registrations": [{
            "intake_id": row.intake_id, "canonical_claim_id": row.canonical_claim_id,
            "registration_version": row.registration_version, "resource_version": row.resource_version,
            "registered_at": row.registered_at, "supersedes_canonical_claim_id": row.supersedes_canonical_claim_id,
        } for row in registrations],
        "adjudications": adjudications,
        "adjudicated_service_line_count": adjudicated_service_line_count,
        "a02_ready": bool(registration and evidence["active_adjudications"]),
    }


@router.post("/organizations/{provider_id}/claim-submissions", status_code=201)
async def submit_claim(provider_id: UUID, source_system: str, request: Request,
                       principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    """Authenticate a provider submission and stage it for human review."""
    authorize(db, principal, provider_id, "claim:import")
    try:
        allowed = source_is_authorized(principal.user_id, source_system, provider_id)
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
    return _persist_provider_submission(db, principal, provider_id, source_system, envelope, body, request)


def _persist_provider_submission(db, principal, provider_id, source_system, envelope, body, request):
    require_storage(db)
    try:
        intake = service.import_external_claim(
            db, provider_id=provider_id, user_id=principal.user_id, source_system=source_system.strip(),
            payload=envelope["claim"], original_body=body, request=request,
        )
    except ValueError:
        raise HTTPException(422, "The source claim cannot be registered for this provider.") from None
    canonical_id = db.scalar(select(CanonicalClaim.canonical_claim_id).where(
        CanonicalClaim.intake_id == intake.intake_id,
        CanonicalClaim.provider_organization_id == provider_id,
    )) if intake.intake_status == "APPROVED" else None
    return {"intake_id": intake.intake_id, "intake_status": intake.intake_status,
            "canonical_claim_id": canonical_id}


class RemittanceAssociationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    adjudication_record_id: UUID


class DisputeLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispute_id: UUID
    reason: str = Field(min_length=1, max_length=2000)


@association_router.post("/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link")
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


@association_router.post("/organizations/{provider_id}/canonical-claims/{claim_id}/remittance-associations")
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


class DuplicateReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["REJECT", "RETURN_FOR_CORRECTION", "ACCEPT_REVISION"]
    reason: str = Field(min_length=1, max_length=2000)
    expected_previous_claim_id: UUID | None = None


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


@router.post("/organizations/{provider_id}/claim-imports", status_code=201)
async def import_claim(provider_id: UUID, payload: ClaimIntakeRequest, request: Request,
                 principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    """FHIR API and JSON-file imports share this A01 contract; no direct DB writes by connectors."""
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        source_allowed = source_is_authorized(principal.user_id, payload.source_system, provider_id)
    except (ValueError, OSError):
        raise HTTPException(503, "A01 source configuration is unavailable.") from None
    if not source_allowed:
        raise HTTPException(403, "The import principal is not bound to this source namespace.")
    original_body = await request.body()
    if len(original_body) > 2 * 1024 * 1024:
        raise HTTPException(413, "Claim import exceeds the supported 2 MB limit.")
    try:
        envelope = parse_original_request(original_body)
    except ValueError:
        raise HTTPException(422, "Invalid claim source JSON.") from None
    return _persist_provider_submission(db, principal, provider_id, payload.source_system, envelope, original_body, request)


class StagedClaimValidationResponse(BaseModel):
    intake_id: UUID
    intake_status: str
    validation_profile: Literal["legacy-compatible", "R4_A01_V1"]
    validation_status: Literal["VALIDATION_FAILED", "REFERENCE_FAILED", "DUPLICATE_REVIEW", "PENDING_REVIEW", "APPROVED"]
    business_validation: BusinessValidationResult
    reference_validation: ResolvedClaimReferences | None = None
    duplicate_detection: DuplicateDetectionResult | None = None
    normalized_claim: NormalizedClaimResponse | None = None
    findings: dict[str, list[ReferenceIssue]]
    review: dict
    canonical_claim_id: UUID | None = None


def _saved_intake_validation(intake, canonical=None):
    validation = intake.validation_result or {}
    workflow = validation.get("_a01_workflow") or {}
    history = workflow.get("validation_history") or []
    if not history:
        return None
    business = BusinessValidationResult.model_validate(validation["business_validation"])
    reference = validation.get("reference_validation")
    references = ResolvedClaimReferences.model_validate(reference) if reference is not None else None
    status = history[-1]["status"]
    if canonical is not None and status == "PENDING_REVIEW":
        status = "APPROVED"
    return StagedClaimValidationResponse(
        intake_id=intake.intake_id, intake_status=intake.intake_status,
        validation_profile=workflow["validation_profile"], validation_status=status,
        business_validation=business, reference_validation=references,
        duplicate_detection=intake.duplicate_result, normalized_claim=validation.get("normalized_claim"),
        findings=service.validation_findings(business, references), review=service.review_state(intake),
        canonical_claim_id=canonical.canonical_claim_id if canonical is not None else None,
    )


@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/validation",
             response_model=StagedClaimValidationResponse)
@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/revalidation",
             response_model=StagedClaimValidationResponse)
def validate_staged_claim(provider_id: UUID, intake_id: UUID,
                          principal: AuthPrincipal = Depends(require_permission("claim:import")),
                          db: Session = Depends(get_db)):
    """Revalidate an exception receipt; automatically creates canonical claim if clean."""
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        result = service.validate_and_save_intake(db, intake_id=intake_id, provider_id=provider_id,
                                                 user_id=principal.user_id)
        result["findings"] = service.validation_findings(result["business_validation"], result.get("reference_validation"))
        return result
    except LookupError:
        raise HTTPException(404, "Claim intake not found.") from None
    except service.RegistrationConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/duplicate-review")
@router.post("/organizations/{provider_id}/claim-intakes/{intake_id}/exception-review")
def review_duplicate(provider_id: UUID, intake_id: UUID, payload: DuplicateReviewRequest, request: Request,
                     principal: AuthPrincipal = Depends(require_permission("claim:import")), db: Session = Depends(get_db)):
    authorize(db, principal, provider_id, "claim:import")
    require_storage(db)
    try:
        intake = service.resolve_duplicate_review(db, intake_id=intake_id, provider_id=provider_id,
            user_id=principal.user_id, decision=payload.decision, reason=payload.reason, request=request,
            expected_previous_claim_id=payload.expected_previous_claim_id)
        canonical = db.scalar(select(CanonicalClaim).where(
            CanonicalClaim.intake_id == intake.intake_id, CanonicalClaim.provider_organization_id == provider_id,
        )) if intake.intake_status == "APPROVED" else None
        return {"intake_id": intake.intake_id, "intake_status": intake.intake_status,
                "canonical_claim_id": canonical.canonical_claim_id if canonical else None}
    except LookupError:
        raise HTTPException(404, "Claim intake not found.") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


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
    if not rows:
        return {"items": []}

    claim_ids = [row.canonical_claim_id for row in rows]
    accepted_ids = accepted_canonical_remittance_claim_ids(db, claim_ids)
    analyses = db.scalars(
        select(CanonicalClaimAnalysis)
        .where(CanonicalClaimAnalysis.canonical_claim_id.in_(claim_ids))
        .order_by(CanonicalClaimAnalysis.canonical_claim_id, CanonicalClaimAnalysis.analysis_version.desc())
    ).all()
    latest_analysis_by_claim: dict[UUID, CanonicalClaimAnalysis] = {}
    for analysis in analyses:
        latest_analysis_by_claim.setdefault(analysis.canonical_claim_id, analysis)

    items = []
    for row in rows:
        item = serialize_claim(row)
        norm = row.normalized_claim or {}
        analysis = latest_analysis_by_claim.get(row.canonical_claim_id)
        fin = (analysis.result or {}).get("financial", {}) if analysis and isinstance(analysis.result, dict) else {}
        allowed = fin.get("allowed_amount_effective")
        paid = fin.get("paid_amount_effective")
        billed = fin.get("billed_amount_effective") if fin.get("billed_amount_effective") is not None else norm.get("billed_amount")
        has_accepted = row.canonical_claim_id in accepted_ids
        if has_accepted and (allowed is None or paid is None):
            snap = accepted_remittance_snapshot(db, source_type="CANONICAL_CLAIM", source_id=row.canonical_claim_id)
            active = snap.get("active_adjudications") or []
            if active:
                ev = active[-1].get("adjudication", {}).get("evidence") or {}
                if allowed is None:
                    val = ev.get("payer_reported_allowed_amount")
                    allowed = val.get("amount") if isinstance(val, dict) else val
                if paid is None:
                    val = ev.get("payer_paid_amount")
                    paid = val.get("amount") if isinstance(val, dict) else val
        item["billed_amount"] = float(billed) if billed is not None else None
        item["allowed_amount"] = float(allowed) if allowed is not None else None
        item["paid_amount"] = float(paid) if paid is not None else None
        item["remittance_status"] = "RECONCILED" if has_accepted else "UNVERIFIED"
        items.append(item)
    return {"items": items}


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
