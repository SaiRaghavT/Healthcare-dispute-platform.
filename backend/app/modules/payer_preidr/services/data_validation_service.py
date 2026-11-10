from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Optional


SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_INFO = "INFO"

CATEGORY_COMPLETENESS = "COMPLETENESS"
CATEGORY_FORMAT = "FORMAT"
CATEGORY_CONSISTENCY = "CONSISTENCY"
CATEGORY_CONFLICT = "CONFLICT"

STATUS_VALID = "VALID"
STATUS_INVALID = "INVALID"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_CONFLICTS_DETECTED = "CONFLICTS_DETECTED"
STATUS_REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True)
class ValidationIssue:
    category: str
    field: str
    severity: str
    message: str
    dispute_value: Any = None
    document_value: Any = None
    recommended_action: str = ""


@dataclass(frozen=True)
class ValidationPackageResult:
    status: str
    is_valid: bool
    review_required: bool
    summary: dict[str, int]
    issues: tuple[ValidationIssue, ...]
    issues_by_category: dict[str, list[dict[str, Any]]]
    recommended_actions: tuple[str, ...]


MANDATORY_DISPUTE_FIELDS = (
    ("claimId", "Claim ID"),
    ("provider", "Provider name / ID"),
    ("member", "Member name / ID"),
    ("serviceDate", "Date of Service"),
    ("receivedDate", "Received Date"),
    ("deadline", "Response Due Date"),
    ("amount", "Amount in Dispute"),
    ("billedAmount", "Billed Amount"),
)

AMOUNT_FIELDS = (
    ("amount", "Amount in Dispute"),
    ("billedAmount", "Billed Amount"),
    ("allowedAmount", "Allowed Amount"),
    ("paidAmount", "Paid Amount"),
    ("adjustments", "Adjustments"),
    ("memberResponsibility", "Member Responsibility"),
)

DIAGNOSIS_CODE_PATTERN = r"^[A-TV-Z]\d{2}(?:\.[A-Z0-9]{1,4})?$"
PROCEDURE_CODE_PATTERN = r"^(?:\d{5}|[A-Z]\d{4})$"


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _parse_decimal(value: Any) -> Optional[Decimal]:
    if value is None or not str(value).strip():
        return None
    try:
        dec = Decimal(str(value).replace(",", "").strip())
        if not dec.is_finite():
            return None
        return dec
    except (InvalidOperation, ValueError):
        return None


def _parse_iso_date(value: Any) -> Optional[date]:
    if value is None or not str(value).strip():
        return None
    raw = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def validate_completeness(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    reconciliation_result: Optional[Mapping[str, Any]] = None,
) -> list[ValidationIssue]:
    """Validate mandatory and critical fields for presence."""
    issues: list[ValidationIssue] = []

    # 1. Dispute mandatory fields
    for field_name, label in MANDATORY_DISPUTE_FIELDS:
        val = dispute.get(field_name)
        if val is None or _clean_str(val) == "":
            issues.append(
                ValidationIssue(
                    category=CATEGORY_COMPLETENESS,
                    field=field_name,
                    severity=SEVERITY_ERROR,
                    message=f"Mandatory dispute field '{label}' is missing.",
                    dispute_value=val,
                    recommended_action=f"Provide {label} in dispute intake submission.",
                )
            )

    # 2. Document completeness check
    if document_result is None or not isinstance(document_result, Mapping):
        issues.append(
            ValidationIssue(
                category=CATEGORY_COMPLETENESS,
                field="document_result",
                severity=SEVERITY_WARNING,
                message="No supporting document intelligence output attached to dispute package.",
                recommended_action="Upload and process supporting claim/EOB document via PY-02.",
            )
        )
    else:
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            if not extracted.get("claim_id"):
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_COMPLETENESS,
                        field="document.claim_id",
                        severity=SEVERITY_WARNING,
                        message="Supporting document is missing an extracted Claim ID.",
                        document_value=extracted.get("claim_id"),
                        recommended_action="Verify document header or upload clear EOB/claim voucher.",
                    )
                )
            if extracted.get("billed_amount") is None:
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_COMPLETENESS,
                        field="document.billed_amount",
                        severity=SEVERITY_WARNING,
                        message="Supporting document is missing an extracted Billed Amount.",
                        document_value=extracted.get("billed_amount"),
                        recommended_action="Check if document contains itemized charges.",
                    )
                )

    return issues


