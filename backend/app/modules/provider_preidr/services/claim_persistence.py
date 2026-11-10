from decimal import Decimal
from datetime import date, datetime
from typing import Any
import re
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models import (
    ClaimIntake,
    ClaimIntakeLine,
)


ALLOWED_INTAKE_STATUSES = {
    "RECEIVED",
    "VALIDATION_FAILED",
    "REFERENCE_FAILED",
    "READY_FOR_REVIEW",
    "DUPLICATE_REVIEW",
    "READY_TO_LINK",
    "LINKED",
}

def _persistable_currency(value):
    """Return a database-safe currency code, or None if invalid."""
    if value is None:
        return None

    if re.fullmatch(r"[A-Z]{3}", value):
        return value

    return None
def _to_decimal(value: Any) -> Decimal | None:
    """Convert numeric input safely for PostgreSQL NUMERIC columns."""
    if value is None:
        return None
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _to_json_compatible(value: Any) -> Any:
    """Convert Pydantic models and Python values into JSON-compatible data."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")

    if isinstance(value, dict):
        return {
            str(key): _to_json_compatible(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_to_json_compatible(item) for item in value]

    if isinstance(value, (UUID, date, datetime)):
        return value.isoformat() if isinstance(value, (date, datetime)) else str(value)

    if isinstance(value, Decimal):
        return str(value)

    return value


def persist_claim_intake(
    db: Session,
    claim: Any,
    references: Any = None,
    validation_result: Any = None,
    duplicate_result: Any = None,
    intake_status: str = "RECEIVED",
) -> ClaimIntake:
    """
    Persist a normalized claim and its service lines in pre-dispute staging.

    This function owns the transaction: it commits on success and rolls back
    the complete intake operation if any database operation fails.

    It does not create a formal dispute or write to canonical dispute tables.
    """

    if intake_status not in ALLOWED_INTAKE_STATUSES:
        raise ValueError(f"Unsupported intake status: {intake_status}")

    if not getattr(claim, "raw_source", None):
        raise ValueError("Normalized claim must contain raw_source.")

    source_system = str(claim.source_system).strip()
    source_claim_id = str(claim.source_claim_id).strip()

    if not source_system or not source_claim_id:
        raise ValueError("Source system and source claim ID are required.")

    claim_status = getattr(claim, "claim_status", None)
    if claim_status is None:
        claim_status = getattr(claim, "status", None)

    patient_id = getattr(references, "patient_id", None)
    provider_id = getattr(references, "provider_organization_id", None)
    payer_id = getattr(references, "payer_organization_id", None)

    intake = ClaimIntake(
        source_system=source_system,
        source_claim_id=source_claim_id,
        claim_type=getattr(claim, "claim_type", None),
        claim_status=claim_status,
        claim_created_date=getattr(claim, "claim_created_date", None),
        patient_id=patient_id,
        provider_organization_id=provider_id,
        payer_organization_id=payer_id,
        date_of_service=getattr(claim, "date_of_service", None),
        billed_amount=_to_decimal(getattr(claim, "billed_amount", None)),
        allowed_amount=_to_decimal(getattr(claim, "allowed_amount", None)),
        paid_amount=_to_decimal(getattr(claim, "paid_amount", None)),
        currency=_persistable_currency(
    getattr(claim, "currency", None)
),
        intake_status=intake_status,
        validation_result=(
            _to_json_compatible(validation_result)
            if validation_result is not None
            else None
        ),
        duplicate_result=(
            _to_json_compatible(duplicate_result)
            if duplicate_result is not None
            else None
        ),
        raw_source=_to_json_compatible(claim.raw_source),
    )

    intake_lines = []

    for line in claim.lines:
        intake_lines.append(
            ClaimIntakeLine(
                line_number=line.line_number,
                service_code_system=line.service_code_system,
                service_code=line.service_code,
                description=line.service_description,
                service_date=line.service_date,
                units=_to_decimal(line.units),
                source_net_amount=_to_decimal(line.source_net_amount),
                currency=_persistable_currency(line.currency),
            )
        )

    try:
        db.add(intake)
        db.flush()

        for line in intake_lines:
            line.intake_id = intake.intake_id

        db.add_all(intake_lines)
        db.commit()
        db.refresh(intake)

        return intake

    except Exception:
        db.rollback()
        raise

