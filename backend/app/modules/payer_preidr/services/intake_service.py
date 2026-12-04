from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

from .financial_amount_service import FinancialAmountError, parse_financial_amount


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
TEXT_FIELDS = (
    *REQUIRED_FIELDS,
    ("reason", "Reason"),
    ("priority", "Priority"),
    ("claimType", "Claim type"),
    ("placeOfService", "Place of service"),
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
    for field, label in TEXT_FIELDS:
        value = payload.get(field)
        if value is not None and not isinstance(value, str):
            errors.append(f"{label} must be text.")

    for field, label in AMOUNT_FIELDS:
        value = payload.get(field)
        if value is None or not str(value).strip():
            continue
        try:
            amount = parse_financial_amount(value, allow_negative=True)
        except FinancialAmountError as exc:
            if exc.code == "NON_FINITE":
                errors.append(f"{label} must be a finite, non-negative number.")
            else:
                errors.append(
                    f"{label} must be a valid amount with at most two decimal places and correctly grouped commas."
                )
            continue
        if amount is not None and amount < 0:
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


def get_duplicate_check_status(
    candidate: Mapping[str, object],
    disputes: Sequence[Mapping[str, object]] = (),
    duplicates: Sequence[Mapping[str, object]] = (),
) -> str:
    if duplicates:
        return "DUPLICATE"
    candidate_identity = {
        field: _normalized(candidate.get(field)) for field in DUPLICATE_FIELDS
    }
    if not all(candidate_identity.values()):
        return "INDETERMINATE"
    if any(
        not all(_normalized(dispute.get(field)) for field in DUPLICATE_FIELDS)
        for dispute in disputes
    ):
        return "INDETERMINATE"
    return "COMPLETED"


def _clean_text(value: object) -> str:
    return str(value or "").strip()


def _amount_value(value: object) -> Decimal | str:
    if value is None or not str(value).strip():
        return ""
    amount = parse_financial_amount(value)
    if amount is None:
        return ""
    return amount


def build_intake_dispute(
    payload: Mapping[str, object],
    dispute_id: str,
    timestamp: str,
    audit_actor: str | None = None,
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

    raw_diag = payload.get("diagnosisCodes")
    if raw_diag is None and isinstance(payload.get("claim"), Mapping):
        raw_diag = payload["claim"].get("diagnosisCodes")

    diagnosis_codes: list[str] = []
    if isinstance(raw_diag, (list, tuple, set)):
        for code in raw_diag:
            if isinstance(code, str) and code.strip():
                code_clean = code.strip()
                if code_clean not in diagnosis_codes:
                    diagnosis_codes.append(code_clean)
    elif isinstance(raw_diag, str) and raw_diag.strip():
        diagnosis_codes.append(raw_diag.strip())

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
            "diagnosisCodes": diagnosis_codes,
        },
        "auditHistory": [
            {
                "date": timestamp[:10],
                "timestamp": timestamp,
                "action": "Dispute intake created",
                "user": _clean_text(audit_actor) or "System",
            }
        ],
    }