def validate_formats(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
) -> list[ValidationIssue]:
    """Validate format and data types for identifiers, dates, amounts, and codes."""
    issues: list[ValidationIssue] = []

    # 1. Date format validation
    date_fields = (
        ("serviceDate", "Date of Service"),
        ("receivedDate", "Received Date"),
        ("deadline", "Response Due Date"),
    )
    for field_name, label in date_fields:
        val = dispute.get(field_name)
        if val is not None and _clean_str(val) != "":
            parsed = _parse_iso_date(val)
            if parsed is None:
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        field=field_name,
                        severity=SEVERITY_ERROR,
                        message=f"{label} '{val}' is not a valid date (expected YYYY-MM-DD or MM/DD/YYYY).",
                        dispute_value=val,
                        recommended_action="Correct date format to standard ISO YYYY-MM-DD.",
                    )
                )

    # 2. Financial amounts format validation
    for field_name, label in AMOUNT_FIELDS:
        val = dispute.get(field_name)
        if val is not None and _clean_str(val) != "":
            parsed_dec = _parse_decimal(val)
            if parsed_dec is None:
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        field=field_name,
                        severity=SEVERITY_ERROR,
                        message=f"{label} '{val}' is not a valid numeric amount.",
                        dispute_value=val,
                        recommended_action="Provide a valid numeric financial amount.",
                    )
                )
            elif parsed_dec < 0:
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        field=field_name,
                        severity=SEVERITY_ERROR,
                        message=f"{label} cannot be negative ({val}).",
                        dispute_value=val,
                        recommended_action="Ensure financial amounts are non-negative.",
                    )
                )

    # 3. Diagnosis codes format validation
    claim_data = dispute.get("claim", {})
    if isinstance(claim_data, Mapping):
        dx_codes = claim_data.get("diagnosisCodes")
        if isinstance(dx_codes, (list, tuple, set)):
            for code in dx_codes:
                code_str = _clean_str(code).upper()
                if code_str and not re.match(DIAGNOSIS_CODE_PATTERN, code_str):
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            field="claim.diagnosisCodes",
                            severity=SEVERITY_ERROR,
                            message=f"Diagnosis code '{code}' does not match standard ICD-10-CM format.",
                            dispute_value=code,
                            recommended_action="Provide valid ICD-10-CM diagnosis codes.",
                        )
                    )

        proc_codes = claim_data.get("procedureCodes")
        if isinstance(proc_codes, (list, tuple, set)):
            for code in proc_codes:
                code_str = _clean_str(code).upper()
                if code_str and not re.match(PROCEDURE_CODE_PATTERN, code_str):
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            field="claim.procedureCodes",
                            severity=SEVERITY_WARNING,
                            message=f"Procedure code '{code}' does not match standard 5-digit CPT or HCPCS format.",
                            dispute_value=code,
                            recommended_action="Verify CPT / HCPCS procedure codes.",
                        )
                    )

    # 4. Document NPI format validation
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            doc_npi = extracted.get("provider_id")
            if doc_npi and not re.match(r"^\d{10}$", _clean_str(doc_npi)):
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        field="document.provider_id",
                        severity=SEVERITY_WARNING,
                        message=f"Document Provider ID / NPI '{doc_npi}' is not 10 digits.",
                        document_value=doc_npi,
                        recommended_action="Verify provider National Provider Identifier (NPI).",
                    )
                )

    return issues


def validate_consistency(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    clock: Optional[date] = None,
) -> list[ValidationIssue]:
    """Validate chronological and cross-entity consistency."""
    issues: list[ValidationIssue] = []
    current_date = clock or date.today()

    service_date = _parse_iso_date(dispute.get("serviceDate"))
    received_date = _parse_iso_date(dispute.get("receivedDate"))
    deadline = _parse_iso_date(dispute.get("deadline"))

    # 1. Chronology checks
    if service_date and received_date:
        if received_date < service_date:
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONSISTENCY,
                    field="receivedDate",
                    severity=SEVERITY_ERROR,
                    message=f"Received date ({received_date}) cannot be before the service date ({service_date}).",
                    dispute_value=str(received_date),
                    recommended_action="Correct received date or service date timeline.",
                )
            )

    if received_date and deadline:
        if deadline < received_date:
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONSISTENCY,
                    field="deadline",
                    severity=SEVERITY_WARNING,
                    message=f"Dispute deadline ({deadline}) is prior to the received date ({received_date}).",
                    dispute_value=str(deadline),
                    recommended_action="Review dispute deadline calculation.",
                )
            )

    if service_date and service_date > current_date:
        issues.append(
            ValidationIssue(
                category=CATEGORY_CONSISTENCY,
                field="serviceDate",
                severity=SEVERITY_WARNING,
                message=f"Service date ({service_date}) is in the future relative to current date ({current_date}).",
                dispute_value=str(service_date),
                recommended_action="Verify whether service date was entered correctly.",
            )
        )

    # 2. Document vs Dispute cross-source consistency
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            doc_claim_id = _clean_str(extracted.get("claim_id"))
            disp_claim_id = _clean_str(dispute.get("claimId"))
            if doc_claim_id and disp_claim_id:
                if doc_claim_id.casefold() != disp_claim_id.casefold():
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONSISTENCY,
                            field="claimId",
                            severity=SEVERITY_ERROR,
                            message=f"Dispute claim ID '{disp_claim_id}' does not match document claim ID '{doc_claim_id}'.",
                            dispute_value=disp_claim_id,
                            document_value=doc_claim_id,
                            recommended_action="Ensure the uploaded document corresponds to the submitted claim ID.",
                        )
                    )

            doc_service_date = _parse_iso_date(extracted.get("service_date"))
            if doc_service_date and service_date:
                if doc_service_date != service_date:
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONSISTENCY,
                            field="serviceDate",
                            severity=SEVERITY_ERROR,
                            message=f"Dispute service date ({service_date}) does not match document service date ({doc_service_date}).",
                            dispute_value=str(service_date),
                            document_value=str(doc_service_date),
                            recommended_action="Confirm correct date of service from claim documentation.",
                        )
                    )

    return issues


