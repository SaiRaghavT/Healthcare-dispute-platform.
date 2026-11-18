from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
    NormalizedClaimLine,
)
from datetime import date, datetime


def _as_dict(value: Any) -> dict:
    """Convert a JSONB value into a dictionary."""
    if isinstance(value, dict):
        return value

    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}

    return {}

def _as_date(value):
    """Convert database datetime values to date for Pydantic schemas."""
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.date()

    return value

def _extract_reference(raw_source: dict, field: str) -> str | None:
    """Read a FHIR reference from the original Claim resource."""
    value = raw_source.get(field)

    if isinstance(value, dict):
        reference = value.get("reference")
        return str(reference).strip() if reference else None

    if isinstance(value, str):
        return value.strip() or None

    return None


def _format_reference(
    resource_type: str,
    raw_reference: str | None,
    fallback_id: str | None,
) -> str | None:
    """
    Prefer the original FHIR reference.

    If it is unavailable, construct a relative reference from the
    external identifier stored in the database.
    """
    if raw_reference:
        return raw_reference.strip()

    if fallback_id:
        return f"{resource_type}/{fallback_id}"

    return None


def _canonical_claim_lines(
    db: Session,
) -> dict[str, list[NormalizedClaimLine]]:
    """Load canonical dispute claim lines, grouped by dispute_claim_id."""
    rows = db.execute(
        text("""
            SELECT
                dispute_claim_id,
                line_number,
                service_code_system,
                service_code,
                service_description,
                service_date,
                units,
                currency
            FROM public.dispute_line_item
            ORDER BY dispute_claim_id, line_number
        """)
    ).mappings().all()

    grouped: dict[str, list[NormalizedClaimLine]] = defaultdict(list)

    for row in rows:
        claim_id = str(row["dispute_claim_id"])

        grouped[claim_id].append(
            NormalizedClaimLine(
                line_number=row["line_number"],
                service_code_system=row["service_code_system"],
                service_code=row["service_code"],
                service_description=row["service_description"],
                service_date=row["service_date"],
                units=row["units"],
                source_net_amount=None,
                currency=row["currency"],
            )
        )

    return grouped


def _staged_claim_lines(
    db: Session,
) -> dict[str, list[NormalizedClaimLine]]:
    """Load pre-dispute staging lines, grouped by intake_id."""
    rows = db.execute(
        text("""
            SELECT
                intake_id,
                line_number,
                service_code_system,
                service_code,
                description,
                service_date,
                units,
                source_net_amount,
                currency
            FROM public.claim_intake_line
            ORDER BY intake_id, line_number
        """)
    ).mappings().all()

    grouped: dict[str, list[NormalizedClaimLine]] = defaultdict(list)

    for row in rows:
        intake_id = str(row["intake_id"])

        grouped[intake_id].append(
            NormalizedClaimLine(
                line_number=row["line_number"],
                service_code_system=row["service_code_system"],
                service_code=row["service_code"],
                service_description=row["description"],
                service_date=row["service_date"],
                units=row["units"],
                source_net_amount=row["source_net_amount"],
                currency=row["currency"],
            )
        )

    return grouped


def _load_canonical_claims(
    db: Session,
    lines_by_claim: dict[str, list[NormalizedClaimLine]],
) -> list[NormalizedClaim]:
    """Load canonical claims and reconstruct their FHIR-style references."""
    rows = db.execute(
        text("""
            SELECT
                c.dispute_claim_id,
                c.claim_number,
                c.source_system,
                c.claim_type,
                c.claim_status,
                c.claim_created_date,
                c.claim_received_date,
                c.patient_reference,
                c.billed_amount,
                c.allowed_amount,
                c.paid_amount,
                c.currency,
                c.raw_source,

                p.external_patient_id,

                primary_org.address ->> 'source_record_id'
                    AS provider_external_id,

                opposing_org.address ->> 'source_record_id'
                    AS payer_external_id

            FROM public.dispute_claim c

            JOIN public.dispute_case dc
                ON dc.dispute_id = c.dispute_id

            LEFT JOIN public.patient p
                ON p.patient_id = c.patient_id

            LEFT JOIN public.organization primary_org
                ON primary_org.organization_id = dc.organization_id

            LEFT JOIN public.organization opposing_org
                ON opposing_org.organization_id = dc.opposing_organization_id

            ORDER BY c.created_at
        """)
    ).mappings().all()

    claims: list[NormalizedClaim] = []

    for row in rows:
        claim_id = str(row["dispute_claim_id"])
        raw_source = _as_dict(row["raw_source"])

        patient_reference = _format_reference(
            "Patient",
            _extract_reference(raw_source, "patient"),
            row["patient_reference"] or row["external_patient_id"],
        )

        provider_reference = _format_reference(
            "Organization",
            _extract_reference(raw_source, "provider"),
            row["provider_external_id"],
        )

        payer_reference = _format_reference(
            "Organization",
            _extract_reference(raw_source, "insurer"),
            row["payer_external_id"],
        )

        claims.append(
            NormalizedClaim(
                source_system=row["source_system"],
                source_claim_id=row["claim_number"],
                claim_type=row["claim_type"],
                claim_status=row["claim_status"],
                claim_created_date=row["claim_created_date"],
                patient_reference=patient_reference,
                provider_reference=provider_reference,
                payer_reference=payer_reference,
                claim_received_date=_as_date(row["claim_received_date"]),
                date_of_service=None,
                billed_amount=row["billed_amount"],
                allowed_amount=row["allowed_amount"],
                paid_amount=row["paid_amount"],
                currency=row["currency"],
                lines=lines_by_claim.get(claim_id, []),
                raw_source=raw_source,
            )
        )

    return claims


