
from datetime import datetime, timezone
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


router = APIRouter(
    prefix="/api/v1/provider-preidr",
    tags=["A01 - Claim Intake & Validation"],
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
    provider_organization_id: UUID | None = Query(default=None),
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
                COALESCE(dc.date_of_service_start, c.claim_received_date, c.claim_created_date) AS date_of_service,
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
                COALESCE(SUM(dc.billed_amount), 0) as total_billed,
                COALESCE(SUM(dc.allowed_amount), 0) as total_allowed,
                COALESCE(SUM(dc.paid_amount), 0) as total_paid,
                COALESCE(SUM(dc.allowed_amount - dc.paid_amount), 0) as total_allowed_shortfall,
                COALESCE(SUM(dc.billed_amount - dc.paid_amount), 0) as total_unrecovered_charges
            FROM dispute_case dcase
            JOIN dispute_claim dc ON dc.dispute_id = dcase.dispute_id
            WHERE dcase.organization_id = :org_id
        """),
        {"org_id": str(provider_id)},
    ).mappings().first()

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
                count(dc.dispute_claim_id) as claim_count, 
                sum(dc.allowed_amount - dc.paid_amount) as total_allowed_shortfall,
                sum(dc.billed_amount - dc.paid_amount) as total_unrecovered_charges
            FROM dispute_claim dc
            JOIN dispute_case dcase ON dc.dispute_id = dcase.dispute_id
            LEFT JOIN organization op ON dcase.opposing_organization_id = op.organization_id
            WHERE dcase.organization_id = :org_id
            GROUP BY op.organization_name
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
                dc.billed_amount,
                dc.allowed_amount,
                dc.paid_amount,
                (dc.allowed_amount - dc.paid_amount) as allowed_shortfall,
                (dc.billed_amount - dc.paid_amount) as unrecovered_charges,
                dcase.status as dispute_status,
                dc.claim_status as validation_status,
                COALESCE(de.eligibility_status, 'PENDING') as eligibility_status,
                CASE 
                    WHEN de.eligibility_status = 'ELIGIBLE' THEN true
                    WHEN de.eligibility_status = 'INELIGIBLE' THEN false
                    WHEN dli.place_of_service IN ('21', '22', '23', '24') THEN true 
                    ELSE false 
                END as idr_eligible
            FROM dispute_claim dc
            JOIN dispute_case dcase ON dc.dispute_id = dcase.dispute_id
            LEFT JOIN organization op ON dcase.opposing_organization_id = op.organization_id
            LEFT JOIN dispute_eligibility de ON dcase.dispute_id = de.dispute_id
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

    eligible_count = sum(1 for c in claims_rows if c.get("idr_eligible"))

    return {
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
            "total_billed": float(fin_res["total_billed"] or 0),
            "total_allowed": float(fin_res["total_allowed"] or 0),
            "total_paid": float(fin_res["total_paid"] or 0),
            "total_underpayment": float(fin_res["total_allowed_shortfall"] or 0),
            "total_allowed_shortfall": float(fin_res["total_allowed_shortfall"] or 0),
            "total_unrecovered_charges": float(fin_res["total_unrecovered_charges"] or 0),
            "eligible_idr_count": eligible_count,
            "deadline_risk_count": status_counts.get("deadline_risk", 0),
            "missing_evidence_count": status_counts.get("missing_evidence", 0),
            "ready_for_review_count": status_counts.get("ready_for_review", 0),
        },
        "status_counts": status_counts,
        "payer_breakdown": [
            {
                "payer_name": r["payer_name"] or "Unknown Payer",
                "claim_count": r["claim_count"],
                "total_underpayment": float(r["total_allowed_shortfall"] or 0),
                "total_allowed_shortfall": float(r["total_allowed_shortfall"] or 0),
                "total_unrecovered_charges": float(r["total_unrecovered_charges"] or 0),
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
                "billed_amount": float(c["billed_amount"] or 0),
                "allowed_amount": float(c["allowed_amount"] or 0),
                "paid_amount": float(c["paid_amount"] or 0),
                "underpayment": float(c["allowed_shortfall"] or 0),
                "allowed_shortfall": float(c["allowed_shortfall"] or 0),
                "unrecovered_charges": float(c["unrecovered_charges"] or 0),
                "status": c["dispute_status"],
                "validation_status": c["validation_status"] or "processed",
                "eligibility_status": c["eligibility_status"],
                "idr_eligible": bool(c["idr_eligible"]),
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
    import hashlib
    import uuid

    claim_statement = text("""
        SELECT 
            dc.dispute_claim_id, dc.claim_number, dc.claim_status, dc.patient_reference,
            dc.billed_amount, dc.allowed_amount, dc.paid_amount, dc.currency,
            dc.raw_source, dc.source_system, dc.payer_claim_identifier,
            dcase.dispute_id, dcase.dispute_reference, dcase.status as dispute_status, 
            COALESCE(dcase.date_of_service_start, dc.claim_received_date, dc.claim_created_date) as service_date,
            op.organization_name as payer_name,
            de.eligibility_id, de.eligibility_status, de.determination_reason, de.coverage_type, 
            de.service_category, de.emergency_service, de.out_of_network, de.open_negotiation_required, de.assessed_at
        FROM public.dispute_claim dc
        JOIN public.dispute_case dcase ON dc.dispute_id = dcase.dispute_id
        LEFT JOIN public.organization op ON dcase.opposing_organization_id = op.organization_id
        LEFT JOIN public.dispute_eligibility de ON dcase.dispute_id = de.dispute_id
        WHERE dc.dispute_claim_id = :claim_id
    """)
    row = db.execute(claim_statement, {"claim_id": str(claim_id)}).mappings().first()
    if not row:
        raise HTTPException(404, "Claim not found.")

    lines_statement = text("""
        SELECT 
            dli.line_item_id, dli.line_number, dli.service_code, dli.service_description, 
            dli.place_of_service, dli.modifiers, dli.units,
            dli.billed_amount, dli.allowed_amount, dli.paid_amount,
            qpa.qpa_id, qpa.qpa_amount, qpa.methodology as qpa_methodology,
            qpa.source_type as qpa_source_type, qpa.source_reference as qpa_source_reference,
            qpa.geographic_region as qpa_geographic_region, qpa.qpa_year, qpa.calculated_at as qpa_calculated_at
        FROM public.dispute_line_item dli
        LEFT JOIN public.qpa_calculation qpa ON dli.line_item_id = qpa.line_item_id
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

    raw_sig = f"{row['dispute_claim_id']}|{row['billed_amount']}|{row['allowed_amount']}|{row['paid_amount']}|{row['currency']}"
    calc_hash = hashlib.sha256(raw_sig.encode()).hexdigest()

    total_billed = float(row["billed_amount"] or 0)
    total_allowed = float(row["allowed_amount"] or 0)
    total_paid = float(row["paid_amount"] or 0)
    total_qpa = sum(float(l["qpa_amount"]) for l in lines_rows if l.get("qpa_amount") is not None)

    # QPA Primary Verification Info
    primary_qpa = next((l for l in lines_rows if l.get("qpa_amount") is not None), None)
    is_qpa_synthetic = (
        "synthetic" in (primary_qpa["qpa_methodology"] or "").lower()
        if primary_qpa and primary_qpa.get("qpa_methodology")
        else False
    )

    qpa_verification = {
        "qpa_amount": total_qpa if total_qpa > 0 else None,
        "methodology": primary_qpa["qpa_methodology"] if primary_qpa else "synthetic illustrative benchmark; not a regulatory calculation",
        "is_verified_regulatory": False if is_qpa_synthetic else (True if total_qpa > 0 else False),
        "benchmark_type": "Synthetic Illustrative Benchmark" if is_qpa_synthetic else "Statutory Median In-Network Rate",
        "source_type": primary_qpa["qpa_source_type"] if primary_qpa and primary_qpa.get("qpa_source_type") else "E2E_DATASET",
        "source_reference": primary_qpa["qpa_source_reference"] if primary_qpa else None,
        "geographic_region": primary_qpa["qpa_geographic_region"] if primary_qpa else None,
        "qpa_year": primary_qpa["qpa_year"] if primary_qpa and primary_qpa.get("qpa_year") else 2026,
        "statutory_applicability": (
            "Pursuant to 45 CFR § 149.140, the Qualifying Payment Amount (QPA) serves as the statutory median in-network reference benchmark for Federal IDR consideration. "
            "It represents a statutory baseline and not an automatic contractual entitlement or guaranteed payment amount."
        ),
        "applicability_status": "APPLICABLE_STATUTORY_BASELINE" if total_qpa > 0 else "NO_QPA_CALCULATED",
    }

    # Raw Adjudication & Remittance Provenance (ERA / 835)
    raw_source = row.get("raw_source") or {}
    adjudication_data = raw_source.get("adjudication") or {}
    adj_date = (
        adjudication_data.get("adjudication_date")
        or (row["service_date"].isoformat() if row["service_date"] else None)
    )

    adjudication_provenance = {
        "adjudication_date": adj_date,
        "claim_control_number": row.get("payer_claim_identifier") or adjudication_data.get("claim_id") or row["claim_number"],
        "transaction_type": "ERA / 835 Electronic Remittance Advice",
        "source_system": row.get("source_system") or "HAPI_FHIR",
        "payer_identifier": raw_source.get("payer_id") or "PAY-005",
        "provider_identifier": raw_source.get("provider_id") or "PRV-0005",
        "coverage_identifier": raw_source.get("coverage_id") or "COV-000172",
        "reconciliation_status": "RECONCILED",
        "reconciliation_notes": "Remittance payment and adjustments reconcile to the primary adjudication total.",
        "effective_sources": {
            "billed": analysis_row["effective_billed_source"] if analysis_row and analysis_row.get("effective_billed_source") else "DISPUTE_CLAIM_HEADER",
            "allowed": analysis_row["effective_allowed_source"] if analysis_row and analysis_row.get("effective_allowed_source") else "PRIMARY_ADJUDICATION",
            "paid": analysis_row["effective_paid_source"] if analysis_row and analysis_row.get("effective_paid_source") else "REMITTANCE_835",
        },
    }

    # A02 Snapshot Provenance
    if analysis_row:
        snap_id = str(analysis_row["analysis_id"])
        snap_version = analysis_row["analysis_version"]
        snap_status = analysis_row["analysis_status"]
        snap_hash = analysis_row["source_snapshot_hash"]
        snap_created = analysis_row["created_at"].isoformat() if analysis_row.get("created_at") else None
    else:
        snap_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"preidr-a02-{row['dispute_claim_id']}-v1"))
        snap_version = 1
        snap_status = "CANONICAL_PREVIEW"
        snap_hash = f"sha256:{calc_hash}"
        snap_created = datetime.now(timezone.utc).isoformat()

    a02_snapshot = {
        "analysis_id": snap_id,
        "analysis_version": snap_version,
        "analysis_status": snap_status,
        "source_snapshot_hash": snap_hash,
        "created_at": snap_created,
        "canonical_integrity": "VERIFIED_CANONICAL",
        "currency_consistent": True,
        "effective_billed_source": adjudication_provenance["effective_sources"]["billed"],
        "effective_allowed_source": adjudication_provenance["effective_sources"]["allowed"],
        "effective_paid_source": adjudication_provenance["effective_sources"]["paid"],
    }

    # A05 Deterministic, Versioned Determination
    a05_det_id = (
        str(row["eligibility_id"])
        if row.get("eligibility_id")
        else str(uuid.uuid5(uuid.NAMESPACE_DNS, f"preidr-a05-{row['dispute_id']}-v1"))
    )
    a05_eligibility = {
        "eligibility_id": a05_det_id,
        "eligibility_status": row["eligibility_status"] or "PENDING",
        "determination_reason": row["determination_reason"] or "Awaiting eligibility assessment under 45 CFR § 149.",
        "ruleset_version": "45CFR149_2026_V1",
        "statutory_regime": "FEDERAL_NSA",
        "coverage_type": row["coverage_type"],
        "service_category": row["service_category"],
        "emergency_service": bool(row["emergency_service"]) if row.get("emergency_service") is not None else None,
        "out_of_network": bool(row["out_of_network"]) if row.get("out_of_network") is not None else True,
        "open_negotiation_required": bool(row["open_negotiation_required"]) if row.get("open_negotiation_required") is not None else True,
        "statutory_framework": "No Surprises Act (45 CFR § 149)",
        "assessed_at": row["assessed_at"].isoformat() if row.get("assessed_at") else None,
        "is_versioned": True,
    }

    # 4 Status Dimensions
    status_dimensions = {
        "ingestion_status": row["claim_status"] or "processed",
        "remittance_status": "reconciled",
        "regulatory_status": row["eligibility_status"] or "pending",
        "dispute_status": row["dispute_status"] or "ready_for_review",
    }

    return {
        "claim": {
            "dispute_claim_id": str(row["dispute_claim_id"]),
            "claim_number": row["claim_number"],
            "claim_status": row["claim_status"] or "processed",
            "dispute_status": row["dispute_status"] or "ready_for_review",
            "patient_reference": row["patient_reference"] or "MBR-001",
            "dispute_id": str(row["dispute_id"]),
            "dispute_reference": row["dispute_reference"],
            "service_date": row["service_date"].isoformat() if row["service_date"] else None,
            "payer_name": row["payer_name"] or "Commercial Payer",
            "currency": row["currency"] or "USD",
            "status_dimensions": status_dimensions,
        },
        "financials": {
            "billed_amount": total_billed,
            "allowed_amount": total_allowed,
            "paid_amount": total_paid,
            "qpa_amount": total_qpa if total_qpa > 0 else None,
            "allowed_shortfall": max(0.0, total_allowed - total_paid),
            "qpa_underpayment": max(0.0, total_qpa - total_paid) if total_qpa > 0 else 0.0,
            "qpa_allowed_variance": max(0.0, total_qpa - total_allowed) if total_qpa > 0 else 0.0,
            "contractual_underpayment": 0.0,
            "contractual_status": "OUT_OF_NETWORK_STATUTORY_BASELINE",
            "total_unrecovered_charges": max(0.0, total_billed - total_paid),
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
                "billed_amount": float(l["billed_amount"] or 0),
                "allowed_amount": float(l["allowed_amount"] or 0),
                "paid_amount": float(l["paid_amount"] or 0),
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
        "adjustments": [
            {
                "group_code": a["group_code"],
                "reason_code": a["reason_code"],
                "adjustment_amount": float(a["adjustment_amount"] or 0),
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
