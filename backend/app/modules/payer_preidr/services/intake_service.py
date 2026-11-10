from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from math import isfinite


REQUIRED_FIELDS = (
    ("claimId", "Claim ID"),
    ("provider", "Provider"),
    ("member", "Member"),
    ("serviceDate", "Service date"),
    ("receivedDate", "Received date"),
    ("assignedUser", "Assigned owner"),
    ("deadline", "Due date"),
)

AMOUNT_FIELDS = (
    ("amount", "Amount in dispute"),
    ("billedAmount", "Billed amount"),
    ("allowedAmount", "Allowed amount"),
    ("paidAmount", "Payer-paid amount"),
    ("adjustments", "Adjustments"),
    ("memberResponsibility", "Member responsibility"),
)

DUPLICATE_FIELDS = ("claimId", "provider", "member", "serviceDate")
DATE_FIELDS = (
    ("serviceDate", "Service date"),
    ("receivedDate", "Received date"),
    ("deadline", "Due date"),
)


def _normalized(value: object) -> str:
    # Match PostgreSQL LOWER(BTRIM(...)) used by the repository lookup.
    return str(value or "").strip().lower()


def get_missing_fields(payload: Mapping[str, object]) -> list[str]:
    missing = [
        label
        for field, label in REQUIRED_FIELDS
        if not _normalized(payload.get(field))
    ]
    amount = payload.get("amount")
    if amount is None or not str(amount).strip():
        missing.append("Amount in dispute")
    return missing


def validate_intake(payload: Mapping[str, object]) -> list[str]:
    errors: list[str] = []
    for field, label in AMOUNT_FIELDS:
        value = payload.get(field)
        if value is None or not str(value).strip():
            continue
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError):
            errors.append(f"{label} must be a valid number.")
            continue
        if not amount.is_finite() or amount < 0:
            errors.append(f"{label} must be a finite, non-negative number.")
            continue
        if not isfinite(float(amount)):
            errors.append(f"{label} must be a finite, non-negative number.")

    parsed_dates: dict[str, date] = {}
    for field, label in DATE_FIELDS:
        value = _normalized(payload.get(field))
        if not value:
            continue
        try:
            parsed = date.fromisoformat(value)
        except (TypeError, ValueError):
            errors.append(f"{label} must use YYYY-MM-DD format.")
            continue
        if parsed.isoformat() != value:
            errors.append(f"{label} must use YYYY-MM-DD format.")
            continue
        parsed_dates[field] = parsed

    service_date = parsed_dates.get("serviceDate")
    received_date = parsed_dates.get("receivedDate")
    if service_date and received_date and received_date < service_date:
        errors.append("Received date cannot be before the service date.")
    return errors


def find_duplicate_disputes(
    candidate: Mapping[str, object],
    disputes: Sequence[Mapping[str, object]],
) -> list[Mapping[str, object]]:
    values = {field: _normalized(candidate.get(field)) for field in DUPLICATE_FIELDS}
    if not all(values.values()):
        return []
    return [
        dispute
        for dispute in disputes
        if all(
            _normalized(dispute.get(field)) == values[field]
            for field in DUPLICATE_FIELDS
        )
    ]


def _clean_text(value: object) -> str:
    return str(value or "").strip()


def _amount_value(value: object) -> float | str:
    if value is None or not str(value).strip():
        return ""
    return float(Decimal(str(value)))


def build_intake_dispute(
    payload: Mapping[str, object],
    dispute_id: str,
    timestamp: str,
) -> dict[str, object]:
    validation_errors = validate_intake(payload)
    if validation_errors:
        raise ValueError("Invalid intake: " + " ".join(validation_errors))

    amounts = {
        field: _amount_value(payload.get(field))
        for field, _ in AMOUNT_FIELDS
    }
    missing = get_missing_fields(payload)
    claim_type = _clean_text(payload.get("claimType"))
    place_of_service = _clean_text(payload.get("placeOfService"))
    claim_id = _clean_text(payload.get("claimId"))
    provider = _clean_text(payload.get("provider"))
    member = _clean_text(payload.get("member"))
    service_date = _clean_text(payload.get("serviceDate"))

    return {
        "id": dispute_id,
        "claimId": claim_id,
        "provider": provider,
        "member": member,
        "serviceDate": service_date,
        "receivedDate": _clean_text(payload.get("receivedDate")),
        "amount": amounts["amount"],
        "reason": _clean_text(payload.get("reason")) or "New dispute intake",
        "currentStage": "Dispute Intake" if missing else "Pre-IDR Review",
        "status": "Needs information" if missing else "Pending",
        "deadline": _clean_text(payload.get("deadline")),
        "assignedUser": _clean_text(payload.get("assignedUser")),
        "priority": _clean_text(payload.get("priority")) or "Medium",
        "claimType": claim_type,
        "pos": place_of_service,
        "billedAmount": amounts["billedAmount"],
        "allowedAmount": amounts["allowedAmount"],
        "paidAmount": amounts["paidAmount"],
        "adjustments": amounts["adjustments"],
        "memberResponsibility": amounts["memberResponsibility"],
        "claimReviewComplete": False,
        "claim": {
            "claimType": claim_type,
            "serviceDate": service_date,
            "placeOfService": place_of_service,
            "billedAmount": amounts["billedAmount"],
            "allowedAmount": amounts["allowedAmount"],
            "paidAmount": amounts["paidAmount"],
            "adjustments": amounts["adjustments"],
            "memberResponsibility": amounts["memberResponsibility"],
            "diagnosisCodes": [],
        },
        "auditHistory": [
            {
                "date": timestamp[:10],
                "timestamp": timestamp,
                "action": "Dispute intake created",
                "user": _clean_text(payload.get("assignedUser")) or "System",
            }
        ],
    }
