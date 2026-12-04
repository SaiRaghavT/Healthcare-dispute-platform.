from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
import re
from typing import Any, Optional

from .financial_amount_service import FinancialAmountError, parse_financial_amount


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
    rule_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ValidationPackageResult:
    status: str
    is_valid: bool
    review_required: bool
    summary: dict[str, int]
    issues: tuple[ValidationIssue, ...]
    issues_by_category: dict[str, list[dict[str, Any]]]
    recommended_actions: tuple[str, ...]
    rule_results: tuple[str, ...]
    rule_details: tuple[dict[str, str], ...]
    code_reference_status: dict[str, Any]


@dataclass
class RuleCounters:
    """Track actual outcomes; skipped conditional rules are not evaluated."""

    outcomes: list[str] = field(default_factory=list)
    details: list[dict[str, str]] = field(default_factory=list)
    _rule_ids: set[str] = field(default_factory=set)

    def record(self, outcome: str, rule_id: str) -> None:
        if outcome not in {"PASSED", "FAILED", "WARNING", "SKIPPED"}:
            raise ValueError(f"Unsupported rule outcome: {outcome}")
        if not rule_id or rule_id in self._rule_ids:
            raise ValueError(f"Validation rule identifier must be unique: {rule_id}")
        self._rule_ids.add(rule_id)
        self.outcomes.append(outcome)
        self.details.append({"rule_id": rule_id, "outcome": outcome})

    def summary(self) -> dict[str, int]:
        passed_rules = self.outcomes.count("PASSED")
        failed_rules = self.outcomes.count("FAILED")
        warning_rules = self.outcomes.count("WARNING")
        skipped_rules = self.outcomes.count("SKIPPED")
        evaluated_rules = passed_rules + failed_rules + warning_rules
        return {
            "evaluated_rules": evaluated_rules,
            # Skipped conditional checks are reported separately, not "checked".
            "total_rules_checked": evaluated_rules,
            "total_rules_including_skipped": evaluated_rules + skipped_rules,
            "passed_rules": passed_rules,
            "failed_rules": failed_rules,
            "warning_rules": warning_rules,
            "skipped_rules": skipped_rules,
        }


def _record_rule(
    counters: RuleCounters | None,
    outcome: str,
    rule_id: str,
) -> None:
    if counters is not None:
        counters.record(outcome, rule_id)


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
    try:
        return parse_financial_amount(value, allow_negative=True)
    except FinancialAmountError:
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


def load_code_reference_data(
    raw_references: str | None = None,
) -> dict[str, frozenset[str]]:
    """Load optional controlled code lists; no official descriptions are inferred."""
    raw = raw_references
    if raw is None:
        raw = os.getenv("PREIDR_CODE_REFERENCE_JSON", "{}")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("PREIDR_CODE_REFERENCE_JSON must be valid JSON.") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError(
            "PREIDR_CODE_REFERENCE_JSON must map CARC/RARC to code lists."
        )
    references: dict[str, frozenset[str]] = {}
    for code_system, codes in parsed.items():
        normalized_system = str(code_system).strip().upper()
        if normalized_system not in {"CARC", "RARC"} or not isinstance(codes, list):
            raise ValueError(
                "PREIDR_CODE_REFERENCE_JSON must map CARC/RARC to code lists."
            )
        if any(not isinstance(code, str) or not code.strip() for code in codes):
            raise ValueError(
                "PREIDR_CODE_REFERENCE_JSON code lists must contain non-empty strings."
            )
        references[normalized_system] = frozenset(
            code.strip().upper() for code in codes
        )
    return references


def validate_completeness(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    reconciliation_result: Optional[Mapping[str, Any]] = None,
    rule_counters: RuleCounters | None = None,
) -> list[ValidationIssue]:
    """Validate mandatory and critical fields for presence."""
    issues: list[ValidationIssue] = []

    # 1. Dispute mandatory fields
    for field_name, label in MANDATORY_DISPUTE_FIELDS:
        rule_id = f"completeness.dispute.{field_name}"
        val = dispute.get(field_name)
        if val is None or _clean_str(val) == "":
            _record_rule(rule_counters, "FAILED", rule_id)
            issues.append(
                ValidationIssue(
                    category=CATEGORY_COMPLETENESS,
                    rule_id=rule_id,
                    field=field_name,
                    severity=SEVERITY_ERROR,
                    message=f"Mandatory dispute field '{label}' is missing.",
                    dispute_value=val,
                    recommended_action=f"Provide {label} in dispute intake submission.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", rule_id)

    # 2. Document completeness check
    if document_result is None or not isinstance(document_result, Mapping):
        _record_rule(rule_counters, "WARNING", "completeness.document.present")
        _record_rule(rule_counters, "SKIPPED", "completeness.document.claim_id")
        _record_rule(rule_counters, "SKIPPED", "completeness.document.billed_amount")
        issues.append(
            ValidationIssue(
                category=CATEGORY_COMPLETENESS,
                rule_id="completeness.document.present",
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
                _record_rule(rule_counters, "WARNING", "completeness.document.claim_id")
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_COMPLETENESS,
                        rule_id="completeness.document.claim_id",
                        field="document.claim_id",
                        severity=SEVERITY_WARNING,
                        message="Supporting document is missing an extracted Claim ID.",
                        document_value=extracted.get("claim_id"),
                        recommended_action="Verify document header or upload clear EOB/claim voucher.",
                    )
                )
            else:
                _record_rule(rule_counters, "PASSED", "completeness.document.claim_id")
            if extracted.get("billed_amount") is None:
                _record_rule(rule_counters, "WARNING", "completeness.document.billed_amount")
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_COMPLETENESS,
                        rule_id="completeness.document.billed_amount",
                        field="document.billed_amount",
                        severity=SEVERITY_WARNING,
                        message="Supporting document is missing an extracted Billed Amount.",
                        document_value=extracted.get("billed_amount"),
                        recommended_action="Check if document contains itemized charges.",
                    )
                )
            else:
                _record_rule(rule_counters, "PASSED", "completeness.document.billed_amount")
        else:
            _record_rule(rule_counters, "WARNING", "completeness.document.extracted_fields")
            _record_rule(rule_counters, "SKIPPED", "completeness.document.claim_id")
            _record_rule(rule_counters, "SKIPPED", "completeness.document.billed_amount")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_COMPLETENESS,
                    rule_id="completeness.document.extracted_fields",
                    field="document.extracted_fields",
                    severity=SEVERITY_WARNING,
                    message="Supporting document output has no extracted_fields mapping.",
                    document_value=extracted,
                    recommended_action="Reprocess the supporting document before review.",
                )
            )

    return issues


