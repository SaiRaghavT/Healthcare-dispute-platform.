
from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None

    return value if isinstance(value, Decimal) else Decimal(str(value))


def validate_provider_dispute(
    db: Session,
    dispute_id: UUID,
    references: Any,
) -> dict:
    """
    Confirm that the target dispute is provider-side and that the
    resolved claim organizations match the dispute organizations.
    """
    dispute = db.execute(
        text("""
            SELECT
                dispute_id,
                workflow_side,
                organization_type,
                organization_id,
                opposing_organization_id
            FROM public.dispute_case
            WHERE dispute_id = :dispute_id
            FOR UPDATE
        """),
        {"dispute_id": dispute_id},
    ).mappings().one_or_none()

    if dispute is None:
        raise ValueError("Target dispute does not exist.")

    if (
        dispute["workflow_side"] != "PROVIDER"
        or dispute["organization_type"] != "PROVIDER"
    ):
        raise ValueError("Target dispute is not a provider-side dispute.")

    if references.provider_organization_id != dispute["organization_id"]:
        raise ValueError(
            "Incoming claim provider does not match the dispute provider."
        )

    expected_payer = dispute["opposing_organization_id"]
    incoming_payer = references.payer_organization_id

    if expected_payer is not None and incoming_payer != expected_payer:
        raise ValueError(
            "Incoming claim payer does not match the dispute's opposing payer."
        )

    return dict(dispute)


def persist_dispute_claim(
    db: Session,
    dispute_id: UUID,
    claim: NormalizedClaim,
    references: Any,
) -> UUID:
    """
    Persist a normalized claim directly into an existing provider dispute.

    The caller owns the transaction. This function does not commit.
    """
    if not claim.raw_source:
        raise ValueError("Normalized claim must contain raw_source.")

    if not claim.source_system or not claim.source_claim_id:
        raise ValueError("Source system and source claim ID are required.")

    if not claim.lines:
        raise ValueError("A claim must contain at least one service line.")

    validate_provider_dispute(db, dispute_id, references)

    patient_id = references.patient_id

    claim_id = db.execute(
        text("""
            INSERT INTO public.dispute_claim (
                dispute_id,
                claim_number,
                claim_type,
                claim_status,
                patient_reference,
                claim_received_date,
                claim_created_date,
                billed_amount,
                allowed_amount,
                paid_amount,
                currency,
                source_system,
                raw_source,
                patient_id
            )
            VALUES (
                :dispute_id,
                :claim_number,
                :claim_type,
                :claim_status,
                :patient_reference,
                :claim_received_date,
                :claim_created_date,
                :billed_amount,
                :allowed_amount,
                :paid_amount,
                :currency,
                :source_system,
                CAST(:raw_source AS jsonb),
                :patient_id
            )
            RETURNING dispute_claim_id
        """),
        {
            "dispute_id": dispute_id,
            "claim_number": claim.source_claim_id,
            "claim_type": claim.claim_type,
            "claim_status": claim.claim_status,
            "patient_reference": claim.patient_reference,
            "claim_received_date": claim.claim_received_date,
            "claim_created_date": claim.claim_created_date,
            "billed_amount": _to_decimal(claim.billed_amount),
            "allowed_amount": _to_decimal(claim.allowed_amount),
            "paid_amount": _to_decimal(claim.paid_amount),
            "currency": claim.currency,
            "source_system": claim.source_system,
            "raw_source": lossless_json(claim.raw_source),
            "patient_id": patient_id,
        },
    ).scalar_one()

    for line in claim.lines:
        db.execute(
            text("""
                INSERT INTO public.dispute_line_item (
                    dispute_claim_id,
                    dispute_id,
                    line_number,
                    service_code_system,
                    service_code,
                    service_description,
                    place_of_service,
                    service_date,
                    units,
                    billed_amount,
                    currency,
                    fhir_item_sequence,
                    source_system
                )
                VALUES (
                    :claim_id,
                    :dispute_id,
                    :line_number,
                    :service_code_system,
                    :service_code,
                    :service_description,
                    :place_of_service,
                    :service_date,
                    :units,
                    :billed_amount,
                    :currency,
                    :fhir_item_sequence,
                    :source_system
                )
            """),
            {
                "claim_id": claim_id,
                "dispute_id": dispute_id,
                "line_number": line.line_number,
                "service_code_system": line.service_code_system,
                "service_code": line.service_code,
                "service_description": line.service_description,
                "place_of_service": getattr(line, "place_of_service", None),
                "service_date": line.service_date,
                "units": _to_decimal(line.units),
                "billed_amount": _to_decimal(line.source_net_amount),
                "currency": line.currency,
                "fhir_item_sequence": line.line_number,
                "source_system": claim.source_system,
            },
        )

    return claim_id