def _load_staged_claims(
    db: Session,
    lines_by_intake: dict[str, list[NormalizedClaimLine]],
    *,
    exclude_intake_id: str | None = None,
) -> list[NormalizedClaim]:
    """
    Load unlinked pre-dispute claims.

    Linked staging records are excluded because their canonical claim
    is already available through dispute_claim.
    """
    rows = db.execute(
        text("""
            SELECT
                ci.intake_id,
                ci.source_system,
                ci.source_claim_id,
                ci.claim_type,
                ci.claim_status,
                ci.claim_created_date,
                ci.claim_received_date,
                ci.date_of_service,
                ci.billed_amount,
                ci.allowed_amount,
                ci.paid_amount,
                ci.currency,
                ci.raw_source,

                p.external_patient_id,

                provider_org.address ->> 'source_record_id'
                    AS provider_external_id,

                payer_org.address ->> 'source_record_id'
                    AS payer_external_id

            FROM public.claim_intake ci

            LEFT JOIN public.patient p
                ON p.patient_id = ci.patient_id

            LEFT JOIN public.organization provider_org
                ON provider_org.organization_id = ci.provider_organization_id

            LEFT JOIN public.organization payer_org
                ON payer_org.organization_id = ci.payer_organization_id

            WHERE ci.linked_dispute_claim_id IS NULL
              AND ci.intake_status <> 'RETURNED_FOR_CORRECTION'
              AND (:exclude_intake_id IS NULL OR ci.intake_id::text <> :exclude_intake_id)

            ORDER BY ci.created_at
        """),
        {"exclude_intake_id": exclude_intake_id},
    ).mappings().all()

    claims: list[NormalizedClaim] = []

    for row in rows:
        intake_id = str(row["intake_id"])
        raw_source = _as_dict(row["raw_source"])

        patient_reference = _format_reference(
            "Patient",
            _extract_reference(raw_source, "patient"),
            row["external_patient_id"],
        )

        provider_reference = _format_reference(
            "Organization",
            _extract_reference(raw_source, "provider"),
            row["provider_external_id"],
        )

        payer_reference = _format_reference(
            "Organization",
            _extract_reference(raw_source, "insurer"),
            row["payer_external_id"],
        )

        claims.append(
            NormalizedClaim(
                source_system=row["source_system"],
                source_claim_id=row["source_claim_id"],
                claim_type=row["claim_type"],
                claim_status=row["claim_status"],
                claim_created_date=_as_date(row["claim_created_date"]),
                patient_reference=patient_reference,
                provider_reference=provider_reference,
                payer_reference=payer_reference,
                claim_received_date=_as_date(row["claim_received_date"]),
                date_of_service=_as_date(row["date_of_service"]),
                billed_amount=row["billed_amount"],
                allowed_amount=row["allowed_amount"],
                paid_amount=row["paid_amount"],
                currency=row["currency"],
                lines=lines_by_intake.get(intake_id, []),
                raw_source=raw_source,
            )
        )

    return claims


def load_existing_claims(
    db: Session, *, exclude_staged_intake_id: str | None = None
) -> list[NormalizedClaim]:
    """
    Retrieve existing claims from both persistence paths.

    Sources:
      1. Canonical dispute_claim + dispute_line_item.
      2. Unlinked claim_intake + claim_intake_line.

    The returned objects use the same NormalizedClaim contract as
    incoming claims, so they can be passed directly to the existing
    duplicate detector.
    """
    canonical_lines = _canonical_claim_lines(db)
    staged_lines = _staged_claim_lines(db)

    canonical_claims = _load_canonical_claims(db, canonical_lines)
    staged_claims = _load_staged_claims(
        db, staged_lines, exclude_intake_id=exclude_staged_intake_id
    )

    return canonical_claims + staged_claims