def validate_formats(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    rule_counters: RuleCounters | None = None,
    code_reference_data: Mapping[str, frozenset[str]] | None = None,
    code_reference_status: dict[str, Any] | None = None,
) -> list[ValidationIssue]:
    """Validate format and data types for identifiers, dates, amounts, and codes."""
    issues: list[ValidationIssue] = []

    for field_name, label in (
        ("claimId", "Claim ID"),
        ("provider", "Provider"),
        ("member", "Member"),
    ):
        rule_id = f"format.text.{field_name}"
        value = dispute.get(field_name)
        if value is None or (isinstance(value, str) and not value.strip()):
            _record_rule(rule_counters, "SKIPPED", rule_id)
        elif not isinstance(value, str):
            _record_rule(rule_counters, "FAILED", rule_id)
            issues.append(
                ValidationIssue(
                    category=CATEGORY_FORMAT,
                    rule_id=rule_id,
                    field=field_name,
                    severity=SEVERITY_ERROR,
                    message=f"{label} must be text.",
                    dispute_value=value,
                    recommended_action=f"Provide {label} as text.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", rule_id)

    # 1. Date format validation
    date_fields = (
        ("serviceDate", "Date of Service"),
        ("receivedDate", "Received Date"),
        ("deadline", "Response Due Date"),
    )
    for field_name, label in date_fields:
        rule_id = f"format.date.{field_name}"
        val = dispute.get(field_name)
        if val is not None and _clean_str(val) != "":
            parsed = _parse_iso_date(val)
            if parsed is None:
                _record_rule(rule_counters, "FAILED", rule_id)
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        rule_id=rule_id,
                        field=field_name,
                        severity=SEVERITY_ERROR,
                        message=f"{label} '{val}' is not a valid date (expected YYYY-MM-DD or MM/DD/YYYY).",
                        dispute_value=val,
                        recommended_action="Correct date format to standard ISO YYYY-MM-DD.",
                    )
                )
            else:
                _record_rule(rule_counters, "PASSED", rule_id)
        else:
            _record_rule(rule_counters, "SKIPPED", rule_id)

    # 2. Financial amounts format validation
    for field_name, label in AMOUNT_FIELDS:
        rule_id = f"format.amount.{field_name}"
        val = dispute.get(field_name)
        if val is not None and _clean_str(val) != "":
            parsed_dec = _parse_decimal(val)
            if parsed_dec is None:
                _record_rule(rule_counters, "FAILED", rule_id)
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        rule_id=rule_id,
                        field=field_name,
                        severity=SEVERITY_ERROR,
                        message=f"{label} '{val}' is not a valid numeric amount.",
                        dispute_value=val,
                        recommended_action="Provide a valid numeric financial amount.",
                    )
                )
            elif parsed_dec < 0:
                _record_rule(rule_counters, "FAILED", rule_id)
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        rule_id=rule_id,
                        field=field_name,
                        severity=SEVERITY_ERROR,
                        message=f"{label} cannot be negative ({val}).",
                        dispute_value=val,
                        recommended_action="Ensure financial amounts are non-negative.",
                    )
                )
            else:
                _record_rule(rule_counters, "PASSED", rule_id)
        else:
            _record_rule(rule_counters, "SKIPPED", rule_id)

    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            for field_name, label in (
                ("claim_id", "Document Claim ID"),
                ("member_id", "Document Member ID"),
            ):
                rule_id = f"format.document.text.{field_name}"
                value = extracted.get(field_name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    _record_rule(rule_counters, "SKIPPED", rule_id)
                elif not isinstance(value, str):
                    _record_rule(rule_counters, "FAILED", rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=rule_id,
                            field=f"document.{field_name}",
                            severity=SEVERITY_ERROR,
                            message=f"{label} must be text.",
                            document_value=value,
                            recommended_action=f"Verify {label.lower()} in the source document.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", rule_id)

            references = code_reference_data or {}
            for code_system, field_name in (
                ("CARC", "carc_codes"),
                ("RARC", "rarc_codes"),
            ):
                codes = extracted.get(field_name)
                base_rule_id = f"format.document.{field_name}.entries"
                if codes is None:
                    _record_rule(rule_counters, "SKIPPED", base_rule_id)
                    if code_reference_status is not None:
                        code_reference_status[code_system] = {
                            "status": "NO_CODES_SUPPLIED",
                            "verification": (
                                "CONFIGURED_REFERENCE"
                                if code_system in references
                                else "NOT_CONFIGURED"
                            ),
                            "codes": [],
                        }
                    continue
                if not isinstance(codes, (list, tuple, set)):
                    _record_rule(rule_counters, "FAILED", base_rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=base_rule_id,
                            field=f"document.{field_name}",
                            severity=SEVERITY_ERROR,
                            message=f"Document {code_system} codes must be a list of text values.",
                            document_value=codes,
                            recommended_action=f"Verify {code_system} values in the source document.",
                        )
                    )
                    if code_reference_status is not None:
                        code_reference_status[code_system] = {
                            "status": "INVALID_CONTAINER",
                            "verification": (
                                "CONFIGURED_REFERENCE"
                                if code_system in references
                                else "NOT_CONFIGURED"
                            ),
                            "codes": [],
                        }
                    continue

                code_statuses: list[dict[str, str]] = []
                for index, code in enumerate(codes):
                    rule_id = f"format.document.{code_system.lower()}.{index}"
                    normalized = code.strip().upper() if isinstance(code, str) else ""
                    format_valid = bool(
                        normalized
                        and (
                            re.fullmatch(r"\d{1,3}", normalized)
                            if code_system == "CARC"
                            else re.fullmatch(r"[A-Z0-9]{2,5}", normalized)
                        )
                    )
                    if not format_valid:
                        _record_rule(rule_counters, "FAILED", rule_id)
                        issues.append(
                            ValidationIssue(
                                category=CATEGORY_FORMAT,
                                rule_id=rule_id,
                                field=f"document.{field_name}",
                                severity=SEVERITY_ERROR,
                                message=f"Document {code_system} code has an unsupported structure.",
                                document_value=code,
                                recommended_action=f"Verify the {code_system} value in its source document.",
                            )
                        )
                        code_statuses.append(
                            {"code": str(code), "status": "INVALID_FORMAT"}
                        )
                    elif code_system not in references:
                        _record_rule(rule_counters, "SKIPPED", rule_id)
                        code_statuses.append(
                            {"code": normalized, "status": "NOT_CONFIGURED"}
                        )
                    elif normalized not in references[code_system]:
                        _record_rule(rule_counters, "WARNING", rule_id)
                        issues.append(
                            ValidationIssue(
                                category=CATEGORY_FORMAT,
                                rule_id=rule_id,
                                field=f"document.{field_name}",
                                severity=SEVERITY_WARNING,
                                message=(
                                    f"Document {code_system} code is not present in the configured reference set."
                                ),
                                document_value=normalized,
                                recommended_action=(
                                    f"Confirm the {code_system} value against an approved payer reference source."
                                ),
                            )
                        )
                        code_statuses.append(
                            {
                                "code": normalized,
                                "status": "NOT_IN_CONFIGURED_REFERENCE",
                            }
                        )
                    else:
                        _record_rule(rule_counters, "PASSED", rule_id)
                        code_statuses.append(
                            {"code": normalized, "status": "REFERENCE_MATCH"}
                        )
                if code_reference_status is not None:
                    code_reference_status[code_system] = {
                        "status": (
                            "CHECKED"
                            if code_system in references
                            else "FORMAT_ONLY"
                        ),
                        "verification": (
                            "CONFIGURED_REFERENCE"
                            if code_system in references
                            else "NOT_CONFIGURED"
                        ),
                        "codes": code_statuses,
                    }

            document_date = extracted.get("service_date")
            date_rule_id = "format.document.date.service_date"
            if document_date is None or (
                isinstance(document_date, str) and not document_date.strip()
            ):
                _record_rule(rule_counters, "SKIPPED", date_rule_id)
            elif _parse_iso_date(document_date) is None:
                _record_rule(rule_counters, "FAILED", date_rule_id)
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_FORMAT,
                        rule_id=date_rule_id,
                        field="document.service_date",
                        severity=SEVERITY_ERROR,
                        message="Document service date is not a valid supported date.",
                        document_value=document_date,
                        recommended_action="Verify the service date in the source document.",
                    )
                )
            else:
                _record_rule(rule_counters, "PASSED", date_rule_id)

            for field_name, label in (
                ("billed_amount", "Billed amount"),
                ("allowed_amount", "Allowed amount"),
                ("paid_amount", "Paid amount"),
            ):
                rule_id = f"format.document.amount.{field_name}"
                value = extracted.get(field_name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    _record_rule(rule_counters, "SKIPPED", rule_id)
                    continue
                amount = _parse_decimal(value)
                if amount is None or amount < 0:
                    _record_rule(rule_counters, "FAILED", rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=rule_id,
                            field=f"document.{field_name}",
                            severity=SEVERITY_ERROR,
                            message=f"Document {label.lower()} must be a finite, non-negative amount with supported precision.",
                            document_value=value,
                            recommended_action=f"Verify {label.lower()} in the source document.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", rule_id)

    # 3. Diagnosis codes format validation
    claim_data = dispute.get("claim", {})
    if isinstance(claim_data, Mapping):
        dx_codes = claim_data.get("diagnosisCodes")
        if isinstance(dx_codes, (list, tuple, set)):
            if not dx_codes:
                _record_rule(rule_counters, "SKIPPED", "format.diagnosis_codes.entries")
            for index, code in enumerate(dx_codes):
                rule_id = f"format.diagnosis_code.{index}"
                code_str = _clean_str(code).upper()
                if not isinstance(code, str) or (
                    code_str and code_str != "U07.1" and not re.match(
                        DIAGNOSIS_CODE_PATTERN, code_str
                    )
                ):
                    _record_rule(rule_counters, "FAILED", rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=rule_id,
                            field="claim.diagnosisCodes",
                            severity=SEVERITY_ERROR,
                            message=f"Diagnosis code '{code}' does not match standard ICD-10-CM format.",
                            dispute_value=code,
                            recommended_action="Provide valid ICD-10-CM diagnosis codes.",
                        )
                    )
                elif code_str:
                    _record_rule(rule_counters, "PASSED", rule_id)
                else:
                    _record_rule(rule_counters, "SKIPPED", rule_id)
        elif dx_codes is not None:
            rule_id = "format.diagnosis_codes.entries"
            _record_rule(rule_counters, "FAILED", rule_id)
            issues.append(
                ValidationIssue(
                    category=CATEGORY_FORMAT,
                    rule_id=rule_id,
                    field="claim.diagnosisCodes",
                    severity=SEVERITY_ERROR,
                    message="Claim diagnosis codes must be provided as a list of text values.",
                    dispute_value=dx_codes,
                    recommended_action="Provide diagnosis codes as a list of text values.",
                )
            )
        else:
            _record_rule(rule_counters, "SKIPPED", "format.diagnosis_codes.available")

        proc_codes = claim_data.get("procedureCodes")
        if isinstance(proc_codes, (list, tuple, set)):
            if not proc_codes:
                _record_rule(rule_counters, "SKIPPED", "format.procedure_codes.entries")
            for index, code in enumerate(proc_codes):
                rule_id = f"format.procedure_code.{index}"
                code_str = _clean_str(code).upper()
                if not isinstance(code, str):
                    _record_rule(rule_counters, "FAILED", rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=rule_id,
                            field="claim.procedureCodes",
                            severity=SEVERITY_ERROR,
                            message="Procedure code entries must be text values.",
                            dispute_value=code,
                            recommended_action="Provide procedure codes as text values.",
                        )
                    )
                elif code_str and not re.match(PROCEDURE_CODE_PATTERN, code_str):
                    _record_rule(rule_counters, "WARNING", rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=rule_id,
                            field="claim.procedureCodes",
                            severity=SEVERITY_WARNING,
                            message=f"Procedure code '{code}' does not match standard 5-digit CPT or HCPCS format.",
                            dispute_value=code,
                            recommended_action="Verify CPT / HCPCS procedure codes.",
                        )
                    )
                elif code_str:
                    _record_rule(rule_counters, "PASSED", rule_id)
                else:
                    _record_rule(rule_counters, "SKIPPED", rule_id)
        elif proc_codes is not None:
            rule_id = "format.procedure_codes.entries"
            _record_rule(rule_counters, "FAILED", rule_id)
            issues.append(
                ValidationIssue(
                    category=CATEGORY_FORMAT,
                    rule_id=rule_id,
                    field="claim.procedureCodes",
                    severity=SEVERITY_ERROR,
                    message="Claim procedure codes must be provided as a list of text values.",
                    dispute_value=proc_codes,
                    recommended_action="Provide procedure codes as a list of text values.",
                )
            )
        else:
            _record_rule(rule_counters, "SKIPPED", "format.procedure_codes.available")
    else:
        if claim_data is None:
            _record_rule(rule_counters, "SKIPPED", "format.diagnosis_codes.available")
            _record_rule(rule_counters, "SKIPPED", "format.procedure_codes.available")
        else:
            rule_id = "format.claim.mapping"
            _record_rule(rule_counters, "FAILED", rule_id)
            issues.append(
                ValidationIssue(
                    category=CATEGORY_FORMAT,
                    rule_id=rule_id,
                    field="claim",
                    severity=SEVERITY_ERROR,
                    message="Nested claim data must be an object when provided.",
                    dispute_value=claim_data,
                    recommended_action="Provide claim details as an object.",
                )
            )

    # Validate document code values when extraction supplied them. These fields
    # remain optional; malformed supplied values must not silently pass.
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            for field_name, label, pattern, severity in (
                (
                    "diagnosis_codes",
                    "Diagnosis",
                    DIAGNOSIS_CODE_PATTERN,
                    SEVERITY_ERROR,
                ),
                (
                    "procedure_codes",
                    "Procedure",
                    PROCEDURE_CODE_PATTERN,
                    SEVERITY_WARNING,
                ),
            ):
                codes = extracted.get(field_name)
                base_rule_id = f"format.document.{field_name}.entries"
                if codes is None:
                    _record_rule(rule_counters, "SKIPPED", base_rule_id)
                    continue
                if not isinstance(codes, (list, tuple, set)):
                    _record_rule(rule_counters, "FAILED", base_rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id=base_rule_id,
                            field=f"document.{field_name}",
                            severity=SEVERITY_ERROR,
                            message=f"Document {label.lower()} codes must be provided as a list of text values.",
                            document_value=codes,
                            recommended_action=f"Verify document {label.lower()} codes in the source document.",
                        )
                    )
                    continue
                if not codes:
                    _record_rule(rule_counters, "SKIPPED", base_rule_id)
                    continue
                for index, code in enumerate(codes):
                    rule_id = f"format.document.{field_name[:-1]}.{index}"
                    code_str = _clean_str(code).upper()
                    is_valid = (
                        isinstance(code, str)
                        and bool(code_str)
                        and (
                            field_name != "diagnosis_codes"
                            or code_str == "U07.1"
                            or bool(re.match(pattern, code_str))
                        )
                        and (
                            field_name != "procedure_codes"
                            or bool(re.match(pattern, code_str))
                        )
                    )
                    if not is_valid:
                        outcome = "FAILED" if severity == SEVERITY_ERROR else "WARNING"
                        _record_rule(rule_counters, outcome, rule_id)
                        issues.append(
                            ValidationIssue(
                                category=CATEGORY_FORMAT,
                                rule_id=rule_id,
                                field=f"document.{field_name}",
                                severity=severity,
                                message=f"Document {label.lower()} code '{code}' does not match the supported format.",
                                document_value=code,
                                recommended_action=f"Verify document {label.lower()} code in the source document.",
                            )
                        )
                    else:
                        _record_rule(rule_counters, "PASSED", rule_id)

    # 4. Document NPI format validation
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            doc_npi = extracted.get("provider_id")
            if doc_npi:
                if not re.match(r"^\d{10}$", _clean_str(doc_npi)):
                    _record_rule(rule_counters, "WARNING", "format.document.provider_npi")
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_FORMAT,
                            rule_id="format.document.provider_npi",
                            field="document.provider_id",
                            severity=SEVERITY_WARNING,
                            message=f"Document Provider ID / NPI '{doc_npi}' is not 10 digits.",
                            document_value=doc_npi,
                            recommended_action="Verify provider National Provider Identifier (NPI).",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", "format.document.provider_npi")
            else:
                _record_rule(rule_counters, "SKIPPED", "format.document.provider_npi")
        else:
            _record_rule(rule_counters, "SKIPPED", "format.document.provider_npi")
    else:
        _record_rule(rule_counters, "SKIPPED", "format.document.provider_npi")

    return issues