def validate_conflicts(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    reconciliation_result: Optional[Mapping[str, Any]] = None,
) -> list[ValidationIssue]:
    """Validate internal financial logic, balance equations, and cross-source conflicts."""
    issues: list[ValidationIssue] = []

    disputed_amt = _parse_decimal(dispute.get("amount"))
    billed_amt = _parse_decimal(dispute.get("billedAmount"))
    allowed_amt = _parse_decimal(dispute.get("allowedAmount"))
    paid_amt = _parse_decimal(dispute.get("paidAmount"))

    # 1. Dispute internal financial logic (only if positive finite numbers)
    if billed_amt is not None and billed_amt >= 0 and disputed_amt is not None and disputed_amt >= 0:
        if disputed_amt > billed_amt:
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    field="amount",
                    severity=SEVERITY_ERROR,
                    message=f"Disputed amount (${disputed_amt:,.2f}) exceeds total billed amount (${billed_amt:,.2f}).",
                    dispute_value=str(disputed_amt),
                    recommended_action="Ensure dispute amount does not exceed total claim charges.",
                )
            )

    if billed_amt is not None and billed_amt >= 0 and allowed_amt is not None and allowed_amt >= 0:
        if allowed_amt > billed_amt:
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    field="allowedAmount",
                    severity=SEVERITY_ERROR,
                    message=f"Allowed amount (${allowed_amt:,.2f}) exceeds billed amount (${billed_amt:,.2f}).",
                    dispute_value=str(allowed_amt),
                    recommended_action="Verify allowed fee schedule against billed line items.",
                )
            )

    if billed_amt is not None and billed_amt >= 0 and paid_amt is not None and paid_amt >= 0:
        if paid_amt > billed_amt:
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    field="paidAmount",
                    severity=SEVERITY_ERROR,
                    message=f"Paid amount (${paid_amt:,.2f}) exceeds billed amount (${billed_amt:,.2f}).",
                    dispute_value=str(paid_amt),
                    recommended_action="Verify payer payment remittance against total billed amount.",
                )
            )

    # 2. Document extracted financial comparison conflicts
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            doc_billed = _parse_decimal(extracted.get("billed_amount"))
            if billed_amt is not None and billed_amt >= 0 and doc_billed is not None and doc_billed >= 0:
                if abs(billed_amt - doc_billed) > Decimal("0.01"):
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            field="billedAmount",
                            severity=SEVERITY_ERROR,
                            message=f"Dispute billed amount (${billed_amt:,.2f}) conflicts with document billed amount (${doc_billed:,.2f}).",
                            dispute_value=str(billed_amt),
                            document_value=str(doc_billed),
                            recommended_action="Reconcile billing discrepancy between dispute submission and document.",
                        )
                    )

            doc_allowed = _parse_decimal(extracted.get("allowed_amount"))
            if allowed_amt is not None and doc_allowed is not None:
                if abs(allowed_amt - doc_allowed) > Decimal("0.01"):
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            field="allowedAmount",
                            severity=SEVERITY_WARNING,
                            message=f"Dispute allowed amount (${allowed_amt:,.2f}) differs from document allowed amount (${doc_allowed:,.2f}).",
                            dispute_value=str(allowed_amt),
                            document_value=str(doc_allowed),
                            recommended_action="Verify allowable charges across explanation of benefits.",
                        )
                    )

            doc_paid = _parse_decimal(extracted.get("paid_amount"))
            if paid_amt is not None and doc_paid is not None:
                if abs(paid_amt - doc_paid) > Decimal("0.01"):
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            field="paidAmount",
                            severity=SEVERITY_WARNING,
                            message=f"Dispute paid amount (${paid_amt:,.2f}) differs from document paid amount (${doc_paid:,.2f}).",
                            dispute_value=str(paid_amt),
                            document_value=str(doc_paid),
                            recommended_action="Confirm actual provider remittance payment.",
                        )
                    )

        # Check if PY-02 flagged conflicts or manual review requirement
        if document_result.get("review_required") is True:
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    field="document_review",
                    severity=SEVERITY_WARNING,
                    message="Supporting document intelligence flagged manual review requirement.",
                    document_value=document_result.get("status"),
                    recommended_action="Review document extraction audit details in PY-02.",
                )
            )

    # 3. Reconciliation result integration check
    if reconciliation_result and isinstance(reconciliation_result, Mapping):
        recon_status = reconciliation_result.get("status")
        if recon_status == "DISCREPANCIES_FOUND":
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    field="reconciliation",
                    severity=SEVERITY_ERROR,
                    message="PY-03 Claim Reconciliation detected field discrepancies between dispute and document.",
                    dispute_value=recon_status,
                    recommended_action="Resolve reconciliation discrepancies prior to Pre-IDR settlement.",
                )
            )
        elif recon_status in (
            "INVALID_DATA",
            "DOCUMENT_REVIEW_REQUIRED",
            "INSUFFICIENT_DATA",
        ):
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    field="reconciliation",
                    severity=SEVERITY_WARNING,
                    message=f"PY-03 Claim Reconciliation completed with status '{recon_status}'.",
                    dispute_value=recon_status,
                    recommended_action="Check reconciliation comparison breakdown.",
                )
            )

    return issues


