
from uuid import UUID
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    status,
    Request,
)
from sqlalchemy import bindparam, func, select, text
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import parse_original_request

from backend.app.modules.provider_preidr.models.claim_intake import (
    ClaimIntake,
)

from backend.app.modules.provider_preidr.schemas.api import (
    ClaimIntakeRequest,
    ClaimIntakeProcessingResponse,
    ClaimIntakeDetailResponse,
    ClaimIntakeListResponse,
    ClaimIntakeSummaryResponse,
    NormalizedClaimResponse,
    DisputeClaimIntakeResponse,
    DisputeClaimResponse,
    DisputeClaimListResponse,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import (
    build_reference_directory,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import validate_claim_references

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_intake_service import (
    process_claim_intake,
)

from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_intake_service import (
    process_existing_dispute_claim,
)
from backend.app.core.human_auth import AuthPrincipal, get_current_principal, require_permission
from backend.app.modules.provider_preidr.services.claim_approval_service import (
    ClaimApprovalConflictError,
    ClaimApprovalNotFoundError,
    ClaimApprovalValidationError,
    decide_claim_approval,
    get_approval_history,
    list_pending_claim_approvals,
)
from backend.app.modules.provider_preidr.services.organization_membership_authorization import (
    organization_membership_allows_claim_approval,
)
from backend.app.modules.provider_preidr.models.organization_membership import (
    organization_role,
    user_organization,
)
from backend.app.modules.provider_preidr.services.a02_readiness import (
    load_canonical_a02_readiness,
)
from backend.app.modules.provider_preidr.schemas.approval import (
    ClaimApprovalDecisionRequest,
    ClaimApprovalDecisionResponse,
    ClaimApprovalHistoryEntry,
    ClaimApprovalQueueResponse,
    ClaimApprovalReviewResponse,
)


def _authorize_intake_provider(db, principal, claim, directory):
    references = validate_claim_references(claim, directory)
    provider_id = references.provider_organization_id
    if provider_id is None or not organization_membership_allows_claim_approval(
        db, user_id=principal.user_id, provider_organization_id=provider_id,
    ):
        raise HTTPException(404, "Provider claim resource not found.")


router = APIRouter(
    prefix="/api/v1/provider-preidr",
    tags=["A01 - Claim Intake & Validation"],
)


@router.get("/claim-approvals", response_model=ClaimApprovalQueueResponse)
def claim_approval_queue(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_permission("claim:approve")),
):
    items, total = list_pending_claim_approvals(
        db, user_id=principal.user_id, limit=limit, offset=offset
    )
    return ClaimApprovalQueueResponse(
        items=[ClaimIntakeDetailResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/claim-intakes/{intake_id}/approval-history", response_model=list[ClaimApprovalHistoryEntry])
def claim_approval_history(
    intake_id: UUID,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_permission("claim:approve")),
):
    intake = db.get(ClaimIntake, intake_id)
    if intake is None or not organization_membership_allows_claim_approval(
        db, user_id=principal.user_id,
        provider_organization_id=intake.provider_organization_id,
    ):
        raise HTTPException(status_code=404, detail="Claim intake not found.")
    return [ClaimApprovalHistoryEntry.model_validate(row) for row in get_approval_history(db, intake_id)]


@router.post(
    "/claim-intakes/{intake_id}/approval",
    response_model=ClaimApprovalDecisionResponse,
)
def decide_intake_approval(
    intake_id: UUID,
    payload: ClaimApprovalDecisionRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_permission("claim:approve")),
):
    intake = db.get(ClaimIntake, intake_id)
    if intake is None or not organization_membership_allows_claim_approval(
        db, user_id=principal.user_id,
        provider_organization_id=intake.provider_organization_id,
    ):
        raise HTTPException(status_code=404, detail="Claim intake not found.")
    try:
        result = decide_claim_approval(
            db, intake_id=intake_id, actor_user_id=principal.user_id,
            provider_organization_id=intake.provider_organization_id,
            payload=payload, request=request,
            request_id=request.headers.get("X-Request-ID"),
        )
    except ClaimApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ClaimApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ClaimApprovalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ClaimApprovalDecisionResponse(
        intake_id=intake_id,
        intake_status=result.intake.intake_status,
        decision=ClaimApprovalHistoryEntry.model_validate(result.decision),
    )


@router.get(
    "/claims",
    summary="List staged and canonical claims",
    description="Returns claims from both claim intake and dispute claim tables with unified pagination.",
)
def list_all_claims(
    source_type: Literal["STAGED", "CANONICAL"] | None = Query(default=None),
    intake_status: str | None = Query(default=None),
    search: str | None = Query(default=None, min_length=1, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
):
    """List persisted claims owned by the caller's active provider memberships."""
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
        summarize_reference_validation,
    )

    provider_membership = user_organization.join(
        organization_role,
        (user_organization.c.role_id == organization_role.c.role_id)
        & (user_organization.c.organization_type == organization_role.c.organization_type),
    )
    provider_ids = db.execute(
        select(user_organization.c.organization_id)
        .select_from(provider_membership)
        .where(
            user_organization.c.user_id == principal.user_id,
            user_organization.c.is_active.is_(True),
            user_organization.c.organization_type == "PROVIDER",
            organization_role.c.organization_type == "PROVIDER",
        )
        .distinct()
    ).scalars().all()

    filters = ["owner_provider_id IN :provider_ids"]
    params: dict[str, object] = {
        "limit": limit,
        "offset": offset,
        "provider_ids": tuple(str(value) for value in provider_ids),
    }
    if source_type:
        filters.append("source_type = :source_type")
        params["source_type"] = source_type
    if intake_status:
        filters.append("validation_status = :intake_status")
        params["intake_status"] = intake_status
    if search:
        filters.append("claim_reference ILIKE :search")
        params["search"] = f"%{search.strip()}%"
    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

    rows_cte = """
        WITH claim_rows AS (
            SELECT
                'STAGED'::text AS source_type,
                ci.provider_organization_id::text AS owner_provider_id,
                ci.intake_id::text AS source_id,
                ci.linked_dispute_id::text AS dispute_id,
                staged_dc.dispute_reference AS dispute_reference,
                ci.source_claim_id AS claim_reference,
                ci.patient_id::text AS patient_ref,
                ci.provider_organization_id::text AS provider_ref,
                ci.payer_organization_id::text AS payer_ref,
                staged_payer.organization_name AS payer_name,
                COALESCE(ci.date_of_service, ci.claim_created_date) AS date_of_service,
                ci.billed_amount,
                ci.allowed_amount,
                ci.paid_amount,
                ci.currency,
                ci.intake_status AS validation_status,
                NULL::text AS reference_status,
                CASE WHEN ci.intake_status IN ('REFERENCE_FAILED', 'VALIDATION_FAILED') THEN false ELSE true END AS a02_eligible,
                CASE
                    WHEN ci.intake_status = 'REFERENCE_FAILED' THEN 'Entity reference validation failed; resolve missing or invalid references before running A02 analysis.'
                    WHEN ci.intake_status = 'VALIDATION_FAILED' THEN 'Mandatory business validation checks failed; resolve claim validation errors before running A02 analysis.'
                    ELSE NULL
                END AS a02_ineligible_reason,
                'DIAGNOSTIC_PREVIEW'::text AS remittance_status,
                ci.validation_result AS _validation_result,
                ci.patient_id AS _patient_id,
                ci.provider_organization_id AS _provider_id,
                ci.payer_organization_id AS _payer_id,
                ci.updated_at AS last_updated
            FROM public.claim_intake ci
            LEFT JOIN public.dispute_case staged_dc ON staged_dc.dispute_id = ci.linked_dispute_id
            LEFT JOIN public.organization staged_payer ON staged_payer.organization_id = ci.payer_organization_id

            UNION ALL

            SELECT
                'CANONICAL'::text AS source_type,
                dc.organization_id::text AS owner_provider_id,
                c.dispute_claim_id::text AS source_id,
                c.dispute_id::text AS dispute_id,
                dc.dispute_reference AS dispute_reference,
                c.claim_number AS claim_reference,
                COALESCE(c.patient_reference, p.external_patient_id, c.patient_id::text) AS patient_ref,
                COALESCE(primary_org.address ->> 'source_record_id', primary_org.organization_id::text) AS provider_ref,
                COALESCE(opposing_org.address ->> 'source_record_id', opposing_org.organization_id::text) AS payer_ref,
                opposing_org.organization_name AS payer_name,
                COALESCE(c.claim_received_date, c.claim_created_date) AS date_of_service,
                c.billed_amount,
                c.allowed_amount,
                c.paid_amount,
                c.currency,
                COALESCE(c.claim_status, 'PERSISTED') AS validation_status,
                NULL::text AS reference_status,
                false AS a02_eligible,
                'Canonical A02 readiness has not been verified.'::text AS a02_ineligible_reason,
                'UNVERIFIED'::text AS remittance_status,
                NULL::jsonb AS _validation_result,
                NULL::uuid AS _patient_id,
                NULL::uuid AS _provider_id,
                NULL::uuid AS _payer_id,
                c.created_at AS last_updated
            FROM public.dispute_claim c
            LEFT JOIN public.patient p ON p.patient_id = c.patient_id
            LEFT JOIN public.dispute_case dc ON dc.dispute_id = c.dispute_id
            LEFT JOIN public.organization primary_org ON primary_org.organization_id = dc.organization_id
            LEFT JOIN public.organization opposing_org ON opposing_org.organization_id = dc.opposing_organization_id
            LEFT JOIN (
                SELECT dispute_claim_id, COUNT(*) AS line_count
                FROM public.dispute_line_item
                GROUP BY dispute_claim_id
            ) lines ON lines.dispute_claim_id = c.dispute_claim_id
        )
    """
    total_statement = text(
        f"{rows_cte} SELECT count(*) FROM claim_rows {where_clause}"
    ).bindparams(bindparam("provider_ids", expanding=True))
    total = db.execute(total_statement, params).scalar_one()
    rows_statement = text(
        f"{rows_cte} SELECT * FROM claim_rows {where_clause} "
        "ORDER BY date_of_service DESC NULLS LAST, last_updated DESC NULLS LAST, source_id "
        "LIMIT :limit OFFSET :offset"
    ).bindparams(bindparam("provider_ids", expanding=True))
    rows = db.execute(rows_statement, params).mappings().all()
    canonical_ids = [
        UUID(item["source_id"])
        for item in rows
        if item["source_type"] == "CANONICAL"
    ]
    canonical_readiness = load_canonical_a02_readiness(db, canonical_ids)
    items = []
    for result in rows:
        item = dict(result)
        item.pop("owner_provider_id")
        if item["source_type"] == "STAGED":
            item["reference_status"], _ = summarize_reference_validation(
                item.pop("_validation_result"),
                patient_id=item.pop("_patient_id"),
                provider_organization_id=item.pop("_provider_id"),
                payer_organization_id=item.pop("_payer_id"),
            )
        else:
            readiness = canonical_readiness.get(UUID(item["source_id"]))
            if readiness is not None:
                item["a02_eligible"] = readiness.eligible
                item["a02_ineligible_reason"] = readiness.reason
                item["remittance_status"] = readiness.remittance_status
            for internal_key in (
                "_validation_result",
                "_patient_id",
                "_provider_id",
                "_payer_id",
            ):
                item.pop(internal_key)
        items.append(item)
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# ============================================================
# POST 1: OPTION B - CLAIM INTAKE WITHOUT EXISTING DISPUTE
# ============================================================

@router.post(
    "/claims/intake",
    response_model=ClaimIntakeProcessingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Receive and stage a FHIR Claim",
    description=(
        "Option B: Accepts a FHIR Claim, normalizes it, performs "
        "business validation, resolves patient/provider/payer references, "
        "checks for potential duplicates, and persists the claim in "
        "the claim-intake staging tables. It does not create a dispute."
    ),
    responses={
        201: {"description": "Claim processed and staged."},
        422: {"description": "Invalid FHIR Claim request."},
    },
)
async def intake_claim(
    request: ClaimIntakeRequest,
    http_request: Request,
    principal: AuthPrincipal = Depends(require_permission("claim:approve")),
    db: Session = Depends(get_db),
):
    original_body = await http_request.body()
    try:
        payload = parse_original_request(original_body)["claim"]
    except ValueError:
        raise HTTPException(422, "Invalid claim source JSON.") from None

    normalized_claim = normalize_fhir_claim(
        payload=payload,
        source_system=request.source_system,
    )

    reference_directory = build_reference_directory(
        db=db,
        claim=normalized_claim,
    )
    _authorize_intake_provider(db, principal, normalized_claim, reference_directory)

    result = process_claim_intake(
        db=db,
        payload=payload,
        source_system=request.source_system,
        reference_directory=reference_directory,
        original_body=original_body,
    )

    return ClaimIntakeProcessingResponse(
        intake=ClaimIntakeDetailResponse.model_validate(result.intake),
        normalized_claim=NormalizedClaimResponse.model_validate(
            result.normalized_claim.model_dump(exclude={"raw_source"})
        ),
        business_validation=result.business_validation,
        reference_validation=result.reference_validation,
        duplicate_detection=result.duplicate_detection,
    )


# ============================================================
# POST 2: OPTION A - CLAIM INTAKE FOR EXISTING DISPUTE
# ============================================================

@router.post(
    "/disputes/{dispute_id}/claims",
    response_model=DisputeClaimIntakeResponse,
    status_code=status.HTTP_200_OK,
    summary="Receive a claim for an existing dispute",
    description=(
        "Option A: Accepts a FHIR Claim for an existing provider dispute. "
        "Validates the claim, resolves references, checks dispute/provider "
        "alignment, detects potential duplicates, and stages a valid claim "
        "for authorized human approval. Canonical claim creation occurs only "
        "after an explicit approval decision."
    ),
    responses={
        200: {
            "description": (
                "Claim intake outcome. Check the response status field "
                "for PENDING_REVIEW, VALIDATION_FAILED, REFERENCE_FAILED, "
                "DUPLICATE_REVIEW, or DISPUTE_INVALID."
            )
        },
        422: {"description": "Invalid FHIR Claim request."},
    },
)
async def intake_claim_for_dispute(
    dispute_id: UUID,
    request: ClaimIntakeRequest,
    http_request: Request,
    principal: AuthPrincipal = Depends(require_permission("claim:approve")),
    db: Session = Depends(get_db),
):
    original_body = await http_request.body()
    try:
        payload = parse_original_request(original_body)["claim"]
    except ValueError:
        raise HTTPException(422, "Invalid claim source JSON.") from None

    normalized_claim = normalize_fhir_claim(
        payload=payload,
        source_system=request.source_system,
    )

    reference_directory = build_reference_directory(
        db=db,
        claim=normalized_claim,
    )
    _authorize_intake_provider(db, principal, normalized_claim, reference_directory)

    result = process_existing_dispute_claim(
        db=db,
        dispute_id=dispute_id,
        payload=payload,
        source_system=request.source_system,
        reference_directory=reference_directory,
        original_body=original_body,
    )

    message = result.message

    if result.status == "DISPUTE_INVALID":
        message = "The target dispute is invalid or does not match the claim."

    return DisputeClaimIntakeResponse(
        status=result.status,
        claim=(
            NormalizedClaimResponse.model_validate(
                result.claim.model_dump(exclude={"raw_source"})
            )
            if result.claim is not None
            else None
        ),
        business_validation=result.business_validation,
        reference_validation=result.reference_validation,
        duplicate_result=result.duplicate_result,
        dispute_claim_id=result.dispute_claim_id,
        intake_id=result.intake_id,
        message=message,
    )


# ============================================================
# GET 1: LIST STAGED CLAIM INTAKES
# ============================================================

@router.get(
    "/claim-intakes",
    response_model=ClaimIntakeListResponse,
    summary="List staged claim intakes",
    description=(
        "Returns staged claims with optional filters for intake status, "
        "source system, and source claim ID. Supports pagination."
    ),
)
def list_claim_intakes(
    intake_status: str | None = Query(
        default=None,
        description=(
            "Filter by intake status, e.g. READY_FOR_REVIEW, "
            "VALIDATION_FAILED, or DUPLICATE_REVIEW."
        ),
    ),
    source_system: str | None = Query(
        default=None,
        min_length=1,
        max_length=80,
        description="Filter by the originating source system.",
    ),
    source_claim_id: str | None = Query(
        default=None,
        min_length=1,
        max_length=255,
        description="Filter by the original source claim ID.",
    ),
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of records to return.",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Number of records to skip.",
    ),
    db: Session = Depends(get_db),
):
    filters = []

    if intake_status:
        filters.append(
            ClaimIntake.intake_status == intake_status
        )

    if source_system:
        filters.append(
            ClaimIntake.source_system == source_system
        )

    if source_claim_id:
        filters.append(
            ClaimIntake.source_claim_id == source_claim_id
        )

    total_statement = (
        select(func.count())
        .select_from(ClaimIntake)
    )

    if filters:
        total_statement = total_statement.where(*filters)

    total = db.scalar(total_statement) or 0

    items_statement = (
        select(ClaimIntake)
        .where(*filters)
        .order_by(
            ClaimIntake.claim_received_date.desc(),
            ClaimIntake.intake_id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )

    intakes = db.scalars(items_statement).all()

    return ClaimIntakeListResponse(
        items=[
            ClaimIntakeSummaryResponse.model_validate(intake)
            for intake in intakes
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


# ============================================================
# GET 2: RETRIEVE ONE STAGED CLAIM WITH SERVICE LINES
# ============================================================

@router.get(
    "/claim-intakes/{intake_id}",
    response_model=ClaimIntakeDetailResponse,
    summary="Get staged claim intake details",
    description=(
        "Returns one staged claim, including its validation results, "
        "duplicate detection results, and normalized service lines. "
        "Raw FHIR source data is not exposed."
    ),
    responses={
        200: {"description": "Claim intake details returned successfully."},
        404: {"description": "Claim intake not found."},
    },
)
def get_claim_intake(
    intake_id: UUID,
    db: Session = Depends(get_db),
):
    statement = (
        select(ClaimIntake)
        .options(
            selectinload(ClaimIntake.lines)
        )
        .where(
            ClaimIntake.intake_id == intake_id
        )
    )

    intake = db.scalars(statement).first()

    if intake is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim intake not found.",
        )

    return ClaimIntakeDetailResponse.model_validate(intake)


# ============================================================
# HELPER: FETCH SERVICE LINES FOR A DISPUTE CLAIM
# ============================================================

def _get_dispute_claim_lines(
    db: Session,
    dispute_id: UUID,
    dispute_claim_id: UUID,
):
    statement = text(
        """
        SELECT
            line_item_id,
            dispute_claim_id,
            dispute_id,
            line_number,
            service_code_system,
            service_code,
            service_description,
            modifiers,
            place_of_service,
            service_date,
            units,
            billed_amount,
            allowed_amount,
            paid_amount,
            disputed_amount,
            currency,
            fhir_item_sequence,
            source_system,
            created_at
        FROM public.dispute_line_item
        WHERE dispute_id = :dispute_id
          AND dispute_claim_id = :dispute_claim_id
        ORDER BY line_number ASC
        """
    )

    rows = db.execute(
        statement,
        {
            "dispute_id": dispute_id,
            "dispute_claim_id": dispute_claim_id,
        },
    ).mappings().all()

    return [dict(row) for row in rows]


# ============================================================
# GET 3: LIST CLAIMS ASSOCIATED WITH A DISPUTE
# ============================================================

@router.get(
    "/disputes/{dispute_id}/claims",
    response_model=DisputeClaimListResponse,
    summary="List claims associated with a dispute",
    description=(
        "Returns canonical claims linked to a dispute, including "
        "their service line items. Supports pagination."
    ),
    responses={
        200: {"description": "Dispute claims returned successfully."},
    },
)
def list_dispute_claims(
    dispute_id: UUID,
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of claims to return.",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Number of claims to skip.",
    ),
    db: Session = Depends(get_db),
):
    total_statement = text(
        """
        SELECT COUNT(*)
        FROM public.dispute_claim
        WHERE dispute_id = :dispute_id
        """
    )

    total = db.execute(
        total_statement,
        {"dispute_id": dispute_id},
    ).scalar_one()

    claims_statement = text(
        """
        SELECT
            dispute_claim_id,
            dispute_id,
            claim_number,
            claim_type,
            claim_status,
            patient_reference,
            payer_claim_identifier,
            claim_received_date,
            claim_created_date,
            billed_amount,
            allowed_amount,
            paid_amount,
            currency,
            fhir_claim_id,
            source_system,
            patient_id,
            created_at
        FROM public.dispute_claim
        WHERE dispute_id = :dispute_id
        ORDER BY
            claim_received_date DESC NULLS LAST,
            created_at DESC NULLS LAST,
            dispute_claim_id
        LIMIT :limit
        OFFSET :offset
        """
    )

    claim_rows = db.execute(
        claims_statement,
        {
            "dispute_id": dispute_id,
            "limit": limit,
            "offset": offset,
        },
    ).mappings().all()

    items = []

    for claim_row in claim_rows:
        claim_data = dict(claim_row)

        claim_data["lines"] = _get_dispute_claim_lines(
            db=db,
            dispute_id=dispute_id,
            dispute_claim_id=claim_data["dispute_claim_id"],
        )

        items.append(
            DisputeClaimResponse.model_validate(claim_data)
        )

    return DisputeClaimListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


# ============================================================
# GET 4: RETRIEVE ONE CLAIM ASSOCIATED WITH A DISPUTE
# ============================================================

@router.get(
    "/disputes/{dispute_id}/claims/{dispute_claim_id}",
    response_model=DisputeClaimResponse,
    summary="Get a specific claim associated with a dispute",
    description=(
        "Returns one canonical claim belonging to the specified dispute, "
        "including its service line items. Raw FHIR source data is not exposed."
    ),
    responses={
        200: {"description": "Dispute claim returned successfully."},
        404: {"description": "Dispute claim not found for this dispute."},
    },
)
def get_dispute_claim(
    dispute_id: UUID,
    dispute_claim_id: UUID,
    db: Session = Depends(get_db),
):
    claim_statement = text(
        """
        SELECT
            dispute_claim_id,
            dispute_id,
            claim_number,
            claim_type,
            claim_status,
            patient_reference,
            payer_claim_identifier,
            claim_received_date,
            claim_created_date,
            billed_amount,
            allowed_amount,
            paid_amount,
            currency,
            fhir_claim_id,
            source_system,
            patient_id,
            created_at
        FROM public.dispute_claim
        WHERE dispute_id = :dispute_id
          AND dispute_claim_id = :dispute_claim_id
        """
    )

    claim_row = db.execute(
        claim_statement,
        {
            "dispute_id": dispute_id,
            "dispute_claim_id": dispute_claim_id,
        },
    ).mappings().first()

    if claim_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dispute claim not found for this dispute.",
        )

    claim_data = dict(claim_row)

    claim_data["lines"] = _get_dispute_claim_lines(
        db=db,
        dispute_id=dispute_id,
        dispute_claim_id=dispute_claim_id,
    )

    return DisputeClaimResponse.model_validate(claim_data)