def validate_consistency(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    clock: Optional[date] = None,
    rule_counters: RuleCounters | None = None,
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
            _record_rule(rule_counters, "FAILED", "consistency.received_on_or_after_service")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONSISTENCY,
                    rule_id="consistency.received_on_or_after_service",
                    field="receivedDate",
                    severity=SEVERITY_ERROR,
                    message=f"Received date ({received_date}) cannot be before the service date ({service_date}).",
                    dispute_value=str(received_date),
                    recommended_action="Correct received date or service date timeline.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", "consistency.received_on_or_after_service")
    else:
        _record_rule(rule_counters, "SKIPPED", "consistency.received_on_or_after_service")

    if received_date and deadline:
        if deadline < received_date:
            _record_rule(rule_counters, "WARNING", "consistency.deadline_on_or_after_received")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONSISTENCY,
                    rule_id="consistency.deadline_on_or_after_received",
                    field="deadline",
                    severity=SEVERITY_WARNING,
                    message=f"Dispute deadline ({deadline}) is prior to the received date ({received_date}).",
                    dispute_value=str(deadline),
                    recommended_action="Review dispute deadline calculation.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", "consistency.deadline_on_or_after_received")
    else:
        _record_rule(rule_counters, "SKIPPED", "consistency.deadline_on_or_after_received")

    if service_date and service_date > current_date:
        _record_rule(rule_counters, "WARNING", "consistency.service_date_not_future")
        issues.append(
            ValidationIssue(
                category=CATEGORY_CONSISTENCY,
                rule_id="consistency.service_date_not_future",
                field="serviceDate",
                severity=SEVERITY_WARNING,
                message=f"Service date ({service_date}) is in the future relative to current date ({current_date}).",
                dispute_value=str(service_date),
                recommended_action="Verify whether service date was entered correctly.",
            )
        )
    elif service_date:
        _record_rule(rule_counters, "PASSED", "consistency.service_date_not_future")
    else:
        _record_rule(rule_counters, "SKIPPED", "consistency.service_date_not_future")

    # 2. Document vs Dispute cross-source consistency
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            doc_claim_id = _clean_str(extracted.get("claim_id"))
            disp_claim_id = _clean_str(dispute.get("claimId"))
            if doc_claim_id and disp_claim_id:
                if doc_claim_id.casefold() != disp_claim_id.casefold():
                    _record_rule(rule_counters, "FAILED", "consistency.claim_id_matches_document")
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONSISTENCY,
                            rule_id="consistency.claim_id_matches_document",
                            field="claimId",
                            severity=SEVERITY_ERROR,
                            message=f"Dispute claim ID '{disp_claim_id}' does not match document claim ID '{doc_claim_id}'.",
                            dispute_value=disp_claim_id,
                            document_value=doc_claim_id,
                            recommended_action="Ensure the uploaded document corresponds to the submitted claim ID.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", "consistency.claim_id_matches_document")
            else:
                _record_rule(rule_counters, "SKIPPED", "consistency.claim_id_matches_document")

            doc_service_date = _parse_iso_date(extracted.get("service_date"))
            if doc_service_date and service_date:
                if doc_service_date != service_date:
                    _record_rule(rule_counters, "FAILED", "consistency.service_date_matches_document")
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONSISTENCY,
                            rule_id="consistency.service_date_matches_document",
                            field="serviceDate",
                            severity=SEVERITY_ERROR,
                            message=f"Dispute service date ({service_date}) does not match document service date ({doc_service_date}).",
                            dispute_value=str(service_date),
                            document_value=str(doc_service_date),
                            recommended_action="Confirm correct date of service from claim documentation.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", "consistency.service_date_matches_document")
            else:
                _record_rule(rule_counters, "SKIPPED", "consistency.service_date_matches_document")
        else:
            _record_rule(rule_counters, "SKIPPED", "consistency.claim_id_matches_document")
            _record_rule(rule_counters, "SKIPPED", "consistency.service_date_matches_document")
    else:
        _record_rule(rule_counters, "SKIPPED", "consistency.claim_id_matches_document")
        _record_rule(rule_counters, "SKIPPED", "consistency.service_date_matches_document")

    return issues