def validate_dispute_package(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    reconciliation_result: Optional[Mapping[str, Any]] = None,
    clock: Optional[date] = None,
) -> ValidationPackageResult:
    """
    Execute full data validation across the dispute package.
    Evaluates Completeness, Formats, Consistency, and Conflicts.
    """
    if not isinstance(dispute, Mapping):
        raise TypeError("dispute must be a mapping dictionary")

    all_issues: list[ValidationIssue] = []

    # Run the 4 pillars of validation
    all_issues.extend(validate_completeness(dispute, document_result, reconciliation_result))
    all_issues.extend(validate_formats(dispute, document_result))
    all_issues.extend(validate_consistency(dispute, document_result, clock=clock))
    all_issues.extend(validate_conflicts(dispute, document_result, reconciliation_result))

    # Categorize and summarize
    error_count = sum(1 for i in all_issues if i.severity == SEVERITY_ERROR)
    warning_count = sum(1 for i in all_issues if i.severity == SEVERITY_WARNING)
    total_rules = 25  # baseline evaluated rule checks
    passed_rules = max(0, total_rules - (error_count + warning_count))

    # Determine overall status
    is_valid = error_count == 0
    has_completeness_errors = any(
        i.category == CATEGORY_COMPLETENESS and i.severity == SEVERITY_ERROR
        for i in all_issues
    )
    has_conflict_errors = any(
        i.category == CATEGORY_CONFLICT and i.severity == SEVERITY_ERROR
        for i in all_issues
    )
    has_format_errors = any(
        i.category == CATEGORY_FORMAT and i.severity == SEVERITY_ERROR
        for i in all_issues
    )
    has_consistency_errors = any(
        i.category == CATEGORY_CONSISTENCY and i.severity == SEVERITY_ERROR
        for i in all_issues
    )

    if has_completeness_errors:
        status = STATUS_INCOMPLETE
    elif has_format_errors or has_consistency_errors:
        status = STATUS_INVALID
    elif has_conflict_errors:
        status = STATUS_CONFLICTS_DETECTED
    elif warning_count > 0:
        status = STATUS_REVIEW_REQUIRED
    else:
        status = STATUS_VALID

    review_required = not is_valid or warning_count > 0

    # Group issues by category
    issues_by_category: dict[str, list[dict[str, Any]]] = {
        CATEGORY_COMPLETENESS: [],
        CATEGORY_FORMAT: [],
        CATEGORY_CONSISTENCY: [],
        CATEGORY_CONFLICT: [],
    }

    recommended_actions_set: list[str] = []

    for issue in all_issues:
        issue_dict = {
            "field": issue.field,
            "severity": issue.severity,
            "message": issue.message,
            "dispute_value": issue.dispute_value,
            "document_value": issue.document_value,
            "recommended_action": issue.recommended_action,
        }
        if issue.category in issues_by_category:
            issues_by_category[issue.category].append(issue_dict)

        if issue.recommended_action and issue.recommended_action not in recommended_actions_set:
            recommended_actions_set.append(issue.recommended_action)

    summary = {
        "total_rules_checked": total_rules,
        "passed_rules": passed_rules,
        "failed_rules": error_count,
        "warning_rules": warning_count,
    }

    return ValidationPackageResult(
        status=status,
        is_valid=is_valid,
        review_required=review_required,
        summary=summary,
        issues=tuple(all_issues),
        issues_by_category=issues_by_category,
        recommended_actions=tuple(recommended_actions_set),
    )
