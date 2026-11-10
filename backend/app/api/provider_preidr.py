
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    status,
)
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db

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

from backend.app.modules.provider_preidr.services.claim_normalizer import (
    normalize_fhir_claim,
)

from backend.app.modules.provider_preidr.services.reference_directory import (
    build_reference_directory,
)

from backend.app.modules.provider_preidr.services.claim_intake_service import (
    process_claim_intake,
)

from backend.app.modules.provider_preidr.services.dispute_claim_intake_service import (
    process_existing_dispute_claim,
)


router = APIRouter(
    prefix="/api/v1/provider-preidr",
    tags=["A01 - Claim Intake & Validation"],
)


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
def intake_claim(
    request: ClaimIntakeRequest,
    db: Session = Depends(get_db),
):
    payload = request.claim.model_dump(
        by_alias=True,
        mode="json",
    )

    normalized_claim = normalize_fhir_claim(
        payload=payload,
        source_system=request.source_system,
    )

    reference_directory = build_reference_directory(
        db=db,
        claim=normalized_claim,
    )

    result = process_claim_intake(
        db=db,
        payload=payload,
        source_system=request.source_system,
        reference_directory=reference_directory,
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
        "alignment, detects potential duplicates, and persists the claim "
        "and its service lines only when validation permits."
    ),
    responses={
        200: {
            "description": (
                "Claim intake outcome. Check the response status field "
                "for PERSISTED, VALIDATION_FAILED, REFERENCE_FAILED, "
                "DUPLICATE_REVIEW, or DISPUTE_INVALID."
            )
        },
        422: {"description": "Invalid FHIR Claim request."},
    },
)
def intake_claim_for_dispute(
    dispute_id: UUID,
    request: ClaimIntakeRequest,
    db: Session = Depends(get_db),
):
    payload = request.claim.model_dump(
        by_alias=True,
        mode="json",
    )

    normalized_claim = normalize_fhir_claim(
        payload=payload,
        source_system=request.source_system,
    )

    reference_directory = build_reference_directory(
        db=db,
        claim=normalized_claim,
    )

    result = process_existing_dispute_claim(
        db=db,
        dispute_id=dispute_id,
        payload=payload,
        source_system=request.source_system,
        reference_directory=reference_directory,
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
