
from datetime import datetime, timezone
from decimal import Decimal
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

from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_intake_service import (
    process_existing_dispute_claim,
)
from backend.app.core.human_auth import AuthPrincipal, get_current_principal, require_permission
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    organization_membership_allows_claim_approval,
)
from backend.app.modules.provider_preidr.models.organization_membership import (
    organization_role,
    user_organization,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_readiness import (
    load_canonical_a02_readiness,
)


def _authorize_intake_provider(db, principal, claim, directory):
    references = validate_claim_references(claim, directory)
    provider_id = references.provider_organization_id
    if provider_id is None or not organization_membership_allows_claim_approval(
        db, user_id=principal.user_id, provider_organization_id=provider_id,
    ):
        raise HTTPException(404, "Provider claim resource not found.")
    return provider_id


router = APIRouter(
    prefix="/api/v1/provider-preidr",
    tags=["A01 - Claim Intake & Validation"],
)


def _active_provider_ids(principal: AuthPrincipal):
    return select(user_organization.c.organization_id).where(
        user_organization.c.user_id == principal.user_id,
        user_organization.c.is_active.is_(True),
        user_organization.c.organization_type == "PROVIDER",
    )


def _require_dispute_read_access(db: Session, dispute_id: UUID, principal: AuthPrincipal):
    permitted = db.scalar(text("""
        SELECT 1
        FROM public.dispute_case d
        JOIN public.user_organization m ON m.organization_id = d.organization_id
        WHERE d.dispute_id = :dispute_id AND m.user_id = :user_id
          AND m.is_active IS TRUE AND m.organization_type = 'PROVIDER'
        LIMIT 1
    """), {"dispute_id": dispute_id, "user_id": principal.user_id})
    if not permitted:
        raise HTTPException(404, "Dispute not found.")


@router.get("/provider-organizations")
def list_provider_organizations(
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
    db: Session = Depends(get_db),
):
    rows = db.execute(text("""
        SELECT DISTINCT o.organization_id AS id, o.organization_name AS name
        FROM public.organization o
        JOIN public.user_organization m ON m.organization_id = o.organization_id
        WHERE m.user_id = :user_id AND m.is_active IS TRUE
          AND m.organization_type = 'PROVIDER'
        ORDER BY name, id
    """), {"user_id": principal.user_id}).mappings()
    return {"items": [dict(row) for row in rows]}


@router.get(
    "/claims",
    summary="List staged and canonical claims",
    description="Returns claims from both claim intake and dispute claim tables with unified pagination.",
)
def list_all_claims(
    source_type: Literal["STAGED", "CANONICAL"] | None = Query(default=None),
    intake_status: str | None = Query(default=None),
    search: str | None = Query(default=None, min_length=1, max_length=255),
    provider_organization_id: UUID | None = Query(default=None),
    payer_organization_id: UUID | None = Query(default=None),
    exceptions_only: bool = Query(default=False),
    source_id: UUID | None = None,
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
    if provider_organization_id:
        if str(provider_organization_id) not in [str(p) for p in provider_ids]:
            raise HTTPException(403, "You do not have access to this provider organization.")
        filters.append("owner_provider_id = :selected_provider_id")
        params["selected_provider_id"] = str(provider_organization_id)
    if source_type:
        filters.append("source_type = :source_type")
        params["source_type"] = source_type
    if source_id:
        filters.append("source_id = :source_id")
        params["source_id"] = str(source_id)
    if intake_status:
        filters.append("validation_status = :intake_status")
        params["intake_status"] = intake_status
    if exceptions_only:
        filters.append("source_type = 'STAGED' AND validation_status IN ('VALIDATION_FAILED', 'REFERENCE_FAILED', 'DUPLICATE_REVIEW')")
    if payer_organization_id:
        filters.append("payer_organization_id = :payer_organization_id")
        params["payer_organization_id"] = str(payer_organization_id)
    if search:
        filters.append("claim_reference ILIKE :search")
        params["search"] = f"%{search.strip()}%"
    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

    rows_cte = """
        WITH claim_rows AS (
            SELECT
                'STAGED'::text AS source_type,
                ci.provider_organization_id::text AS owner_provider_id,
                ci.payer_organization_id::text AS payer_organization_id,
                ci.intake_id::text AS source_id,
                ci.linked_dispute_id::text AS dispute_id,
                staged_dc.dispute_reference AS dispute_reference,
                ci.source_claim_id AS claim_reference,
                ci.patient_id::text AS patient_ref,
                ci.provider_organization_id::text AS provider_ref,
                ci.payer_organization_id::text AS payer_ref,
                staged_payer.organization_name AS payer_name,
                ci.date_of_service,
                (SELECT count(*) FROM public.claim_intake_line il WHERE il.intake_id = ci.intake_id) AS service_line_count,
                ci.claim_received_date AS received_at,
                ci.billed_amount,
                ci.allowed_amount,
                ci.paid_amount,
                ci.currency,
                ci.intake_status AS validation_status,
                staged_dc.status AS dispute_status,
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
            WHERE NOT EXISTS (
                SELECT 1 FROM public.dispute_claim linked
                JOIN public.dispute_case linked_case ON linked_case.dispute_id = linked.dispute_id
                WHERE linked.dispute_claim_id = ci.linked_dispute_claim_id
                  AND linked_case.organization_id = ci.provider_organization_id
            )

            UNION ALL

            SELECT
                'CANONICAL'::text AS source_type,
                dc.organization_id::text AS owner_provider_id,
                dc.opposing_organization_id::text AS payer_organization_id,
                c.dispute_claim_id::text AS source_id,
                c.dispute_id::text AS dispute_id,
                dc.dispute_reference AS dispute_reference,
                c.claim_number AS claim_reference,
                COALESCE(c.patient_reference, p.external_patient_id, c.patient_id::text) AS patient_ref,
                COALESCE(primary_org.address ->> 'source_record_id', primary_org.organization_id::text) AS provider_ref,
                COALESCE(opposing_org.address ->> 'source_record_id', opposing_org.organization_id::text) AS payer_ref,
                opposing_org.organization_name AS payer_name,
                dc.date_of_service_start AS date_of_service,
                COALESCE(lines.line_count, 0) AS service_line_count,
                NULL::timestamptz AS received_at,
                c.billed_amount,
                c.allowed_amount,
                c.paid_amount,
                c.currency,
                COALESCE(c.claim_status, 'PERSISTED') AS validation_status,
                dc.status AS dispute_status,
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
        item["provider_organization_id"] = item.pop("owner_provider_id")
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


@router.get(
    "/organizations/{provider_id}/dashboard-summary",
    summary="Get hospital/provider organization dashboard summary",
)
def get_organization_dashboard_summary(
    provider_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
    db: Session = Depends(get_db),
):
    """Returns aggregated executive KPIs, status counts, payer distribution and claims for the selected hospital."""
    provider_ids = db.execute(
        select(user_organization.c.organization_id)
        .where(
            user_organization.c.user_id == principal.user_id,
            user_organization.c.is_active.is_(True),
            user_organization.c.organization_type == "PROVIDER",
        )
    ).scalars().all()
    if str(provider_id) not in [str(p) for p in provider_ids]:
        raise HTTPException(403, "You do not have access to this provider organization.")

    org_res = db.execute(
        text("SELECT organization_id, organization_name, organization_type, tax_id, npi, contact_email, address FROM organization WHERE organization_id = :org_id"),
        {"org_id": str(provider_id)},
    ).mappings().first()
    if not org_res:
        raise HTTPException(404, "Organization not found.")

    fin_res = db.execute(
        text("""
            SELECT 
                COUNT(dc.dispute_claim_id) as total_claims,
                SUM(dc.billed_amount) as total_billed,
                SUM(dc.allowed_amount) as total_allowed,
                SUM(dc.paid_amount) as total_paid,
                SUM(dc.allowed_amount - dc.paid_amount) as total_allowed_shortfall,
                SUM(dc.billed_amount - dc.paid_amount) as total_unrecovered_charges,
                COUNT(dc.allowed_amount - dc.paid_amount) as comparable_claims,
                COUNT(DISTINCT dc.currency) as currency_count,
                COUNT(*) FILTER (WHERE dc.currency IS NULL) as unknown_currency_claims,
                MIN(dc.currency) as currency
            FROM dispute_case dcase
            JOIN dispute_claim dc ON dc.dispute_id = dcase.dispute_id
            WHERE dcase.organization_id = :org_id
        """),
        {"org_id": str(provider_id)},
    ).mappings().first()

    currency_totals = db.execute(text("""
        SELECT dc.currency, COUNT(*) AS claim_count,
               COUNT(dc.allowed_amount - dc.paid_amount) AS comparable_claims,
               SUM(dc.billed_amount) AS billed,
               SUM(dc.allowed_amount) AS allowed,
               SUM(dc.paid_amount) AS payer_paid,
               SUM(dc.allowed_amount - dc.paid_amount) AS allowed_shortfall
        FROM public.dispute_claim dc
        JOIN public.dispute_case d ON d.dispute_id = dc.dispute_id
        WHERE d.organization_id = :org_id
        GROUP BY dc.currency
        ORDER BY dc.currency
    """), {"org_id": provider_id}).mappings().all()
    single_currency = fin_res["currency_count"] == 1 and not fin_res["unknown_currency_claims"]
    deadline_coverage = _critical_deadline_coverage(db, provider_id)

    status_rows = db.execute(
        text("""
            SELECT dcase.status, count(*) as count
            FROM dispute_case dcase
            JOIN dispute_claim dc ON dc.dispute_id = dcase.dispute_id
            WHERE dcase.organization_id = :org_id
            GROUP BY dcase.status
        """),
        {"org_id": str(provider_id)},
    ).mappings().all()
    status_counts = {r["status"]: r["count"] for r in status_rows}

    payer_rows = db.execute(
        text("""
            SELECT 
                op.organization_name as payer_name, 
                dc.currency,
                count(dc.dispute_claim_id) as claim_count, 
                sum(dc.allowed_amount - dc.paid_amount) as total_allowed_shortfall,
                sum(dc.billed_amount - dc.paid_amount) as total_unrecovered_charges
            FROM dispute_claim dc
            JOIN dispute_case dcase ON dc.dispute_id = dcase.dispute_id
            LEFT JOIN organization op ON dcase.opposing_organization_id = op.organization_id
            WHERE dcase.organization_id = :org_id
            GROUP BY op.organization_id, op.organization_name, dc.currency
            ORDER BY total_allowed_shortfall DESC
        """),
        {"org_id": str(provider_id)},
    ).mappings().all()

    claims_rows = db.execute(
        text("""
            SELECT 
                dc.dispute_claim_id,
                dc.claim_number,
                dcase.dispute_id,
                dcase.dispute_reference,
                op.organization_name as payer_name,
                dcase.date_of_service_start as service_date,
                dli.service_code as cpt_code,
                dli.place_of_service,
                dc.currency,
                dc.billed_amount,
                dc.allowed_amount,
                dc.paid_amount,
                (dc.allowed_amount - dc.paid_amount) as allowed_shortfall,
                (dc.billed_amount - dc.paid_amount) as unrecovered_charges,
                dcase.status as dispute_status,
                dc.claim_status as validation_status
            FROM dispute_claim dc
            JOIN dispute_case dcase ON dc.dispute_id = dcase.dispute_id
            LEFT JOIN organization op ON dcase.opposing_organization_id = op.organization_id
            LEFT JOIN dispute_line_item dli ON dc.dispute_claim_id = dli.dispute_claim_id
            WHERE dcase.organization_id = :org_id
            ORDER BY allowed_shortfall DESC
        """),
        {"org_id": str(provider_id)},
    ).mappings().all()

    all_orgs = db.execute(
        text("""
            SELECT o.organization_id, o.organization_name 
            FROM organization o
            JOIN user_organization uo ON o.organization_id = uo.organization_id
            WHERE uo.user_id = :user_id AND uo.is_active = true AND uo.organization_type = 'PROVIDER'
            ORDER BY o.organization_name
        """),
        {"user_id": str(principal.user_id)},
    ).mappings().all()

    determinations = _latest_a05_determinations(db, provider_id, {c["dispute_claim_id"] for c in claims_rows})
    eligible_count = sum(item["status"] == "ELIGIBLE" for item in determinations.values())
    inventory_rows = db.execute(text("""
        WITH inventory AS (
            SELECT 'STAGED' AS source, ci.intake_status AS status, ci.currency,
                   ci.billed_amount,
                   to_char(ci.claim_received_date AT TIME ZONE 'UTC', 'YYYY-MM') AS month,
                   ci.payer_organization_id AS payer_id
            FROM public.claim_intake ci
            WHERE ci.provider_organization_id = :org_id
              AND NOT EXISTS (
                  SELECT 1 FROM public.dispute_claim linked
                  JOIN public.dispute_case d ON d.dispute_id = linked.dispute_id
                  WHERE linked.dispute_claim_id = ci.linked_dispute_claim_id
                    AND d.organization_id = ci.provider_organization_id
              )
            UNION ALL
            SELECT 'CANONICAL', NULL, NULL, NULL, NULL, d.opposing_organization_id
            FROM public.dispute_claim c
            JOIN public.dispute_case d ON d.dispute_id = c.dispute_id
            WHERE d.organization_id = :org_id
        )
        SELECT source, status, currency, month, payer_id, o.organization_name AS payer_name,
               count(*) AS claim_count, sum(billed_amount) AS billed_amount,
               GROUPING(source, status, currency, month, payer_id) AS grouping_key
        FROM inventory
        LEFT JOIN public.organization o ON o.organization_id = inventory.payer_id
        GROUP BY GROUPING SETS ((source), (source, status), (source, currency),
                                (source, month), (payer_id, o.organization_name))
        ORDER BY month, status, currency, payer_name
    """), {"org_id": str(provider_id)}).mappings().all()
    source_counts = {
        row["source"]: row["claim_count"] for row in inventory_rows if row["grouping_key"] == 15
    }
    staged_rows = [row for row in inventory_rows if row["source"] == "STAGED"]

    from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
        accepted_canonical_remittance_claim_ids,
    )

    registered_claim_ids = db.execute(text("""
        SELECT DISTINCT ON (source_system, source_claim_id) canonical_claim_id
        FROM public.canonical_claim
        WHERE provider_organization_id = :provider_id
        ORDER BY source_system, source_claim_id, registration_version DESC, canonical_claim_id
    """), {"provider_id": provider_id}).scalars().all()
    ready_claim_ids = accepted_canonical_remittance_claim_ids(
        db, registered_claim_ids, source_type="CANONICAL_CLAIM",
    )
    first_completed_analyses = None
    if "analysis:view" in principal.permissions:
        first_completed_analyses = []
        if registered_claim_ids:
            completion_rows = db.execute(text("""
                SELECT canonical_claim_id, MIN(created_at) AS completed_at
                FROM public.canonical_claim_analysis
                WHERE canonical_claim_id = ANY(:claim_ids)
                  AND result->>'analysis_status' = 'COMPLETED'
                GROUP BY canonical_claim_id
                HAVING MIN(created_at) >= now() - interval '15 days'
            """), {"claim_ids": registered_claim_ids}).mappings().all()
            first_completed_analyses = [
                {"claim_id": str(row["canonical_claim_id"]), "completed_at": row["completed_at"].isoformat()}
                for row in completion_rows
            ]

    potential_underpayment_by_currency = []
    from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
        organization_membership_allows_a03,
    )

    can_view_payer_underpayment = (
        "underpayment:view" in principal.permissions
        and organization_membership_allows_a03(
            db, user_id=principal.user_id, provider_organization_id=provider_id,
            action="underpayment:view",
        )
    )
    potential_underpayment_by_payer = [] if can_view_payer_underpayment else None
    unverified_underpayment_claim_ids: list[str] = []
    if registered_claim_ids:
        up_rows = db.execute(text("""
            SELECT ua.currency,
                   SUM(ua.total_potential_underpayment) AS amount,
                   COUNT(DISTINCT cca.canonical_claim_id) AS claim_count
            FROM public.underpayment_assessment ua
            JOIN public.canonical_claim_analysis cca
              ON cca.analysis_id = ua.canonical_analysis_id
            WHERE ua.provider_organization_id = :org_id
              AND ua.is_latest = TRUE
              AND ua.assessment_status = 'COMPLETED'
              AND ua.currency IS NOT NULL
              AND ua.total_potential_underpayment IS NOT NULL
              AND cca.canonical_claim_id = ANY(:claim_ids)
            GROUP BY ua.currency
            ORDER BY ua.currency
        """), {"org_id": str(provider_id), "claim_ids": list(registered_claim_ids)}).mappings().all()
        potential_underpayment_by_currency = [
            {
                "currency": row["currency"],
                "amount": str(row["amount"]),
                "claim_count": int(row["claim_count"]),
            }
            for row in up_rows
        ]
    if registered_claim_ids and can_view_payer_underpayment:
        payer_underpayment_rows = db.execute(text("""
            WITH latest_analysis AS (
                SELECT DISTINCT ON (canonical_claim_id) canonical_claim_id, analysis_id
                FROM public.canonical_claim_analysis
                WHERE canonical_claim_id = ANY(:claim_ids)
                ORDER BY canonical_claim_id, analysis_version DESC
            )
            SELECT ci.payer_organization_id AS payer_id,
                   payer.organization_name AS payer_name,
                   COALESCE(ua.currency, 'USD') AS currency,
                   COALESCE(SUM(ua.total_potential_underpayment), 0) AS amount,
                   array_agg(DISTINCT cc.canonical_claim_id) AS claim_ids
            FROM public.canonical_claim cc
            JOIN public.claim_intake ci ON ci.intake_id = cc.intake_id
              AND ci.provider_organization_id = cc.provider_organization_id
            JOIN public.organization payer ON payer.organization_id = ci.payer_organization_id
            LEFT JOIN latest_analysis a ON a.canonical_claim_id = cc.canonical_claim_id
            LEFT JOIN public.underpayment_assessment ua
              ON ua.canonical_analysis_id = a.analysis_id
             AND ua.provider_organization_id = :org_id
             AND ua.is_latest = TRUE
             AND ua.assessment_status = 'COMPLETED'
             AND ua.currency IS NOT NULL
             AND ua.total_potential_underpayment IS NOT NULL
            WHERE cc.canonical_claim_id = ANY(:claim_ids)
              AND cc.provider_organization_id = :org_id
            GROUP BY ci.payer_organization_id, payer.organization_name, COALESCE(ua.currency, 'USD')
            ORDER BY currency, amount DESC, payer.organization_name, ci.payer_organization_id
        """), {"org_id": provider_id, "claim_ids": registered_claim_ids}).mappings().all()
        potential_underpayment_by_payer = [
            {
                "payer_id": str(row["payer_id"]),
                "payer_name": row["payer_name"],
                "currency": row["currency"],
                "amount": str(row["amount"]),
                "claim_ids": [str(claim_id) for claim_id in row["claim_ids"]],
            }
            for row in payer_underpayment_rows
        ]
    if registered_claim_ids:
        unverified_underpayment_claim_ids = [
            str(cid)
            for cid in db.execute(text("""
                SELECT DISTINCT cca.canonical_claim_id
                FROM public.underpayment_assessment ua
                JOIN public.canonical_claim_analysis cca
                  ON cca.analysis_id = ua.canonical_analysis_id
                WHERE ua.provider_organization_id = :org_id
                  AND ua.is_latest = TRUE
                  AND ua.assessment_status <> 'COMPLETED'
                  AND cca.canonical_claim_id = ANY(:claim_ids)
            """), {"org_id": str(provider_id), "claim_ids": list(registered_claim_ids)}).scalars().all()
        ]

    handoff_rows = db.execute(text("""
        SELECT DISTINCT ON (p.package_id) p.draft
        FROM public.idr_packages p
        JOIN public.idr_package_signoffs s
          ON s.organization_id = p.organization_id
         AND s.package_id = p.package_id
         AND s.version = p.version
        LEFT JOIN public.idr_package_handoffs h
          ON h.organization_id = p.organization_id
         AND h.package_id = p.package_id
         AND h.version = p.version
        WHERE p.organization_id = :org_id
          AND h.package_id IS NULL
        ORDER BY p.package_id, p.version DESC
    """), {"org_id": str(provider_id)}).scalars().all()
    ready_for_handoff_claim_ids: list[str] = []
    seen_handoff: set[str] = set()
    for draft in handoff_rows:
        manifest = (draft or {}).get("manifest") or {}
        batch_claims = manifest.get("batch_claims") or []
        cids = [
            (item.get("reference") or {}).get("claim_id")
            for item in batch_claims
            if (item.get("reference") or {}).get("claim_id")
        ] or ([manifest.get("claim_id")] if manifest.get("claim_id") else [])
        for cid in cids:
            cid_str = str(cid)
            if cid_str not in seen_handoff:
                seen_handoff.add(cid_str)
                ready_for_handoff_claim_ids.append(cid_str)

    return {
        "first_completed_analyses": first_completed_analyses,
        "registered_claim_summary": {
            "total": len(registered_claim_ids),
            "with_accepted_remittance": len(ready_claim_ids),
        },
        "potential_underpayment_by_currency": potential_underpayment_by_currency,
        "potential_underpayment_by_payer": potential_underpayment_by_payer,
        "unverified_underpayment_claim_ids": unverified_underpayment_claim_ids,
        "ready_for_handoff_claim_ids": ready_for_handoff_claim_ids,
        "claim_inventory": {
            "total": sum(source_counts.values()),
            "staged": source_counts.get("STAGED", 0),
            "canonical": source_counts.get("CANONICAL", 0),
            "staged_billed": [
                {"currency": row["currency"], "amount": str(row["billed_amount"])}
                for row in staged_rows
                if row["grouping_key"] == 11 and row["billed_amount"] is not None
            ],
            "staged_status_counts": {
                row["status"] or "Not reported": row["claim_count"]
                for row in staged_rows if row["grouping_key"] == 7
            },
            "monthly_intake": [
                {"month": row["month"], "count": row["claim_count"]}
                for row in staged_rows if row["grouping_key"] == 13 and row["month"] is not None
            ],
            "payers": [
                {"id": row["payer_id"], "name": row["payer_name"], "count": row["claim_count"]}
                for row in inventory_rows if row["grouping_key"] == 30
            ],
        },
        "organization": {
            "organization_id": str(org_res["organization_id"]),
            "organization_name": org_res["organization_name"],
            "organization_type": org_res["organization_type"],
            "tax_id": org_res["tax_id"],
            "npi": org_res["npi"],
            "contact_email": org_res["contact_email"],
            "address": org_res["address"],
        },
        "metrics": {
            "total_claims": fin_res["total_claims"] or 0,
            "total_billed": _reported_amount(fin_res["total_billed"]) if single_currency else None,
            "total_allowed": _reported_amount(fin_res["total_allowed"]) if single_currency else None,
            "total_paid": _reported_amount(fin_res["total_paid"]) if single_currency else None,
            "total_allowed_shortfall": _reported_amount(fin_res["total_allowed_shortfall"]) if single_currency else None,
            "total_unrecovered_charges": _reported_amount(fin_res["total_unrecovered_charges"]) if single_currency else None,
            "currency": fin_res["currency"] if single_currency else None,
            "comparable_claims": fin_res["comparable_claims"],
            "missing_comparison_claims": fin_res["total_claims"] - fin_res["comparable_claims"],
            "currency_totals": [
                {
                    **{key: row[key] for key in ("currency", "claim_count", "comparable_claims")},
                    "missing_comparison_claims": row["claim_count"] - row["comparable_claims"],
                    **{key: str(row[key]) if row[key] is not None and row["currency"] else None
                       for key in ("billed", "allowed", "payer_paid", "allowed_shortfall")},
                }
                for row in currency_totals
            ],
            "eligible_idr_count": eligible_count,
            "deadline_risk_count": deadline_coverage["critical_count"] if deadline_coverage else None,
            "deadline_coverage": deadline_coverage,
            "missing_evidence_count": status_counts.get("missing_evidence", 0),
            "ready_for_review_count": status_counts.get("ready_for_review", 0),
        },
        "status_counts": status_counts,
        "payer_breakdown": [
            {
                "payer_name": r["payer_name"] or "Unknown Payer",
                "claim_count": r["claim_count"],
                "total_allowed_shortfall": _reported_amount(r["total_allowed_shortfall"]) if r["currency"] else None,
                "currency": r["currency"],
                "total_unrecovered_charges": _reported_amount(r["total_unrecovered_charges"]) if r["currency"] else None,
            }
            for r in payer_rows
        ],
        "claims": [
            {
                "dispute_claim_id": str(c["dispute_claim_id"]),
                "claim_number": c["claim_number"],
                "dispute_id": str(c["dispute_id"]) if c["dispute_id"] else None,
                "dispute_reference": c["dispute_reference"],
                "payer_name": c["payer_name"] or "Unknown Payer",
                "service_date": c["service_date"].isoformat() if c["service_date"] else None,
                "cpt_code": c["cpt_code"],
                "place_of_service": c["place_of_service"],
                "currency": c["currency"],
                "billed_amount": _reported_amount(c["billed_amount"]),
                "allowed_amount": _reported_amount(c["allowed_amount"]),
                "paid_amount": _reported_amount(c["paid_amount"]),
                "allowed_shortfall": _reported_amount(c["allowed_shortfall"]),
                "unrecovered_charges": _reported_amount(c["unrecovered_charges"]),
                "status": c["dispute_status"],
                "validation_status": c["validation_status"] or "processed",
                "eligibility_status": determinations.get(c["dispute_claim_id"], {}).get("status", "PENDING"),
                "idr_eligible": determinations.get(c["dispute_claim_id"], {}).get("status") == "ELIGIBLE",
            }
            for c in claims_rows
        ],
        "available_organizations": [
            {
                "organization_id": str(o["organization_id"]),
                "organization_name": o["organization_name"],
            }
            for o in all_orgs
        ],
    }


def _norm_token(val) -> str | None:
    if not isinstance(val, str):
        return None
    stripped = val.strip().casefold()
    return stripped or None


def _norm_modifiers(mods) -> tuple[str, ...]:
    if not mods:
        return ()
    return tuple(tok for tok in (_norm_token(m) for m in mods) if tok is not None)


def _to_decimal_or_none(val) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _adj_line_code_and_modifiers(ln: dict) -> tuple[str | None, tuple[str, ...]]:
    svc_id = ln.get("service_identifier") if isinstance(ln.get("service_identifier"), dict) else {}
    code = _norm_token(svc_id.get("procedure_code") or ln.get("service_code") or ln.get("procedure_code"))
    mods = _norm_modifiers(svc_id.get("modifiers") if svc_id.get("modifiers") is not None else ln.get("modifiers"))
    return code, mods


def _adj_line_identifiers(ln: dict) -> set[str]:
    ids: set[str] = set()
    for key in ("target_line_id", "line_item_id", "intake_line_id", "source_line_identifier", "line_control_number"):
        val = ln.get(key)
        if val is not None and str(val).strip():
            ids.add(str(val).strip())
    for ref in ln.get("references") or ():
        if isinstance(ref, dict) and ref.get("value") is not None and str(ref.get("value")).strip():
            ids.add(str(ref["value"]).strip())
    return ids


def _match_remittance_service_lines(
    raw_lines: list[dict],
    adj_lines: list[dict],
    service_line_matches: list[dict] | None = None,
) -> list[dict | None]:
    """Match each claim service line to at most one remittance service line using
    explicit match decisions, line identifiers, or CPT/modifiers/attributes — never
    blindly by array position.
    """
    adj_by_svc_id = {
        str(ln["service_line_adjudication_id"]): idx
        for idx, ln in enumerate(adj_lines)
        if ln.get("service_line_adjudication_id")
    }
    match_by_target_id = {
        str(m["target_line_id"]): str(m["service_line_adjudication_id"])
        for m in (service_line_matches or [])
        if isinstance(m, dict) and m.get("target_line_id") and m.get("service_line_adjudication_id")
    }

    used_adj_indices: set[int] = set()
    matched: list[dict | None] = [None] * len(raw_lines)

    # Pass 1: Explicit persisted match decision or exact line identifier / non-conflicting line_number
    for r_idx, l in enumerate(raw_lines):
        line_num = l.get("line_number") or (r_idx + 1)
        claim_line_ids = {
            str(l[k]).strip()
            for k in ("intake_line_id", "line_item_id", "source_line_identifier", "line_control_number")
            if l.get(k) is not None and str(l[k]).strip()
        }
        claim_code = _norm_token(l.get("service_code"))

        chosen_idx: int | None = None
        for cid in claim_line_ids:
            svc_adj_id = match_by_target_id.get(cid)
            if svc_adj_id and svc_adj_id in adj_by_svc_id:
                cand = adj_by_svc_id[svc_adj_id]
                if cand not in used_adj_indices:
                    chosen_idx = cand
                    break

        if chosen_idx is None and claim_line_ids:
            for a_idx, ln in enumerate(adj_lines):
                if a_idx in used_adj_indices:
                    continue
                if claim_line_ids & _adj_line_identifiers(ln):
                    adj_code, _ = _adj_line_code_and_modifiers(ln)
                    if not (claim_code and adj_code and claim_code != adj_code):
                        chosen_idx = a_idx
                        break

        if chosen_idx is None:
            for a_idx, ln in enumerate(adj_lines):
                if a_idx in used_adj_indices:
                    continue
                if ln.get("line_number") is not None and ln.get("line_number") == line_num:
                    adj_code, _ = _adj_line_code_and_modifiers(ln)
                    if not (claim_code and adj_code and claim_code != adj_code):
                        chosen_idx = a_idx
                        break

        if chosen_idx is not None:
            used_adj_indices.add(chosen_idx)
            matched[r_idx] = adj_lines[chosen_idx]

    # Pass 2: Match remaining lines by CPT + modifiers + corroborating attributes (billed/charge, units)
    for r_idx, l in enumerate(raw_lines):
        if matched[r_idx] is not None:
            continue
        claim_code = _norm_token(l.get("service_code"))
        if not claim_code:
            continue
        claim_mods = _norm_modifiers(l.get("modifiers"))
        claim_charge = _to_decimal_or_none(
            l.get("source_net_amount") if l.get("source_net_amount") is not None else l.get("billed_amount")
        )
        claim_units = _to_decimal_or_none(l.get("units"))

        candidates: list[tuple[int, int]] = []
        for a_idx, ln in enumerate(adj_lines):
            if a_idx in used_adj_indices:
                continue
            adj_code, adj_mods = _adj_line_code_and_modifiers(ln)
            if adj_code != claim_code:
                continue
            if claim_mods and adj_mods and claim_mods != adj_mods:
                continue

            score = 0
            if claim_mods and adj_mods and claim_mods == adj_mods:
                score += 4
            adj_charge_raw = ln.get("line_charge_amount")
            adj_charge = _to_decimal_or_none(
                adj_charge_raw.get("amount") if isinstance(adj_charge_raw, dict) else adj_charge_raw
            )
            if claim_charge is not None and adj_charge is not None:
                if claim_charge == adj_charge:
                    score += 2
                else:
                    score -= 1
            adj_units = _to_decimal_or_none(
                ln.get("service_units") if ln.get("service_units") is not None else ln.get("units")
            )
            if claim_units is not None and adj_units is not None:
                if claim_units == adj_units:
                    score += 1
                else:
                    score -= 1
            candidates.append((score, -a_idx))

        if candidates:
            candidates.sort(reverse=True)
            best_idx = -candidates[0][1]
            used_adj_indices.add(best_idx)
            matched[r_idx] = adj_lines[best_idx]

    return matched


def _latest_a05_determinations(db, provider_id, claim_ids):
    if not claim_ids or not db.scalar(text("SELECT to_regclass('public.idr_eligibility_determinations')")):
        return {}
    rows = db.execute(text("""
        SELECT DISTINCT ON (claim_id) claim_id, determination_id, status, statutory_regime,
               rule_version, created_at, unresolved_facts, eligibility_rationale, exclusion_reasons,
               missing_evidence_required, coverage_type, service_type, evaluated_facts
        FROM public.idr_eligibility_determinations
        WHERE provider_organization_id = :provider_id AND claim_id = ANY(CAST(:claim_ids AS uuid[]))
        ORDER BY claim_id, created_at DESC, determination_id DESC
    """), {"provider_id": provider_id, "claim_ids": list(claim_ids)}).mappings().all()
    return {row["claim_id"]: row for row in rows}


def _workspace_eligibility(determination=None):
    row = determination or {}
    facts = row.get("evaluated_facts") or {}
    network = facts.get("network_status")
    if network == "OUT_OF_NETWORK":
        out_of_network = True
    elif network == "IN_NETWORK":
        out_of_network = False
    else:
        out_of_network = None
    reasons = row.get("eligibility_rationale") or row.get("exclusion_reasons") or []
    return {
        "eligibility_id": str(row["determination_id"]) if row else None,
        "eligibility_status": row.get("status", "PENDING"),
        "determination_reason": " ".join(reasons) if reasons else "Awaiting a recorded A05 determination.",
        "ruleset_version": row.get("rule_version"),
        "statutory_regime": row.get("statutory_regime"),
        "coverage_type": row.get("coverage_type"),
        "service_category": row.get("service_type"),
        "emergency_service": facts.get("emergency_service"),
        "out_of_network": out_of_network,
        "open_negotiation_required": None,
        "statutory_framework": row.get("statutory_regime"),
        "assessed_at": row["created_at"].isoformat() if row else None,
        "unresolved_facts": row.get("unresolved_facts") or [],
        "missing_evidence_required": row.get("missing_evidence_required") or [],
        "is_versioned": bool(row),
    }


def _critical_deadline_coverage(db, provider_id):
    if not db.scalar(text("""
        SELECT to_regclass('public.a06_deadline_assessment') IS NOT NULL
           AND to_regclass('public.a06_deadline_event') IS NOT NULL
    """)):
        return None
    return dict(db.execute(text("""
        WITH inventory AS (
            SELECT DISTINCT ON (cc.source_system, cc.source_claim_id)
                   cc.canonical_claim_id,
                   COALESCE(cc.normalized_claim->'selected_business_identifier'->>'value', cc.source_claim_id) AS claim_label,
                   intake.linked_dispute_id
            FROM public.canonical_claim cc
            LEFT JOIN public.claim_intake intake ON intake.intake_id = cc.intake_id
              AND intake.provider_organization_id = cc.provider_organization_id
            WHERE cc.provider_organization_id = :provider_id
            ORDER BY cc.source_system, cc.source_claim_id, cc.registration_version DESC, cc.canonical_claim_id
        ), latest AS (
            SELECT DISTINCT ON (a.canonical_claim_id)
                   a.canonical_claim_id, inventory.claim_label, a.created_at, a.result
            FROM public.a06_deadline_assessment a
            JOIN inventory USING (canonical_claim_id)
            WHERE a.inputs->>'dispute_id' IS NOT DISTINCT FROM CAST(inventory.linked_dispute_id AS text)
            ORDER BY a.canonical_claim_id, a.created_at DESC, a.assessment_id DESC
        ), freshness AS (
            SELECT *, result->>'as_of_date' IS DISTINCT FROM
                to_char(now() AT TIME ZONE 'America/New_York', 'YYYY-MM-DD')
                OR EXISTS (
              SELECT 1 FROM public.a06_deadline_event newer
              WHERE newer.canonical_claim_id = latest.canonical_claim_id
                AND newer.created_at > latest.created_at
                ) AS stale
            FROM latest
        ), usable AS (
            SELECT * FROM freshness
            WHERE NOT stale AND result->>'assessment_status' = 'CALCULATED'
              AND EXISTS (
              SELECT 1 FROM jsonb_array_elements(result->'milestones') milestone
              JOIN public.a06_deadline_event event
                ON event.event_id::text = milestone->'trigger_evidence'->>'event_id'
               AND event.canonical_claim_id = freshness.canonical_claim_id
              WHERE milestone->>'milestone_name' = result->>'next_deadline_name'
                AND milestone->>'due_date' = result->>'next_deadline_date'
                AND milestone->>'is_projected' = 'false'
              )
        )
        SELECT CASE WHEN COUNT(*) > 0 THEN
                   COUNT(*) FILTER (WHERE result->>'overall_urgency' = 'CRITICAL') END AS critical_count,
               COUNT(*) AS assessed_count,
               COUNT(*) FILTER (
                   WHERE CAST(result->>'business_days_to_next_deadline' AS integer) BETWEEN 0 AND 7
               ) AS approaching_count,
               COALESCE(jsonb_agg(jsonb_build_object(
                   'claim_id', canonical_claim_id,
                   'claim_label', claim_label,
                   'name', result->>'next_deadline_name',
                   'date', result->>'next_deadline_date',
                   'business_days_remaining', result->'business_days_to_next_deadline'
               ) ORDER BY result->>'next_deadline_date', canonical_claim_id), '[]'::jsonb) AS deadlines,
               (SELECT COUNT(*) FROM freshness WHERE stale) AS stale_count,
               (SELECT COUNT(*) FROM inventory) - COUNT(*)
                 - (SELECT COUNT(*) FROM freshness WHERE stale) AS unavailable_count
        FROM usable
    """), {"provider_id": provider_id}).mappings().one())


def _reported_amount(value):
    return float(value) if value is not None else None


def _reported_difference(reference, paid):
    return float(max(Decimal(0), Decimal(str(reference)) - Decimal(str(paid)))) if reference is not None and paid is not None else None


def _accepted_adjudication_facts(db, claim_id, source_type, *, snapshot=None):
    from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import accepted_remittance_snapshot

    if snapshot is None:
        snapshot = (
            accepted_remittance_snapshot(db, source_id=claim_id, source_type=source_type)
            if db.scalar(text("SELECT to_regclass('public.provider_preidr_remittance_adjudication')"))
            else {}
        )
    active = snapshot.get("active_adjudications") or []
    status = "UNVERIFIED"
    patient_amount = None
    adjustments = []
    if len(active) == 1:
        item = active[0]
        reconciliation = [record.get("status") for record in item.get("reconciliations", [])]
        if reconciliation and all(result == "BALANCED" for result in reconciliation):
            status = "RECONCILED"
        evidence = (item.get("adjudication") or {}).get("evidence") or {}
        amount = evidence.get("patient_responsibility_amount")
        if isinstance(amount, dict):
            patient_amount = _reported_amount(amount.get("amount"))
        for line in [evidence, *evidence.get("service_lines", [])]:
            remark_codes = [
                remark.get("code") if isinstance(remark, dict) else remark
                for remark in line.get("rarcs", [])
            ]
            for adjustment in line.get("adjustments", []):
                money = adjustment.get("amount") or {}
                adjustments.append({
                    "group_code": adjustment.get("group_code"),
                    "reason_code": adjustment.get("carc"),
                    "adjustment_amount": _reported_amount(money.get("amount")),
                    "currency": money.get("currency"),
                    "rarcs": [code for code in remark_codes if isinstance(code, str) and code],
                    "service_line_adjudication_id": line.get("service_line_adjudication_id"),
                    "procedure_code": (line.get("service_identifier") or {}).get("procedure_code"),
                })
    return {"status": status, "patient_responsibility_amount": patient_amount,
            "has_evidence": bool(active), "adjustments": adjustments,
            "payment_date": (active[0].get("transaction") or {}).get("payment_date") if len(active) == 1 else None}


def _canonical_claim_workspace_detail(db: Session, *, claim_id: UUID, viewer_id: UUID) -> dict:
    """Return workspace detail for a standalone CanonicalClaim (not yet linked to a dispute_claim)."""
    from backend.app.modules.provider_preidr.models import CanonicalClaim, CanonicalClaimAnalysis
    from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
        accepted_remittance_snapshot,
    )

    canonical_row = db.execute(
        text("""
            SELECT cc.canonical_claim_id, cc.intake_id, cc.provider_organization_id,
                   cc.source_system, cc.source_claim_id, cc.normalized_claim,
                   cc.registration_version, cc.registered_at,
                   payer.organization_name AS payer_name
            FROM public.canonical_claim cc
            LEFT JOIN public.organization payer
              ON payer.organization_id = NULLIF(cc.normalized_claim->>'payer_organization_id', '')::uuid
            WHERE cc.canonical_claim_id = :claim_id
              AND EXISTS (
                  SELECT 1 FROM public.user_organization membership
                  WHERE membership.organization_id = cc.provider_organization_id
                    AND membership.user_id = :viewer_id
                    AND membership.organization_type = 'PROVIDER'
                    AND membership.is_active
              )
        """),
        {"claim_id": str(claim_id), "viewer_id": str(viewer_id)},
    ).mappings().first()
    if not canonical_row:
        raise HTTPException(404, "Claim not found.")

    norm = canonical_row["normalized_claim"] or {}
    raw_lines = norm.get("lines") or []
    remittance = accepted_remittance_snapshot(
        db,
        source_type="CANONICAL_CLAIM",
        source_id=canonical_row["canonical_claim_id"],
    )
    remittance_facts = _accepted_adjudication_facts(db, claim_id, "CANONICAL_CLAIM", snapshot=remittance)
    active_adjs = remittance.get("active_adjudications") or []
    latest_item = active_adjs[-1] if active_adjs else None
    has_remittance = latest_item is not None

    # Support both real accepted_remittance_snapshot shape (item["adjudication"]["evidence"]) and flat dicts
    adj_evidence = (
        latest_item.get("adjudication", {}).get("evidence")
        if latest_item and isinstance(latest_item.get("adjudication"), dict)
        else latest_item
    ) if latest_item else None
    tx_info = latest_item.get("transaction", {}) if latest_item and isinstance(latest_item.get("transaction"), dict) else {}

    def _money_val(val):
        if isinstance(val, dict):
            return val.get("amount")
        return val

    adj_allowed = _money_val(adj_evidence.get("payer_reported_allowed_amount")) if adj_evidence else None
    if adj_allowed is None and adj_evidence:
        adj_allowed = adj_evidence.get("allowed_amount")
    adj_paid = _money_val(adj_evidence.get("payer_paid_amount")) if adj_evidence else None
    if adj_paid is None and adj_evidence:
        adj_paid = adj_evidence.get("paid_amount")
    adj_date = adj_evidence.get("adjudication_date") if adj_evidence else None
    adj_control = adj_evidence.get("payer_claim_control_number") if adj_evidence else None

    # Map line-level remittance amounts by explicit match, line identifier, or CPT/modifiers/attributes
    adj_lines = adj_evidence.get("service_lines") or [] if adj_evidence else []
    svc_matches = (
        latest_item.get("matching", {}).get("service_line_matches")
        if latest_item and isinstance(latest_item.get("matching"), dict)
        else None
    )
    matched_adj_lines = _match_remittance_service_lines(raw_lines, adj_lines, svc_matches)

    analysis_row = db.scalar(
        select(CanonicalClaimAnalysis)
        .where(CanonicalClaimAnalysis.canonical_claim_id == canonical_row["canonical_claim_id"])
        .order_by(CanonicalClaimAnalysis.analysis_version.desc())
        .limit(1)
    )
    analysis_result = analysis_row.result if analysis_row and isinstance(analysis_row.result, dict) else {}
    analysis_fin = analysis_result.get("financial") or {}

    total_billed = float(
        analysis_fin.get("billed_amount_effective")
        if analysis_fin.get("billed_amount_effective") is not None
        else (norm.get("billed_amount") or 0)
    )
    total_allowed = (
        float(analysis_fin["allowed_amount_effective"])
        if analysis_fin.get("allowed_amount_effective") is not None
        else (float(adj_allowed) if adj_allowed is not None else None)
    )
    total_paid = (
        float(analysis_fin["paid_amount_effective"])
        if analysis_fin.get("paid_amount_effective") is not None
        else (float(adj_paid) if adj_paid is not None else None)
    )

    lines_payload = []
    for idx, l in enumerate(raw_lines, start=1):
        line_num = l.get("line_number") or idx
        adj_ln = matched_adj_lines[idx - 1]
        ln_allowed = _money_val(adj_ln.get("payer_reported_allowed_amount")) if adj_ln else None
        if ln_allowed is None and adj_ln:
            ln_allowed = adj_ln.get("allowed_amount")
        ln_paid = _money_val(adj_ln.get("payer_paid_amount")) if adj_ln else None
        if ln_paid is None and adj_ln:
            ln_paid = adj_ln.get("paid_amount")
        lines_payload.append({
            "line_item_id": str(l.get("intake_line_id") or l.get("line_item_id") or f"{canonical_row['canonical_claim_id']}-L{line_num}"),
            "line_number": line_num,
            "service_code": l.get("service_code") or "",
            "service_description": l.get("service_description"),
            "place_of_service": l.get("place_of_service"),
            "modifiers": l.get("modifiers") or [],
            "units": float(l.get("units") or 1),
            "billed_amount": float(l.get("source_net_amount") if l.get("source_net_amount") is not None else (l.get("billed_amount") or 0)),
            "allowed_amount": float(ln_allowed) if ln_allowed is not None else None,
            "paid_amount": float(ln_paid) if ln_paid is not None else None,
            "qpa_amount": None,
            "qpa_methodology": None,
            "qpa_source_type": None,
            "qpa_source_reference": None,
        })

    a05 = _workspace_eligibility(_latest_a05_determinations(
        db, canonical_row["provider_organization_id"], [claim_id],
    ).get(claim_id))
    status_dimensions = {
        "ingestion_status": "APPROVED",
        "remittance_status": remittance_facts["status"],
        "regulatory_status": a05["eligibility_status"],
        "dispute_status": "CANONICAL_REGISTERED",
    }

    adjudication_provenance = {
        "adjudication_date": adj_date,
        "remittance_payment_date": tx_info.get("payment_date"),
        "claim_control_number": adj_control or "Not reported",
        "transaction_type": "ERA / 835 Electronic Remittance Advice" if has_remittance else "No accepted remittance",
        "source_system": canonical_row["source_system"] or "FHIR_R4",
        "payer_identifier": str(norm.get("payer_organization_id") or ""),
        "provider_identifier": str(canonical_row["provider_organization_id"]),
        "coverage_identifier": "",
        "reconciliation_status": remittance_facts["status"],
        "reconciliation_notes": (
            "Accepted active payer remittance persisted and bound to canonical claim."
            if has_remittance
            else "No accepted payer remittance persisted for this canonical claim yet."
        ),
        "effective_sources": {
            "billed": "CANONICAL_CLAIM",
            "allowed": "REMITTANCE_835" if total_allowed is not None else "NOT_REPORTED",
            "paid": "REMITTANCE_835" if total_paid is not None else "NOT_REPORTED",
        },
    }

    a02_snapshot = {
        "analysis_id": str(analysis_row.analysis_id) if analysis_row else None,
        "analysis_kind": "CANONICAL_CLAIM",
        "analysis_version": analysis_row.analysis_version if analysis_row else 0,
        "analysis_status": analysis_result.get("analysis_status", "COMPLETED") if analysis_row else "NOT_ANALYZED",
        "source_snapshot_hash": analysis_result.get("source_snapshot_hash") if analysis_row else "",
        "created_at": analysis_row.created_at.isoformat() if analysis_row and analysis_row.created_at else None,
        "canonical_integrity": "PERSISTED" if analysis_row else "NOT_ANALYZED",
        "currency_consistent": bool(analysis_result.get("consistency", {}).get("currency_consistent", True)) if analysis_row else True,
        "effective_billed_source": adjudication_provenance["effective_sources"]["billed"],
        "effective_allowed_source": adjudication_provenance["effective_sources"]["allowed"],
        "effective_paid_source": adjudication_provenance["effective_sources"]["paid"],
    }

    return {
        "claim": {
            "dispute_claim_id": str(canonical_row["canonical_claim_id"]),
            "claim_number": canonical_row["source_claim_id"],
            "claim_status": "APPROVED",
            "dispute_status": "CANONICAL_REGISTERED",
            "patient_reference": norm.get("patient_reference") or str(norm.get("patient_id") or ""),
            "dispute_id": "",
            "dispute_reference": "CANONICAL",
            "service_date": norm.get("date_of_service"),
            "coverage_type": norm.get("coverage_type"),
            "network_status": norm.get("network_status"),
            "place_of_service": norm.get("place_of_service"),
            "payer_name": canonical_row["payer_name"] or "Canonical Payer",
            "currency": norm.get("currency") or "USD",
            "status_dimensions": status_dimensions,
        },
        "financials": {
            "billed_amount": total_billed,
            "allowed_amount": total_allowed,
            "paid_amount": total_paid,
            "patient_responsibility_amount": remittance_facts["patient_responsibility_amount"],
            "qpa_amount": None,
            "allowed_shortfall": max(0.0, total_allowed - total_paid) if (total_allowed is not None and total_paid is not None) else 0.0,
            "qpa_underpayment": 0.0,
            "qpa_allowed_variance": 0.0,
            "contractual_underpayment": 0.0,
            "contractual_status": "NO_CONTRACTUAL_BENCHMARK",
            "total_unrecovered_charges": _reported_difference(total_billed, total_paid),
            "unrecovered_charges_notice": "Chargemaster billed charges represent provider standard list prices and do not constitute a contractual entitlement or statutory proof of underpayment under 45 CFR § 149.",
        },
        "lines": lines_payload,
        "qpa_verification": {
            "qpa_amount": None,
            "methodology": "No QPA calculated for standalone canonical claim.",
            "is_verified_regulatory": False,
            "benchmark_type": "Not Calculated",
            "source_type": "CANONICAL_CLAIM",
            "source_reference": None,
            "geographic_region": None,
            "qpa_year": 2026,
            "statutory_applicability": "QPA statutory evaluation has not been run.",
            "applicability_status": "NO_QPA_CALCULATED",
        },
        "adjudication_provenance": adjudication_provenance,
        "a02_snapshot": a02_snapshot,
        "a05_eligibility": a05,
        "status_dimensions": status_dimensions,
        "adjustments": remittance_facts["adjustments"],
    }


@router.get(
    "/claims/{claim_id}/workspace-detail",
    summary="Get complete workspace detail for a claim",
)
def get_claim_workspace_detail(
    claim_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
    db: Session = Depends(get_db),
):
    """Returns granular claim line items, QPA benchmarks, A02 snapshot provenance, and persisted A05 eligibility."""

    claim_statement = text("""
        SELECT 
            dc.dispute_claim_id, dc.claim_number, dc.claim_status, dc.patient_reference,
            dc.billed_amount, dc.allowed_amount, dc.paid_amount, dc.currency,
            dc.raw_source, dc.source_system, dc.payer_claim_identifier,
            dcase.dispute_id, dcase.dispute_reference, dcase.status as dispute_status, dcase.organization_id,
            dcase.date_of_service_start as service_date,
            op.organization_name as payer_name
        FROM public.dispute_claim dc
        JOIN public.dispute_case dcase ON dc.dispute_id = dcase.dispute_id
        LEFT JOIN public.organization op ON dcase.opposing_organization_id = op.organization_id
        WHERE dc.dispute_claim_id = :claim_id
          AND EXISTS (
              SELECT 1 FROM public.user_organization membership
              WHERE membership.organization_id = dcase.organization_id
                AND membership.user_id = :viewer_id
                AND membership.organization_type = 'PROVIDER'
                AND membership.is_active
          )
    """)
    row = db.execute(claim_statement, {
        "claim_id": str(claim_id), "viewer_id": str(principal.user_id),
    }).mappings().first()
    if not row:
        return _canonical_claim_workspace_detail(db, claim_id=claim_id, viewer_id=principal.user_id)

    lines_statement = text("""
        SELECT 
            dli.line_item_id, dli.line_number, dli.service_code, dli.service_description, 
            dli.place_of_service, dli.modifiers, dli.units,
            dli.billed_amount, dli.allowed_amount, dli.paid_amount,
            qpa.qpa_id, qpa.qpa_amount, qpa.methodology as qpa_methodology,
            qpa.source_type as qpa_source_type, qpa.source_reference as qpa_source_reference,
            qpa.geographic_region as qpa_geographic_region, qpa.qpa_year, qpa.calculated_at as qpa_calculated_at
        FROM public.dispute_line_item dli
        LEFT JOIN LATERAL (
            SELECT candidate.* FROM (
                SELECT q.*, count(*) OVER () AS candidate_count
                FROM public.qpa_calculation q WHERE q.line_item_id = dli.line_item_id
            ) candidate WHERE candidate_count = 1
        ) qpa ON true
        WHERE dli.dispute_claim_id = :claim_id
        ORDER BY dli.line_number
    """)
    lines_rows = db.execute(lines_statement, {"claim_id": str(claim_id)}).mappings().all()

    adj_statement = text("""
        SELECT group_code, reason_code, adjustment_amount
        FROM public.claim_adjustment
        WHERE dispute_claim_id = :claim_id
    """)
    adj_rows = db.execute(adj_statement, {"claim_id": str(claim_id)}).mappings().all()

    analysis_statement = text("""
        SELECT analysis_id, analysis_version, analysis_status, source_snapshot_hash, created_at,
               effective_billed_source, effective_allowed_source, effective_paid_source
        FROM public.claim_analysis
        WHERE dispute_claim_id = :claim_id
        ORDER BY analysis_version DESC
        LIMIT 1
    """)
    analysis_row = db.execute(analysis_statement, {"claim_id": str(claim_id)}).mappings().first()

    total_billed = _reported_amount(row["billed_amount"])
    total_allowed = _reported_amount(row["allowed_amount"])
    total_paid = _reported_amount(row["paid_amount"])
    # A claim aggregate is meaningful only when each submitted line has a single reported QPA.
    line_ids = {line["line_item_id"] for line in lines_rows}
    total_qpa = (
        float(sum(line["qpa_amount"] for line in lines_rows))
        if lines_rows and len(line_ids) == len(lines_rows) and all(line["qpa_amount"] is not None for line in lines_rows)
        else None
    )
    primary_qpa = lines_rows[0] if len(lines_rows) == 1 and total_qpa is not None else {}
    qpa_verification = {
        "qpa_amount": total_qpa,
        "methodology": primary_qpa.get("qpa_methodology"),
        "is_verified_regulatory": False,
        "benchmark_type": "Recorded QPA reference",
        "source_type": primary_qpa.get("qpa_source_type"),
        "source_reference": primary_qpa.get("qpa_source_reference"),
        "geographic_region": primary_qpa.get("qpa_geographic_region"),
        "qpa_year": primary_qpa.get("qpa_year"),
        "statutory_applicability": "Applicability requires source verification.",
        "applicability_status": "UNVERIFIED" if total_qpa is not None else "CLAIM_LEVEL_QPA_UNAVAILABLE",
    }

    remittance_facts = _accepted_adjudication_facts(db, claim_id, "CANONICAL")
    adjudication_provenance = {
        "adjudication_date": ((row.get("raw_source") or {}).get("adjudication") or {}).get("adjudication_date"),
        "remittance_payment_date": remittance_facts["payment_date"],
        "claim_control_number": row.get("payer_claim_identifier"),
        "transaction_type": "ERA / 835 Electronic Remittance Advice" if remittance_facts["has_evidence"] else None,
        "source_system": row.get("source_system"),
        "reconciliation_status": remittance_facts["status"],
        "reconciliation_notes": None,
        "effective_sources": {
            "billed": analysis_row.get("effective_billed_source") if analysis_row else None,
            "allowed": analysis_row.get("effective_allowed_source") if analysis_row else None,
            "paid": analysis_row.get("effective_paid_source") if analysis_row else None,
        },
    }
    a02_snapshot = {
        "analysis_id": str(analysis_row["analysis_id"]) if analysis_row else None,
        "analysis_kind": "CANONICAL",
        "analysis_version": analysis_row["analysis_version"] if analysis_row else None,
        "analysis_status": analysis_row["analysis_status"] if analysis_row else "NOT_ANALYZED",
        "source_snapshot_hash": analysis_row["source_snapshot_hash"] if analysis_row else None,
        "created_at": analysis_row["created_at"].isoformat() if analysis_row and analysis_row["created_at"] else None,
        "canonical_integrity": "PERSISTED" if analysis_row else "NOT_ANALYZED",
        "currency_consistent": None,
        "effective_billed_source": adjudication_provenance["effective_sources"]["billed"],
        "effective_allowed_source": adjudication_provenance["effective_sources"]["allowed"],
        "effective_paid_source": adjudication_provenance["effective_sources"]["paid"],
    }

    a05_eligibility = _workspace_eligibility(_latest_a05_determinations(
        db, row["organization_id"], [claim_id],
    ).get(claim_id))

    # 4 Status Dimensions
    status_dimensions = {
        "ingestion_status": row["claim_status"] or "processed",
        "remittance_status": remittance_facts["status"].lower(),
        "regulatory_status": a05_eligibility["eligibility_status"],
        "dispute_status": row["dispute_status"] or "ready_for_review",
    }

    return {
        "claim": {
            "dispute_claim_id": str(row["dispute_claim_id"]),
            "claim_number": row["claim_number"],
            "claim_status": row["claim_status"] or "processed",
            "dispute_status": row["dispute_status"] or "ready_for_review",
            "patient_reference": row["patient_reference"],
            "dispute_id": str(row["dispute_id"]),
            "dispute_reference": row["dispute_reference"],
            "service_date": row["service_date"].isoformat() if row["service_date"] else None,
            "payer_name": row["payer_name"],
            "currency": row["currency"] or "USD",
            "status_dimensions": status_dimensions,
        },
        "financials": {
            "billed_amount": total_billed,
            "allowed_amount": total_allowed,
            "paid_amount": total_paid,
            "patient_responsibility_amount": remittance_facts["patient_responsibility_amount"],
            "qpa_amount": total_qpa,
            "allowed_shortfall": _reported_difference(total_allowed, total_paid),
            "qpa_underpayment": _reported_difference(total_qpa, total_paid),
            "qpa_allowed_variance": _reported_difference(total_qpa, total_allowed),
            "contractual_underpayment": None,
            "contractual_status": "NO_VERIFIED_CONTRACTUAL_ASSESSMENT",
            "total_unrecovered_charges": _reported_difference(total_billed, total_paid),
            "unrecovered_charges_notice": "Chargemaster billed charges represent provider standard list prices and do not constitute a contractual entitlement or statutory proof of underpayment under 45 CFR § 149.",
        },
        "lines": [
            {
                "line_item_id": str(l["line_item_id"]),
                "line_number": l["line_number"],
                "service_code": l["service_code"],
                "service_description": l["service_description"],
                "place_of_service": l["place_of_service"],
                "modifiers": l["modifiers"] or [],
                "units": float(l["units"] or 1),
                "billed_amount": _reported_amount(l["billed_amount"]),
                "allowed_amount": _reported_amount(l["allowed_amount"]),
                "paid_amount": _reported_amount(l["paid_amount"]),
                "qpa_amount": float(l["qpa_amount"]) if l["qpa_amount"] is not None else None,
                "qpa_methodology": l["qpa_methodology"],
                "qpa_source_type": l["qpa_source_type"],
                "qpa_source_reference": l["qpa_source_reference"],
            }
            for l in lines_rows
        ],
        "qpa_verification": qpa_verification,
        "adjudication_provenance": adjudication_provenance,
        "a02_snapshot": a02_snapshot,
        "a05_eligibility": a05_eligibility,
        "status_dimensions": status_dimensions,
        "adjustments": remittance_facts["adjustments"] if remittance_facts["has_evidence"] else [
            {
                "group_code": a["group_code"],
                "reason_code": a["reason_code"],
                "adjustment_amount": _reported_amount(a["adjustment_amount"]),
            }
            for a in adj_rows
        ],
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
    principal: AuthPrincipal = Depends(require_permission("claim:import")),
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
    provider_id = _authorize_intake_provider(db, principal, normalized_claim, reference_directory)
    from backend.app.modules.provider_preidr.api.canonical_storage import require_storage
    from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
    from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service

    require_storage(db)
    intake = canonical_claim_service.import_external_claim(
        db, provider_id=provider_id, user_id=principal.user_id, payload=payload,
        source_system=request.source_system, original_body=original_body, request=http_request, strict_r4=False,
    )
    validation = intake.validation_result or {}
    canonical_id = db.scalar(select(CanonicalClaim.canonical_claim_id).where(
        CanonicalClaim.intake_id == intake.intake_id, CanonicalClaim.provider_organization_id == provider_id,
    )) if intake.intake_status == "APPROVED" else None

    return ClaimIntakeProcessingResponse(
        intake=ClaimIntakeDetailResponse.model_validate(intake),
        normalized_claim=NormalizedClaimResponse.model_validate(
            validation.get("normalized_claim") or normalized_claim.model_dump(exclude={"raw_source"})
        ),
        business_validation=validation["business_validation"],
        reference_validation=validation["reference_validation"],
        duplicate_detection=intake.duplicate_result,
        canonical_claim_id=canonical_id,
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
        "for registration and analysis."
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
    principal: AuthPrincipal = Depends(require_permission("claim:import")),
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
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
):
    filters = [ClaimIntake.provider_organization_id.in_(_active_provider_ids(principal))]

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
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
):
    statement = (
        select(ClaimIntake)
        .options(
            selectinload(ClaimIntake.lines)
        )
        .where(
            ClaimIntake.intake_id == intake_id,
            ClaimIntake.provider_organization_id.in_(_active_provider_ids(principal)),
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
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
):
    _require_dispute_read_access(db, dispute_id, principal)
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
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
):
    _require_dispute_read_access(db, dispute_id, principal)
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
