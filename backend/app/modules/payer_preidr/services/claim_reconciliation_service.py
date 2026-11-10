from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


def normalize_identifier(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().casefold()


def normalize_date(value: Any) -> str | None:
    if value is None or not str(value).strip():
        return None

    raw_value = str(value).strip()

    for date_format in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw_value, date_format).date().isoformat()
        except ValueError:
            continue

    return None


def normalize_amount(value: Any) -> Decimal | None:
    if value is None or not str(value).strip():
        return None

    try:
        amount = Decimal(str(value).replace(",", "").strip())
        if not amount.is_finite():
            return None
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def normalize_codes(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None

    if isinstance(value, str):
        codes = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        codes = value
    else:
        return None

    normalized = sorted({
        str(code).strip().upper()
        for code in codes
        if str(code).strip()
    })

    return tuple(normalized) if normalized else None


def compare_values(
    dispute_value: Any,
    document_value: Any,
    data_type: str,
) -> dict[str, Any]:

    def is_missing(value: Any) -> bool:
        return (
            value is None
            or (isinstance(value, str) and not value.strip())
            or (isinstance(value, (list, tuple, set)) and not value)
        )

    if is_missing(dispute_value):
        return {
            "status": "NOT_AVAILABLE",
            "dispute_value": dispute_value,
            "document_value": document_value,
        }

    if is_missing(document_value):
        return {
            "status": "NOT_AVAILABLE",
            "dispute_value": dispute_value,
            "document_value": document_value,
        }

    normalizers = {
        "identifier": normalize_identifier,
        "date": normalize_date,
        "amount": normalize_amount,
        "codes": normalize_codes,
    }

    if data_type not in normalizers:
        raise ValueError(f"Unsupported comparison type: {data_type}")

    left = normalizers[data_type](dispute_value)
    right = normalizers[data_type](document_value)

    if left is None or right is None:
        return {
            "status": "INVALID_VALUE",
            "dispute_value": dispute_value,
            "document_value": document_value,
        }

    return {
        "status": "MATCH" if left == right else "MISMATCH",
        "dispute_value": dispute_value,
        "document_value": document_value,
    }


def reconcile_claim(
    dispute: Mapping[str, Any],
    document_result: Mapping[str, Any],
) -> dict[str, Any]:

    if not isinstance(dispute, Mapping):
        raise TypeError("dispute must be a mapping")

    if not isinstance(document_result, Mapping):
        raise TypeError("document_result must be a mapping")

    extracted_fields = document_result.get("extracted_fields", {})

    if not isinstance(extracted_fields, Mapping):
        raise ValueError("Document extracted_fields must be a mapping")

    claim_data = dispute.get("claim", {})
    if not isinstance(claim_data, Mapping):
        claim_data = {}

    field_mappings = {
        "claim_id": (dispute.get("claimId"), extracted_fields.get("claim_id"), "identifier"),
        "service_date": (dispute.get("serviceDate"), extracted_fields.get("service_date"), "date"),
        "billed_amount": (dispute.get("billedAmount"), extracted_fields.get("billed_amount"), "amount"),
        "allowed_amount": (dispute.get("allowedAmount"), extracted_fields.get("allowed_amount"), "amount"),
        "paid_amount": (dispute.get("paidAmount"), extracted_fields.get("paid_amount"), "amount"),
        "diagnosis_codes": (claim_data.get("diagnosisCodes"), extracted_fields.get("diagnosis_codes"), "codes"),
    }

    comparisons = {}

    for field_name, (dispute_value, document_value, data_type) in field_mappings.items():
        comparisons[field_name] = compare_values(
            dispute_value,
            document_value,
            data_type,
        )

    statuses = [item["status"] for item in comparisons.values()]

    mismatch_count = statuses.count("MISMATCH")
    invalid_count = statuses.count("INVALID_VALUE")
    matched_count = statuses.count("MATCH")
    unavailable_count = statuses.count("NOT_AVAILABLE")

    document_requires_review = (
        document_result.get("review_required", True)
        or document_result.get("status") != "FIELDS_EXTRACTED"
    )

    if document_requires_review:
        overall_status = "DOCUMENT_REVIEW_REQUIRED"
    elif invalid_count > 0:
        overall_status = "INVALID_DATA"
    elif mismatch_count > 0:
        overall_status = "DISCREPANCIES_FOUND"
    elif unavailable_count > 0:
        overall_status = "INSUFFICIENT_DATA"
    elif matched_count == 0:
        overall_status = "INSUFFICIENT_DATA"
    else:
        overall_status = "RECONCILED"

    return {
        "status": overall_status,
        "review_required": (
            document_requires_review
            or mismatch_count > 0
            or invalid_count > 0
            or unavailable_count > 0
        ),
        "dispute_id": dispute.get("id"),
        "claim_id": dispute.get("claimId"),
        "comparisons": comparisons,
        "non_comparable_fields": {
            "member_id": {
                "status": "NOT_COMPARABLE",
                "reason": "PY-01 member is free text; PY-02 member_id is an identifier.",
                "document_value": extracted_fields.get("member_id"),
            },
            "provider_id": {
                "status": "NOT_COMPARABLE",
                "reason": "PY-01 provider is free text; PY-02 provider_id is an identifier.",
                "document_value": extracted_fields.get("provider_id"),
            },
        },
        "document_only_fields": {
            "procedure_codes": extracted_fields.get("procedure_codes"),
        },
        "summary": {
            "total_fields": len(comparisons),
            "matched_fields": matched_count,
            "mismatched_fields": mismatch_count,
            "unavailable_fields": unavailable_count,
            "invalid_fields": invalid_count,
        },
        "sources": {
            "dispute": "PY-01 Dispute Intake",
            "document": "PY-02 Document Intelligence",
        },
        "claim_record_lookup": "NOT_CONFIGURED",
    }