def validate_conflicts(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    reconciliation_result: Optional[Mapping[str, Any]] = None,
    rule_counters: RuleCounters | None = None,
) -> list[ValidationIssue]:
    """Validate internal financial logic, balance equations, and cross-source conflicts."""
    issues: list[ValidationIssue] = []
    reconciliation_comparisons = (
        reconciliation_result.get("comparisons", {})
        if isinstance(reconciliation_result, Mapping)
        else {}
    )

    def has_unresolved_document_value(field_name: str) -> bool:
        if not isinstance(reconciliation_comparisons, Mapping):
            return False
        comparison = reconciliation_comparisons.get(field_name)
        if not isinstance(comparison, Mapping):
            return False
        outcome = comparison.get("reconciliation_status", comparison.get("status"))
        return outcome in {
            "CONFLICTING_DOCUMENT_VALUES",
            "MISSING_IN_DOCUMENT",
            "INVALID_VALUE",
        }

    disputed_amt = _parse_decimal(dispute.get("amount"))
    billed_amt = _parse_decimal(dispute.get("billedAmount"))
    allowed_amt = _parse_decimal(dispute.get("allowedAmount"))
    paid_amt = _parse_decimal(dispute.get("paidAmount"))

    # 1. Dispute internal financial logic (only if positive finite numbers)
    if billed_amt is not None and billed_amt >= 0 and disputed_amt is not None and disputed_amt >= 0:
        if disputed_amt > billed_amt:
            _record_rule(rule_counters, "FAILED", "conflict.dispute_amount_not_above_billed")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.dispute_amount_not_above_billed",
                    field="amount",
                    severity=SEVERITY_ERROR,
                    message=f"Disputed amount (${disputed_amt:,.2f}) exceeds total billed amount (${billed_amt:,.2f}).",
                    dispute_value=str(disputed_amt),
                    recommended_action="Ensure dispute amount does not exceed total claim charges.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", "conflict.dispute_amount_not_above_billed")
    else:
        _record_rule(rule_counters, "SKIPPED", "conflict.dispute_amount_not_above_billed")

    if billed_amt is not None and billed_amt >= 0 and allowed_amt is not None and allowed_amt >= 0:
        if allowed_amt > billed_amt:
            _record_rule(rule_counters, "FAILED", "conflict.allowed_amount_not_above_billed")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.allowed_amount_not_above_billed",
                    field="allowedAmount",
                    severity=SEVERITY_ERROR,
                    message=f"Allowed amount (${allowed_amt:,.2f}) exceeds billed amount (${billed_amt:,.2f}).",
                    dispute_value=str(allowed_amt),
                    recommended_action="Verify allowed fee schedule against billed line items.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", "conflict.allowed_amount_not_above_billed")
    else:
        _record_rule(rule_counters, "SKIPPED", "conflict.allowed_amount_not_above_billed")

    if billed_amt is not None and billed_amt >= 0 and paid_amt is not None and paid_amt >= 0:
        if paid_amt > billed_amt:
            _record_rule(rule_counters, "FAILED", "conflict.paid_amount_not_above_billed")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.paid_amount_not_above_billed",
                    field="paidAmount",
                    severity=SEVERITY_ERROR,
                    message=f"Paid amount (${paid_amt:,.2f}) exceeds billed amount (${billed_amt:,.2f}).",
                    dispute_value=str(paid_amt),
                    recommended_action="Verify payer payment remittance against total billed amount.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", "conflict.paid_amount_not_above_billed")
    else:
        _record_rule(rule_counters, "SKIPPED", "conflict.paid_amount_not_above_billed")

    # 2. Document extracted financial comparison conflicts
    if document_result and isinstance(document_result, Mapping):
        extracted = document_result.get("extracted_fields", {})
        if isinstance(extracted, Mapping):
            doc_billed = _parse_decimal(extracted.get("billed_amount"))
            if has_unresolved_document_value("billed_amount"):
                _record_rule(rule_counters, "SKIPPED", "conflict.billed_amount_matches_document")
            elif billed_amt is not None and billed_amt >= 0 and doc_billed is not None and doc_billed >= 0:
                if abs(billed_amt - doc_billed) > Decimal("0.01"):
                    _record_rule(rule_counters, "FAILED", "conflict.billed_amount_matches_document")
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            rule_id="conflict.billed_amount_matches_document",
                            field="billedAmount",
                            severity=SEVERITY_ERROR,
                            message=f"Dispute billed amount (${billed_amt:,.2f}) conflicts with document billed amount (${doc_billed:,.2f}).",
                            dispute_value=str(billed_amt),
                            document_value=str(doc_billed),
                            recommended_action="Reconcile billing discrepancy between dispute submission and document.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", "conflict.billed_amount_matches_document")
            else:
                _record_rule(rule_counters, "SKIPPED", "conflict.billed_amount_matches_document")

            doc_allowed = _parse_decimal(extracted.get("allowed_amount"))
            if has_unresolved_document_value("allowed_amount"):
                _record_rule(rule_counters, "SKIPPED", "conflict.allowed_amount_matches_document")
            elif allowed_amt is not None and doc_allowed is not None:
                if abs(allowed_amt - doc_allowed) > Decimal("0.01"):
                    _record_rule(rule_counters, "WARNING", "conflict.allowed_amount_matches_document")
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            rule_id="conflict.allowed_amount_matches_document",
                            field="allowedAmount",
                            severity=SEVERITY_WARNING,
                            message=f"Dispute allowed amount (${allowed_amt:,.2f}) differs from document allowed amount (${doc_allowed:,.2f}).",
                            dispute_value=str(allowed_amt),
                            document_value=str(doc_allowed),
                            recommended_action="Verify allowable charges across explanation of benefits.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", "conflict.allowed_amount_matches_document")
            else:
                _record_rule(rule_counters, "SKIPPED", "conflict.allowed_amount_matches_document")

            doc_paid = _parse_decimal(extracted.get("paid_amount"))
            if has_unresolved_document_value("paid_amount"):
                _record_rule(rule_counters, "SKIPPED", "conflict.paid_amount_matches_document")
            elif paid_amt is not None and doc_paid is not None:
                if abs(paid_amt - doc_paid) > Decimal("0.01"):
                    _record_rule(rule_counters, "WARNING", "conflict.paid_amount_matches_document")
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            rule_id="conflict.paid_amount_matches_document",
                            field="paidAmount",
                            severity=SEVERITY_WARNING,
                            message=f"Dispute paid amount (${paid_amt:,.2f}) differs from document paid amount (${doc_paid:,.2f}).",
                            dispute_value=str(paid_amt),
                            document_value=str(doc_paid),
                            recommended_action="Confirm actual provider remittance payment.",
                        )
                    )
                else:
                    _record_rule(rule_counters, "PASSED", "conflict.paid_amount_matches_document")
            else:
                _record_rule(rule_counters, "SKIPPED", "conflict.paid_amount_matches_document")

        else:
            _record_rule(rule_counters, "SKIPPED", "conflict.billed_amount_matches_document")
            _record_rule(rule_counters, "SKIPPED", "conflict.allowed_amount_matches_document")
            _record_rule(rule_counters, "SKIPPED", "conflict.paid_amount_matches_document")

        # Check if PY-02 flagged conflicts or manual review requirement
        if document_result.get("review_required") is True:
            _record_rule(rule_counters, "WARNING", "conflict.document_review_not_required")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.document_review_not_required",
                    field="document_review",
                    severity=SEVERITY_WARNING,
                    message="Supporting document intelligence flagged manual review requirement.",
                    document_value=document_result.get("status"),
                    recommended_action="Review document extraction audit details in PY-02.",
                )
            )
        else:
            _record_rule(rule_counters, "PASSED", "conflict.document_review_not_required")
    else:
        _record_rule(rule_counters, "SKIPPED", "conflict.billed_amount_matches_document")
        _record_rule(rule_counters, "SKIPPED", "conflict.allowed_amount_matches_document")
        _record_rule(rule_counters, "SKIPPED", "conflict.paid_amount_matches_document")
        _record_rule(rule_counters, "SKIPPED", "conflict.document_review_not_required")

    # 3. Reconciliation result integration check
    if reconciliation_result and isinstance(reconciliation_result, Mapping):
        recon_status = reconciliation_result.get("status")
        if recon_status == "DISCREPANCIES_FOUND":
            _record_rule(rule_counters, "FAILED", "conflict.reconciliation_acceptable")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.reconciliation_acceptable",
                    field="reconciliation",
                    severity=SEVERITY_ERROR,
                    message="PY-03 Claim Reconciliation detected field discrepancies between dispute and document.",
                    dispute_value=recon_status,
                    recommended_action="Resolve reconciliation discrepancies prior to Pre-IDR settlement.",
                )
            )
        elif recon_status == "INVALID_DATA":
            _record_rule(rule_counters, "FAILED", "conflict.reconciliation_acceptable")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.reconciliation_acceptable",
                    field="reconciliation",
                    severity=SEVERITY_ERROR,
                    message="PY-03 Claim Reconciliation reported invalid upstream data.",
                    dispute_value=recon_status,
                    recommended_action="Correct invalid claim or document data before continuing.",
                )
            )
        elif recon_status in ("DOCUMENT_REVIEW_REQUIRED", "INSUFFICIENT_DATA"):
            _record_rule(rule_counters, "WARNING", "conflict.reconciliation_acceptable")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.reconciliation_acceptable",
                    field="reconciliation",
                    severity=SEVERITY_WARNING,
                    message=f"PY-03 Claim Reconciliation completed with status '{recon_status}'.",
                    dispute_value=recon_status,
                    recommended_action="Check reconciliation comparison breakdown.",
                )
            )
        elif (
            recon_status == "RECONCILED"
            and reconciliation_result.get("review_required") is not True
        ):
            _record_rule(rule_counters, "PASSED", "conflict.reconciliation_acceptable")
        elif recon_status == "RECONCILED":
            _record_rule(rule_counters, "WARNING", "conflict.reconciliation_acceptable")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.reconciliation_acceptable",
                    field="reconciliation",
                    severity=SEVERITY_WARNING,
                    message="PY-03 marked the reconciliation as requiring review.",
                    dispute_value=recon_status,
                    recommended_action="Resolve the PY-03 review findings before proceeding.",
                )
            )
        else:
            _record_rule(rule_counters, "WARNING", "conflict.reconciliation_acceptable")
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id="conflict.reconciliation_acceptable",
                    field="reconciliation",
                    severity=SEVERITY_WARNING,
                    message="PY-03 Claim Reconciliation reported an unknown or missing status.",
                    dispute_value=recon_status,
                    recommended_action="Verify the PY-03 reconciliation result before proceeding.",
                )
            )

        comparisons = reconciliation_result.get("comparisons")
        if comparisons is not None and not isinstance(comparisons, Mapping):
            rule_id = "conflict.reconciliation.comparisons_structure"
            _record_rule(rule_counters, "WARNING", rule_id)
            issues.append(
                ValidationIssue(
                    category=CATEGORY_CONFLICT,
                    rule_id=rule_id,
                    field="reconciliation.comparisons",
                    severity=SEVERITY_WARNING,
                    message="PY-03 comparison details are not in the expected object format.",
                    dispute_value=comparisons,
                    recommended_action="Verify the PY-03 comparison breakdown before proceeding.",
                )
            )
        elif isinstance(comparisons, Mapping):
            for field_name, comparison in comparisons.items():
                rule_id = f"conflict.reconciliation.field.{field_name}"
                if not isinstance(comparison, Mapping):
                    _record_rule(rule_counters, "WARNING", rule_id)
                    issues.append(
                        ValidationIssue(
                            category=CATEGORY_CONFLICT,
                            rule_id=rule_id,
                            field=f"reconciliation.{field_name}",
                            severity=SEVERITY_WARNING,
                            message="PY-03 comparison details are malformed.",
                            dispute_value=comparison,
                            recommended_action="Verify this field's PY-03 comparison before proceeding.",
                        )
                    )
                    continue

                outcome = comparison.get(
                    "reconciliation_status",
                    comparison.get("status"),
                )
                if outcome == "MATCH":
                    _record_rule(rule_counters, "PASSED", rule_id)
                    continue
                if outcome == "NOT_COMPARABLE":
                    _record_rule(rule_counters, "SKIPPED", rule_id)
                    continue

                if outcome in ("MISMATCH", "INVALID_VALUE"):
                    severity = SEVERITY_ERROR
                    rule_outcome = "FAILED"
                    message = comparison.get("explanation") or (
                        f"PY-03 reported {outcome} for {field_name}."
                    )
                    action = "Resolve this field discrepancy before proceeding."
                elif outcome in (
                    "MISSING_IN_CLAIM",
                    "MISSING_IN_DOCUMENT",
                    "CONFLICTING_DOCUMENT_VALUES",
                    "NOT_AVAILABLE",
                ):
                    severity = SEVERITY_WARNING
                    rule_outcome = "WARNING"
                    message = comparison.get("explanation") or (
                        f"PY-03 could not confirm {field_name} ({outcome})."
                    )
                    action = "Review the missing or conflicting source information."
                else:
                    severity = SEVERITY_WARNING
                    rule_outcome = "WARNING"
                    message = comparison.get("explanation") or (
                        f"PY-03 reported an unknown outcome for {field_name}."
                    )
                    action = "Verify this field's PY-03 comparison before proceeding."

                _record_rule(rule_counters, rule_outcome, rule_id)
                issues.append(
                    ValidationIssue(
                        category=CATEGORY_CONFLICT,
                        rule_id=rule_id,
                        field=f"reconciliation.{field_name}",
                        severity=severity,
                        message=message,
                        dispute_value=comparison.get(
                            "claim_value",
                            comparison.get("dispute_value"),
                        ),
                        document_value=comparison.get("document_value"),
                        recommended_action=action,
                        details=dict(comparison),
                    )
                )
    else:
        _record_rule(rule_counters, "SKIPPED", "conflict.reconciliation_acceptable")

    return issues


def validate_dispute_package(
    dispute: Mapping[str, Any],
    document_result: Optional[Mapping[str, Any]] = None,
    reconciliation_result: Optional[Mapping[str, Any]] = None,
    clock: Optional[date] = None,
    code_reference_data: Mapping[str, frozenset[str]] | None = None,
) -> ValidationPackageResult:
    """
    Execute full data validation across the dispute package.
    Evaluates Completeness, Formats, Consistency, and Conflicts.
    """
    if not isinstance(dispute, Mapping):
        raise TypeError("dispute must be a mapping dictionary")

    all_issues: list[ValidationIssue] = []
    rule_counters = RuleCounters()
    references = (
        load_code_reference_data()
        if code_reference_data is None
        else code_reference_data
    )
    code_reference_status: dict[str, Any] = {}

    # Run the 4 pillars of validation
    all_issues.extend(
        validate_completeness(
            dispute,
            document_result,
            reconciliation_result,
            rule_counters,
        )
    )
    all_issues.extend(
        validate_formats(
            dispute,
            document_result,
            rule_counters,
            references,
            code_reference_status,
        )
    )
    all_issues.extend(
        validate_consistency(
            dispute,
            document_result,
            clock=clock,
            rule_counters=rule_counters,
        )
    )
    all_issues.extend(
        validate_conflicts(
            dispute,
            document_result,
            reconciliation_result,
            rule_counters,
        )
    )

    # Categorize and summarize
    error_count = sum(1 for i in all_issues if i.severity == SEVERITY_ERROR)
    warning_count = sum(1 for i in all_issues if i.severity == SEVERITY_WARNING)
    if (
        rule_counters.outcomes.count("FAILED") != error_count
        or rule_counters.outcomes.count("WARNING") != warning_count
    ):
        raise RuntimeError("Validation rule counters do not match emitted findings.")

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
    has_invalid_reconciliation = any(
        i.rule_id == "conflict.reconciliation_acceptable"
        and i.dispute_value == "INVALID_DATA"
        for i in all_issues
    )

    if has_completeness_errors:
        status = STATUS_INCOMPLETE
    elif has_format_errors or has_consistency_errors or has_invalid_reconciliation:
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
            "rule_id": issue.rule_id,
            "field": issue.field,
            "severity": issue.severity,
            "message": issue.message,
            "dispute_value": issue.dispute_value,
            "document_value": issue.document_value,
            "recommended_action": issue.recommended_action,
            "details": issue.details,
        }
        if issue.category in issues_by_category:
            issues_by_category[issue.category].append(issue_dict)

        if issue.recommended_action and issue.recommended_action not in recommended_actions_set:
            recommended_actions_set.append(issue.recommended_action)

    summary = rule_counters.summary()

    return ValidationPackageResult(
        status=status,
        is_valid=is_valid,
        review_required=review_required,
        summary=summary,
        issues=tuple(all_issues),
        issues_by_category=issues_by_category,
        recommended_actions=tuple(recommended_actions_set),
        rule_results=tuple(rule_counters.outcomes),
        rule_details=tuple(rule_counters.details),
        code_reference_status=code_reference_status,
    )
