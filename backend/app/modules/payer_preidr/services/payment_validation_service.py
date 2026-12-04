"""Deterministic claim-level financial validation for PY-06."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
import json
from math import isfinite
import os
from typing import Any

from .financial_amount_service import (
    FinancialAmountError,
    decimal_safe_json_value,
    parse_financial_amount,
)
from .carc_rarc_service import interpret_reason_codes


COMPARISON_TOLERANCE = Decimal("0.01")

_DISPUTE_FIELDS = {
    "disputed_amount": ("amount", "dispute.amount"),
    "billed_amount": ("billedAmount", "dispute.billedAmount"),
    "allowed_amount": ("allowedAmount", "dispute.allowedAmount"),
    "paid_amount": ("paidAmount", "dispute.paidAmount"),
    "adjustments": ("adjustments", "dispute.adjustments"),
    "member_responsibility": (
        "memberResponsibility",
        "dispute.memberResponsibility",
    ),
}
_DOCUMENT_FIELDS = {
    "billed_amount": ("billed_amount", "document_result.extracted_fields.billed_amount"),
    "allowed_amount": ("allowed_amount", "document_result.extracted_fields.allowed_amount"),
    "paid_amount": ("paid_amount", "document_result.extracted_fields.paid_amount"),
    "adjustments": (
        "adjustment_amount",
        "document_result.extracted_fields.adjustment_amount",
    ),
}
_COMPARABLE_FIELDS = ("billed_amount", "allowed_amount", "paid_amount")
_FIELD_ALIASES = {
    "amount": "disputed_amount",
    "disputed_amount": "disputed_amount",
    "billedamount": "billed_amount",
    "billed_amount": "billed_amount",
    "allowedamount": "allowed_amount",
    "allowed_amount": "allowed_amount",
    "paidamount": "paid_amount",
    "paid_amount": "paid_amount",
    "adjustments": "adjustments",
    "adjustmentamount": "adjustments",
    "adjustment_amount": "adjustments",
    "memberresponsibility": "member_responsibility",
    "member_responsibility": "member_responsibility",
}


def load_payment_validation_config(
    raw_config: str | None = None,
) -> dict[str, Any]:
    """Load optional payer-specific rules without assuming a policy by default."""
    raw = raw_config
    if raw is None:
        raw = os.getenv("PREIDR_PAYMENT_RULES_JSON", "{}")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("PREIDR_PAYMENT_RULES_JSON must be valid JSON.") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError("PREIDR_PAYMENT_RULES_JSON must be a JSON object.")
    tolerance_raw = parsed.get("comparison_tolerance", str(COMPARISON_TOLERANCE))
    try:
        tolerance = parse_financial_amount(tolerance_raw)
    except FinancialAmountError as exc:
        raise ValueError("Payment comparison tolerance must be a finite amount.") from exc
    if tolerance is None or tolerance < 0:
        raise ValueError("Payment comparison tolerance cannot be negative.")
    paid_not_above_allowed = parsed.get("paid_must_not_exceed_allowed")
    if paid_not_above_allowed is not None and not isinstance(
        paid_not_above_allowed, bool
    ):
        raise ValueError(
            "paid_must_not_exceed_allowed must be true, false, or omitted."
        )
    interpret_codes = parsed.get("interpret_reason_codes")
    if interpret_codes is not None and not isinstance(interpret_codes, bool):
        raise ValueError("interpret_reason_codes must be true, false, or omitted.")
    unknown_keys = set(parsed) - {
        "comparison_tolerance",
        "paid_must_not_exceed_allowed",
        "interpret_reason_codes",
    }
    if unknown_keys:
        raise ValueError(
            "PREIDR_PAYMENT_RULES_JSON contains unsupported configuration keys."
        )
    return {
        "comparison_tolerance": tolerance,
        "paid_must_not_exceed_allowed": paid_not_above_allowed,
        "interpret_reason_codes": interpret_codes,
    }
_POLICY_DEPENDENT_PY04_RULES = {
    "conflict.dispute_amount_not_above_billed",
    "conflict.allowed_amount_not_above_billed",
    "conflict.paid_amount_not_above_billed",
}
_POLICY_BOUND_PY04_RULES = {
    "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED":
        "conflict.dispute_amount_not_above_billed",
    "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED":
        "conflict.allowed_amount_not_above_billed",
    "PAYMENT_PAID_NOT_GREATER_THAN_BILLED":
        "conflict.paid_amount_not_above_billed",
}


def _original_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float) and not isfinite(value):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _parse_amount(value: Any) -> tuple[Decimal | None, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    try:
        amount = parse_financial_amount(value, allow_negative=True)
    except FinancialAmountError as exc:
        return None, exc.code
    if amount is not None and amount < 0:
        return amount, "NEGATIVE"
    return amount, None


def _decimal_text(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _canonical_field(value: Any) -> str | None:
    field = str(value or "").strip().split(".")[-1]
    return _FIELD_ALIASES.get(field.replace(" ", "").casefold())


def _validation_issues(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    candidates: list[Any] = []
    issues = result.get("issues", [])
    if isinstance(issues, Sequence) and not isinstance(issues, (str, bytes)):
        candidates.extend(issues)
    categorized = result.get("issues_by_category", {})
    if isinstance(categorized, Mapping):
        for category_issues in categorized.values():
            if isinstance(category_issues, Sequence) and not isinstance(
                category_issues, (str, bytes)
            ):
                candidates.extend(category_issues)

    unique: list[Mapping[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for issue in candidates:
        if not isinstance(issue, Mapping):
            continue
        key = tuple(
            str(issue.get(name) or "")
            for name in ("rule_id", "field", "severity", "message")
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


def _only_policy_dependent_validation_errors(result: Mapping[str, Any]) -> bool:
    errors = [
        issue
        for issue in _validation_issues(result)
        if str(issue.get("severity", "")).upper() == "ERROR"
    ]
    return bool(errors) and all(
        issue.get("rule_id") in _POLICY_DEPENDENT_PY04_RULES
        for issue in errors
    )


def _document_field_conflict(
    field_name: str,
    document_result: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    field_conflicts = document_result.get("field_conflicts", [])
    if not isinstance(field_conflicts, Sequence) or isinstance(
        field_conflicts, (str, bytes)
    ):
        return None
    for conflict in field_conflicts:
        if not isinstance(conflict, Mapping):
            continue
        conflict_field = conflict.get("field_name", conflict.get("field"))
        if _canonical_field(conflict_field) == field_name:
            return conflict
    return None


def _has_conflicting_document_value(
    field_name: str,
    document_result: Mapping[str, Any],
    reconciliation_result: Mapping[str, Any],
) -> bool:
    if _document_field_conflict(field_name, document_result) is not None:
        return True
    comparisons = reconciliation_result.get("comparisons", {})
    if not isinstance(comparisons, Mapping):
        return False
    comparison = comparisons.get(field_name)
    return (
        isinstance(comparison, Mapping)
        and comparison.get(
            "reconciliation_status",
            comparison.get("status"),
        )
        == "CONFLICTING_DOCUMENT_VALUES"
    )


def _reconciliation_field_status(
    field_name: str,
    reconciliation_result: Mapping[str, Any],
) -> str | None:
    comparisons = reconciliation_result.get("comparisons", {})
    if not isinstance(comparisons, Mapping):
        return None
    comparison = comparisons.get(field_name)
    if not isinstance(comparison, Mapping):
        return None
    return comparison.get("reconciliation_status") or comparison.get("status")


def _upstream_findings(
    field_name: str,
    reconciliation_result: Mapping[str, Any],
    validation_result: Mapping[str, Any],
    document_result: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_finding(finding: dict[str, Any]) -> None:
        key = (
            str(finding.get("agent_id")),
            str(finding.get("message")),
            str(finding.get("status")),
        )
        if key not in seen:
            seen.add(key)
            findings.append(finding)

    comparisons = reconciliation_result.get("comparisons", {})
    if isinstance(comparisons, Mapping):
        reconciliation_item = comparisons.get(field_name)
        if isinstance(reconciliation_item, Mapping):
            reconciliation_status = (
                reconciliation_item.get("reconciliation_status")
                or reconciliation_item.get("status")
            )
            status_by_reconciliation = {
                "MISMATCH": ("REVIEW_REQUIRED", "WARNING"),
                "INVALID_VALUE": ("ERROR", "ERROR"),
                "CONFLICTING_DOCUMENT_VALUES": ("REVIEW_REQUIRED", "WARNING"),
                "MISSING_IN_CLAIM": ("INCOMPLETE", "WARNING"),
                "MISSING_IN_DOCUMENT": ("INCOMPLETE", "WARNING"),
                "NOT_AVAILABLE": ("INCOMPLETE", "WARNING"),
            }
            status_info = status_by_reconciliation.get(reconciliation_status)
            if status_info is not None:
                status, severity = status_info
                add_finding(
                    {
                        "agent_id": "PY-03",
                        "field": field_name,
                        "status": status,
                        "severity": severity,
                        "reconciliation_status": reconciliation_status,
                        "message": reconciliation_item.get("explanation")
                        or "PY-03 reported a financial comparison finding.",
                        "details": decimal_safe_json_value(
                            dict(reconciliation_item)
                        ),
                        "evidence": decimal_safe_json_value(
                            reconciliation_item.get("evidence")
                        ),
                        "source_document": reconciliation_item.get("source_document"),
                        "candidate_values": decimal_safe_json_value(
                            reconciliation_item.get("document_candidates")
                        ),
                    }
                )

    if document_result is not None:
        conflict = _document_field_conflict(field_name, document_result)
        if conflict is not None:
            add_finding(
                {
                    "agent_id": "PY-02",
                    "field": field_name,
                    "status": "REVIEW_REQUIRED",
                    "severity": "WARNING",
                    "message": "PY-02 reported conflicting document values.",
                    "details": decimal_safe_json_value(dict(conflict)),
                    "evidence": decimal_safe_json_value(conflict.get("evidence")),
                    "source_document": conflict.get(
                        "source_document",
                        document_result.get("filename"),
                    ),
                    "candidate_values": decimal_safe_json_value(
                        conflict.get("candidate_values")
                    ),
                }
            )

    for issue in _validation_issues(validation_result):
        issue_field = _canonical_field(issue.get("field"))
        if issue_field != field_name:
            continue
        message = str(issue.get("message") or "PY-04 reported a financial finding.")
        severity = str(issue.get("severity") or "WARNING").upper()
        rule_id = issue.get("rule_id")
        policy_dependent = (
            severity == "ERROR"
            and rule_id in _POLICY_DEPENDENT_PY04_RULES
        )
        status = (
            "REVIEW_REQUIRED"
            if policy_dependent
            else "INCOMPLETE"
            if "missing" in message.casefold()
            else severity
        )
        add_finding(
            {
                "agent_id": "PY-04",
                "field": issue.get("field"),
                "status": status,
                "severity": "WARNING" if policy_dependent else severity,
                "source_severity": severity,
                "rule_id": rule_id,
                "policy_dependent": policy_dependent,
                "message": message,
                "details": decimal_safe_json_value(dict(issue)),
                "evidence": decimal_safe_json_value(
                    issue.get("details", {}).get("evidence")
                    if isinstance(issue.get("details"), Mapping)
                    else None
                ),
            }
        )
    return findings


def _issue(
    rule_id: str,
    field_name: str,
    source_fields: list[str],
    original_values: Mapping[str, Any],
    expected_condition: str,
    actual_result: str,
    severity: str,
    explanation: str,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "field_name": field_name,
        "source_fields": source_fields,
        "original_values": dict(original_values),
        "expected_condition": expected_condition,
        "actual_result": actual_result,
        "severity": severity,
        "explanation": explanation,
    }


def _upstream_status_outcome(
    agent_id: str,
    result: Mapping[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    raw_status = result.get("status")
    status = raw_status.strip().upper() if isinstance(raw_status, str) else ""
    policy_dependent_invalid = False

    if agent_id == "PY-03":
        if status in {"INVALID_DATA", "FAILED"}:
            outcome = "FAILED"
        elif status == "INSUFFICIENT_DATA":
            outcome = "INCOMPLETE"
        elif status in {"DISCREPANCIES_FOUND", "DOCUMENT_REVIEW_REQUIRED"}:
            outcome = "REVIEW_REQUIRED"
        elif status == "RECONCILED" and result.get("review_required") is not True:
            outcome = "PASSED"
        else:
            outcome = "REVIEW_REQUIRED"
    else:
        policy_dependent_invalid = (
            status == "INVALID"
            and _only_policy_dependent_validation_errors(result)
        )
        if status in {"INVALID", "FAILED"}:
            outcome = "REVIEW_REQUIRED" if policy_dependent_invalid else "FAILED"
        elif status == "INCOMPLETE":
            outcome = "INCOMPLETE"
        elif status in {"CONFLICTS_DETECTED", "REVIEW_REQUIRED"}:
            outcome = "REVIEW_REQUIRED"
        elif (
            status == "VALID"
            and result.get("is_valid") is not False
            and result.get("review_required") is not True
        ):
            outcome = "PASSED"
        else:
            outcome = "REVIEW_REQUIRED"

    if outcome == "PASSED":
        return outcome, None

    severity = "ERROR" if outcome == "FAILED" else "WARNING"
    source_field = (
        "reconciliation_result.status"
        if agent_id == "PY-03"
        else "validation_result.status"
    )
    return outcome, _issue(
        rule_id=f"UPSTREAM_{agent_id}_STATUS",
        field_name=f"{agent_id.lower()}_status",
        source_fields=[source_field],
        original_values={source_field: raw_status},
        expected_condition=(
            "Resolve the policy-dependent amount finding through review."
            if agent_id == "PY-04" and policy_dependent_invalid
            else "A successful upstream result with no review requirement."
        ),
        actual_result=status or "NOT_REPORTED",
        severity=severity,
        explanation=(
            (
                "PY-04 returned INVALID only for amount relationships without a "
                "defined payer-specific policy; PY-06 preserves those findings "
                "and routes them for review."
                if agent_id == "PY-04" and policy_dependent_invalid
                else f"{agent_id} returned {outcome}; payment validation cannot "
                "pass until that upstream result is resolved."
            )
        ),
    )


def _requires_upstream_review(findings: Sequence[Mapping[str, Any]]) -> bool:
    return any(finding.get("status") != "INCOMPLETE" for finding in findings)


def validate_payment(
    dispute: Mapping[str, Any],
    document_result: Mapping[str, Any],
    reconciliation_result: Mapping[str, Any],
    validation_result: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate supplied claim-level financial values without imputing missing data.

    Cross-source amounts are considered equal when their exact Decimal difference
    is at most one cent. Source values are retained unchanged in the result.

    FAILED means a supplied value is malformed/negative or an upstream hard error
    remains. REVIEW_REQUIRED covers mismatches and relationships without a defined
    payer-specific policy. INCOMPLETE means missing values prevent checks and no
    stronger finding exists. PASSED means all applicable checks passed.
    """
    for name, value in (
        ("dispute", dispute),
        ("document_result", document_result),
        ("reconciliation_result", reconciliation_result),
        ("validation_result", validation_result),
    ):
        if not isinstance(value, Mapping):
            raise TypeError(f"{name} must be a mapping.")

    active_config = (
        load_payment_validation_config()
        if config is None
        else _validate_payment_config(config)
    )
    tolerance = active_config["comparison_tolerance"]
    paid_must_not_exceed_allowed = active_config[
        "paid_must_not_exceed_allowed"
    ]

    extracted = document_result.get("extracted_fields", {})
    if not isinstance(extracted, Mapping):
        raise ValueError("document_result.extracted_fields must be a mapping.")

    sources: dict[str, dict[str, tuple[Any, str]]] = {}
    for field_name, (key, source_field) in _DISPUTE_FIELDS.items():
        sources.setdefault(field_name, {})["dispute"] = (
            dispute.get(key),
            source_field,
        )
    for field_name, (key, source_field) in _DOCUMENT_FIELDS.items():
        sources.setdefault(field_name, {})["document"] = (
            extracted.get(key),
            source_field,
        )

    validated_amounts: dict[str, dict[str, Any]] = {}
    parsed_values: dict[str, dict[str, Decimal | None]] = {}
    issues: list[dict[str, Any]] = []
    rules_evaluated: list[dict[str, str]] = []
    upstream_status_review = False
    upstream_status_incomplete = False

    for agent_id, result in (
        ("PY-03", reconciliation_result),
        ("PY-04", validation_result),
    ):
        outcome, finding = _upstream_status_outcome(agent_id, result)
        rules_evaluated.append(
            {"rule_id": f"UPSTREAM_{agent_id}_STATUS", "result": outcome}
        )
        if finding is not None:
            issues.append(finding)
            upstream_status_review = upstream_status_review or outcome == "REVIEW_REQUIRED"
            upstream_status_incomplete = (
                upstream_status_incomplete or outcome == "INCOMPLETE"
            )

    for field_name, field_sources in sources.items():
        validated_amounts[field_name] = {}
        parsed_values[field_name] = {}
        for source_name, (raw_value, source_field) in field_sources.items():
            amount, error = _parse_amount(raw_value)
            reconciliation_status = (
                _reconciliation_field_status(field_name, reconciliation_result)
                if field_name in _COMPARABLE_FIELDS
                else None
            )
            unresolved_source = (
                source_name == "document"
                and (
                    field_name in _COMPARABLE_FIELDS
                    or field_name == "adjustments"
                )
                and _has_conflicting_document_value(
                    field_name,
                    document_result,
                    reconciliation_result,
                )
            ) or (
                source_name == "dispute"
                and reconciliation_status == "MISSING_IN_CLAIM"
            ) or (
                source_name == "document"
                and reconciliation_status == "MISSING_IN_DOCUMENT"
            ) or reconciliation_status == "INVALID_VALUE"
            parsed_values[field_name][source_name] = (
                amount if error is None and not unresolved_source else None
            )
            available = raw_value is not None and not (
                isinstance(raw_value, str) and not raw_value.strip()
            )
            validated_amounts[field_name][source_name] = {
                "source_field": source_field,
                "original_value": _original_value(raw_value),
                "decimal_value": _decimal_text(amount),
                "valid": error is None if available else None,
                "availability": "AVAILABLE" if available else "UNAVAILABLE",
            }
            if unresolved_source:
                validated_amounts[field_name][source_name][
                    "confirmation_status"
                ] = "UNRESOLVED"
            if error is not None:
                rules_evaluated.append(
                    {"rule_id": "PAYMENT_AMOUNT_FINITE_NONNEGATIVE", "result": error}
                )
                issues.append(
                    _issue(
                        rule_id="PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                        field_name=field_name,
                        source_fields=[source_field],
                        original_values={source_field: _original_value(raw_value)},
                        expected_condition="A finite numeric amount greater than or equal to zero.",
                        actual_result=error,
                        severity="ERROR",
                        explanation=(
                            "Financial values must be finite numeric amounts."
                            if error in ("INVALID_NUMBER", "NON_FINITE")
                            else "Existing intake and database rules require supplied financial amounts to be non-negative."
                        ),
                    )
                )
            elif raw_value is not None and not (
                isinstance(raw_value, str) and not raw_value.strip()
            ):
                rules_evaluated.append(
                    {"rule_id": "PAYMENT_AMOUNT_FINITE_NONNEGATIVE", "result": "PASSED"}
                )

    comparisons: dict[str, dict[str, Any]] = {}
    incomplete_checks = 0
    mismatch_count = 0
    upstream_error = False
    upstream_review = False

    for field_name in _COMPARABLE_FIELDS:
        dispute_amount = parsed_values[field_name].get("dispute")
        document_amount = parsed_values[field_name].get("document")
        dispute_entry = validated_amounts[field_name].get("dispute", {})
        document_entry = validated_amounts[field_name].get("document", {})
        upstream = _upstream_findings(
            field_name,
            reconciliation_result,
            validation_result,
            document_result,
        )
        comparison: dict[str, Any] = {
            "field_name": field_name,
            "source_fields": [
                entry["source_field"]
                for entry in (dispute_entry, document_entry)
                if entry
            ],
            "original_values": {
                entry["source_field"]: entry["original_value"]
                for _, entry in (("dispute", dispute_entry), ("document", document_entry))
                if entry
            },
            "tolerance": str(tolerance),
            "difference": None,
            "status": "INCOMPLETE",
            "reported_upstream": upstream,
        }
        reviewable_upstream = _requires_upstream_review(upstream)
        unresolved_document_conflict = _has_conflicting_document_value(
            field_name,
            document_result,
            reconciliation_result,
        )
        field_reconciliation_status = _reconciliation_field_status(
            field_name,
            reconciliation_result,
        )
        if unresolved_document_conflict:
            comparison["status"] = "CONFLICTING_DOCUMENT_VALUES"
            rules_evaluated.append(
                {
                    "rule_id": f"CROSS_SOURCE_{field_name.upper()}_MATCH",
                    "result": comparison["status"],
                }
            )
            upstream_review = True
        elif field_reconciliation_status == "INVALID_VALUE":
            comparison["status"] = "INVALID_VALUE_REPORTED_UPSTREAM"
            rules_evaluated.append(
                {
                    "rule_id": f"CROSS_SOURCE_{field_name.upper()}_MATCH",
                    "result": comparison["status"],
                }
            )
            upstream_error = True
        elif field_reconciliation_status in (
            "MISSING_IN_CLAIM",
            "MISSING_IN_DOCUMENT",
            "NOT_AVAILABLE",
        ):
            comparison["status"] = "INCOMPLETE_REPORTED_UPSTREAM"
            rules_evaluated.append(
                {
                    "rule_id": f"CROSS_SOURCE_{field_name.upper()}_MATCH",
                    "result": comparison["status"],
                }
            )
            incomplete_checks += 1
        elif dispute_amount is not None and document_amount is not None:
            difference = abs(dispute_amount - document_amount)
            mismatch = (
                difference > tolerance
                or field_reconciliation_status == "MISMATCH"
            )
            comparison["difference"] = str(difference)
            comparison["status"] = (
                "MISMATCH_REPORTED_UPSTREAM"
                if mismatch and reviewable_upstream
                else "MISMATCH"
                if mismatch
                else "MATCH"
            )
            rules_evaluated.append(
                {
                    "rule_id": f"CROSS_SOURCE_{field_name.upper()}_MATCH",
                    "result": comparison["status"],
                }
            )
            if mismatch:
                mismatch_count += 1
                upstream_review = upstream_review or reviewable_upstream
                if not reviewable_upstream:
                    issues.append(
                        _issue(
                            rule_id=f"CROSS_SOURCE_{field_name.upper()}_MATCH",
                            field_name=field_name,
                            source_fields=comparison["source_fields"],
                            original_values=comparison["original_values"],
                            expected_condition=(
                                f"Absolute difference no greater than {tolerance}."
                            ),
                            actual_result=f"MISMATCH_BY_{difference}",
                            severity="WARNING",
                            explanation=(
                                "Dispute and extracted document amounts differ by more than the one-cent comparison tolerance."
                            ),
                        )
                    )
            else:
                upstream_review = upstream_review or reviewable_upstream
        else:
            incomplete_checks += 1
            invalid_present_value = any(
                entry.get("availability") == "AVAILABLE"
                and not entry.get("valid")
                for entry in (dispute_entry, document_entry)
                if entry
            )
            comparison["status"] = (
                "INVALID_SOURCE_VALUE" if invalid_present_value else "INCOMPLETE"
            )
            rules_evaluated.append(
                {
                    "rule_id": f"CROSS_SOURCE_{field_name.upper()}_MATCH",
                    "result": comparison["status"],
                }
            )
            if (
                dispute_amount is None
                and dispute_entry.get("availability") == "UNAVAILABLE"
                and document_amount is not None
            ) or (
                document_amount is None
                and document_entry.get("availability") == "UNAVAILABLE"
                and dispute_amount is not None
            ):
                missing_source = "dispute" if dispute_amount is None else "document"
                issues.append(
                    _issue(
                        rule_id=f"CROSS_SOURCE_{field_name.upper()}_AVAILABLE",
                        field_name=field_name,
                        source_fields=comparison["source_fields"],
                        original_values=comparison["original_values"],
                        expected_condition="A valid value from both dispute and document sources.",
                        actual_result=f"MISSING_OR_INVALID_{missing_source.upper()}_AMOUNT",
                        severity="WARNING",
                        explanation=(
                            "The cross-source comparison could not be completed; missing values were not treated as zero."
                        ),
                    )
                )
            upstream_review = upstream_review or reviewable_upstream
        comparisons[field_name] = comparison

    def calculate_difference(minuend_field: str, subtrahend_field: str) -> dict[str, Any]:
        evaluations: list[dict[str, Any]] = []
        for source_name in ("dispute", "document"):
            minuend = parsed_values[minuend_field].get(source_name)
            subtrahend = parsed_values[subtrahend_field].get(source_name)
            if minuend is None or subtrahend is None:
                continue
            minuend_entry = validated_amounts[minuend_field][source_name]
            subtrahend_entry = validated_amounts[subtrahend_field][source_name]
            evaluations.append(
                {
                    "source": source_name,
                    "source_fields": [
                        minuend_entry["source_field"],
                        subtrahend_entry["source_field"],
                    ],
                    "minuend": str(minuend),
                    "subtrahend": str(subtrahend),
                    "difference": str(minuend - subtrahend),
                }
            )
        status = (
            "CALCULATED"
            if len(evaluations) == 2
            else "PARTIAL"
            if evaluations
            else "INCOMPLETE"
        )
        return {"status": status, "evaluations": evaluations}

    calculated_differences = {
        "billed_minus_allowed": calculate_difference(
            "billed_amount",
            "allowed_amount",
        ),
        "allowed_minus_paid": calculate_difference(
            "allowed_amount",
            "paid_amount",
        ),
    }

    adjustment_comparison: dict[str, Any] = {
        "field_name": "adjustments",
        "source_fields": [
            entry["source_field"]
            for entry in validated_amounts["adjustments"].values()
        ],
        "status": "NOT_COMPARABLE",
        "difference": None,
    }
    dispute_adjustments = parsed_values["adjustments"].get("dispute")
    document_adjustments = parsed_values["adjustments"].get("document")
    if (
        dispute_adjustments is not None
        and document_adjustments is not None
        and not _has_conflicting_document_value(
            "adjustments",
            document_result,
            reconciliation_result,
        )
    ):
        adjustment_difference = abs(dispute_adjustments - document_adjustments)
        adjustment_comparison.update(
            {
                "status": (
                    "MATCH"
                    if adjustment_difference <= tolerance
                    else "MISMATCH"
                ),
                "difference": str(adjustment_difference),
                "tolerance": str(tolerance),
            }
        )
        rules_evaluated.append(
            {
                "rule_id": "CROSS_SOURCE_ADJUSTMENTS_MATCH",
                "result": adjustment_comparison["status"],
            }
        )
        if adjustment_difference > tolerance:
            mismatch_count += 1
            issues.append(
                _issue(
                    rule_id="CROSS_SOURCE_ADJUSTMENTS_MATCH",
                    field_name="adjustments",
                    source_fields=adjustment_comparison["source_fields"],
                    original_values={
                        entry["source_field"]: entry["original_value"]
                        for entry in validated_amounts["adjustments"].values()
                    },
                    expected_condition=(
                        f"Absolute difference no greater than {tolerance}."
                    ),
                    actual_result=f"MISMATCH_BY_{adjustment_difference}",
                    severity="WARNING",
                    explanation=(
                        "Dispute and document adjustment amounts differ; the values were not combined or imputed."
                    ),
                )
            )

    allowed_paid_evaluations = calculated_differences["allowed_minus_paid"][
        "evaluations"
    ]
    paid_exceeds_allowed = [
        evaluation
        for evaluation in allowed_paid_evaluations
        if Decimal(evaluation["difference"]) < 0
    ]
    paid_allowed_status = (
        (
            "FAILED"
            if paid_must_not_exceed_allowed
            else "REVIEW_REQUIRED"
            if paid_must_not_exceed_allowed is None
            else "PASSED"
        )
        if paid_exceeds_allowed
        else "PASSED"
        if len(allowed_paid_evaluations) == 2
        else "INCOMPLETE"
    )
    policy_dependent_checks = {
        "paid_amount_vs_allowed": {
            "status": paid_allowed_status,
            "policy_defined": paid_must_not_exceed_allowed is not None,
            "configured_rule": paid_must_not_exceed_allowed,
            "evaluations": allowed_paid_evaluations,
        }
    }
    rules_evaluated.append(
        {
            "rule_id": "PAYMENT_PAID_NOT_GREATER_THAN_ALLOWED",
            "result": paid_allowed_status,
        }
    )
    if paid_exceeds_allowed and paid_must_not_exceed_allowed is not False:
        issue_source_fields = list(
            dict.fromkeys(
                source_field
                for evaluation in paid_exceeds_allowed
                for source_field in evaluation["source_fields"]
            )
        )
        issues.append(
            _issue(
                rule_id="PAYMENT_PAID_NOT_GREATER_THAN_ALLOWED",
                field_name="paid_amount_vs_allowed",
                source_fields=issue_source_fields,
                original_values={
                    source_field: validated_amounts[field_name][source_name][
                        "original_value"
                    ]
                    for evaluation in paid_exceeds_allowed
                    for source_name in (evaluation["source"],)
                    for field_name in ("allowed_amount", "paid_amount")
                    for source_field in (
                        validated_amounts[field_name][source_name]["source_field"],
                    )
                },
                expected_condition=(
                    "No payer-specific rule for paid versus allowed amounts is "
                    "defined; review the relationship."
                ),
                actual_result="PAID_AMOUNT_EXCEEDS_ALLOWED_AMOUNT",
                severity=(
                    "ERROR"
                    if paid_must_not_exceed_allowed is True
                    else "WARNING"
                ),
                explanation=(
                    "Paid amount exceeds allowed amount. This is a policy-dependent "
                    "relationship, and the project defines no payer-specific rule; "
                    "it is routed for review rather than classified as an error."
                ),
            )
        )

    bounds = (
        (
            "disputed_amount_vs_billed",
            "disputed_amount",
            "billed_amount",
            "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED",
        ),
        (
            "allowed_amount_vs_billed",
            "allowed_amount",
            "billed_amount",
            "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED",
        ),
        (
            "paid_amount_vs_billed",
            "paid_amount",
            "billed_amount",
            "PAYMENT_PAID_NOT_GREATER_THAN_BILLED",
        ),
    )
    for comparison_name, amount_field, billed_field, rule_id in bounds:
        pairs = (
            [("dispute", "dispute")]
            if comparison_name == "disputed_amount_vs_billed"
            else [("dispute", "dispute"), ("document", "document")]
        )
        outcome = "INCOMPLETE"
        source_fields: list[str] = []
        original_values: dict[str, Any] = {}
        violations: list[str] = []
        evaluations: list[dict[str, str]] = []
        upstream = _upstream_findings(
            amount_field,
            reconciliation_result,
            validation_result,
            document_result,
        )
        for amount_source, billed_source in pairs:
            amount_entry = validated_amounts[amount_field].get(amount_source, {})
            billed_entry = validated_amounts[billed_field].get(billed_source, {})
            amount_value = parsed_values[amount_field].get(amount_source)
            billed_value = parsed_values[billed_field].get(billed_source)
            if amount_entry:
                source_fields.append(amount_entry["source_field"])
                original_values[amount_entry["source_field"]] = amount_entry["original_value"]
            if billed_entry:
                source_fields.append(billed_entry["source_field"])
                original_values[billed_entry["source_field"]] = billed_entry["original_value"]
            if amount_value is None or billed_value is None:
                continue
            difference = amount_value - billed_value
            evaluations.append(
                {
                    "amount_source": amount_source,
                    "amount": str(amount_value),
                    "billed_source": billed_source,
                    "billed_amount": str(billed_value),
                    "amount_minus_billed": str(difference),
                }
            )
            if amount_value > billed_value:
                violations.append(
                    f"{amount_source}:{amount_value}>{billed_source}:{billed_value}"
                )
        applicable = any(
            parsed_values[amount_field].get(source) is not None
            and parsed_values[billed_field].get(billed_source) is not None
            for source, billed_source in pairs
        )
        if violations:
            expected_upstream_rule = _POLICY_BOUND_PY04_RULES.get(rule_id)
            matching_upstream_bound = any(
                finding["agent_id"] == "PY-04"
                and finding.get("rule_id") == expected_upstream_rule
                and expected_upstream_rule is not None
                and finding.get("policy_dependent") is True
                for finding in upstream
            )
            if matching_upstream_bound:
                outcome = "REVIEW_REQUIRED_REPORTED_UPSTREAM"
                upstream_review = True
            else:
                outcome = "REVIEW_REQUIRED"
                upstream_review = True
                issues.append(
                    _issue(
                        rule_id=rule_id,
                        field_name=comparison_name,
                        source_fields=source_fields,
                        original_values=original_values,
                        expected_condition=(
                            "No payer-specific policy for this amount relationship "
                            "is defined; review the finding."
                        ),
                        actual_result="; ".join(violations),
                        severity="WARNING",
                        explanation=(
                            "This policy-dependent amount relationship needs review. "
                            "The project does not define a payer-specific rule that "
                            "would make it an automatic failure."
                        ),
                    )
                )
        elif applicable:
            outcome = "PASSED"
        else:
            incomplete_checks += 1
            if comparison_name == "disputed_amount_vs_billed":
                issues.append(
                    _issue(
                        rule_id="PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE",
                        field_name=comparison_name,
                        source_fields=source_fields,
                        original_values=original_values,
                        expected_condition="A valid disputed amount and at least one valid billed amount.",
                        actual_result="INSUFFICIENT_DATA",
                        severity="WARNING",
                        explanation="The disputed amount cannot be validated against billed charges without both values.",
                    )
                )
        rules_evaluated.append({"rule_id": rule_id, "result": outcome})
        comparisons[comparison_name] = {
            "field_name": comparison_name,
            "source_fields": source_fields,
            "original_values": original_values,
            "status": outcome,
            "evaluations": evaluations,
            "reported_upstream": upstream,
        }

    for field_name in ("adjustments", "member_responsibility"):
        entry = validated_amounts[field_name].get("dispute", {})
        amount = parsed_values[field_name].get("dispute")
        upstream = _upstream_findings(
            field_name,
            reconciliation_result,
            validation_result,
            document_result,
        )
        if upstream:
            validated_amounts[field_name]["reported_upstream"] = upstream
        if entry.get("availability") == "UNAVAILABLE":
            continue
        rule_id = (
            "PAYMENT_ADJUSTMENT_NONNEGATIVE"
            if field_name == "adjustments"
            else "PAYMENT_MEMBER_RESPONSIBILITY_NONNEGATIVE"
        )
        rules_evaluated.append(
            {
                "rule_id": rule_id,
                "result": "PASSED" if amount is not None and amount >= 0 else "FAILED",
            }
        )

    # PY-03/PY-04 findings are referenced on the corresponding comparison instead
    # of being emitted again as duplicate PY-06 issues.
    for comparison in comparisons.values():
        for finding in comparison.get("reported_upstream", []):
            if finding.get("status") == "ERROR":
                upstream_error = True
            elif finding.get("status") != "INCOMPLETE":
                upstream_review = True
    for field_name in ("adjustments", "member_responsibility"):
        for finding in validated_amounts[field_name].get("reported_upstream", []):
            if finding.get("status") == "ERROR":
                upstream_error = True
            elif finding.get("status") != "INCOMPLETE":
                upstream_review = True

    interpret_enabled = bool(
        active_config.get("interpret_reason_codes")
        or os.getenv("PREIDR_INTERPRET_REASON_CODES") == "1"
    )
    reason_codes = _reason_code_observations(document_result, interpret=interpret_enabled)
    if interpret_enabled:
        for code_sys, sys_obs in reason_codes.items():
            for unknown_code in sys_obs.get("unknown_codes", []):
                issues.append({
                    "rule_id": f"payment.reason_code.{code_sys.lower()}.unknown",
                    "field": f"{code_sys.lower()}_codes",
                    "severity": "WARNING",
                    "message": f"Unknown {code_sys} code '{unknown_code}' requires review; not in authoritative reference.",
                    "recommended_action": f"Verify {code_sys} code '{unknown_code}' in payer remit policy.",
                })

    error_count = sum(issue["severity"] == "ERROR" for issue in issues)
    warning_count = sum(issue["severity"] == "WARNING" for issue in issues)
    if error_count or upstream_error:
        status = "FAILED"
    elif mismatch_count or upstream_review or upstream_status_review:
        status = "REVIEW_REQUIRED"
    elif incomplete_checks or upstream_status_incomplete:
        status = "INCOMPLETE"
    elif warning_count:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASSED"

    recommended_actions = list(dict.fromkeys(
        (
            "Review the reported PY-03/PY-04 result and resolve its status before proceeding."
            if issue["rule_id"].startswith("UPSTREAM_")
            else "Review the affected amount against its source document and resolve any discrepancy."
        )
        for issue in issues
        if issue["severity"] in ("ERROR", "WARNING")
    ))
    if status == "INCOMPLETE" and not recommended_actions:
        recommended_actions.append(
            "Provide the missing dispute or document financial values before completing payment validation."
        )
    if upstream_review:
        recommended_actions.append(
            "Review the referenced PY-03/PY-04 financial findings before downstream evidence assessment."
        )

    return {
        "agent_id": "PY-06",
        "status": status,
        "review_required": status != "PASSED",
        "summary": {
            "financial_fields_validated": sum(
                isinstance(entry, Mapping)
                and entry.get("availability") == "AVAILABLE"
                for field_sources in validated_amounts.values()
                for entry in field_sources.values()
            ),
            "comparisons_completed": sum(
                comparison["status"] in ("MATCH", "MISMATCH", "MISMATCH_REPORTED_UPSTREAM")
                for comparison in comparisons.values()
            ),
            "mismatches": mismatch_count,
            "errors": error_count + int(upstream_error),
            "warnings": warning_count,
            "incomplete_checks": incomplete_checks,
            "upstream_findings_referenced": sum(
                len(comparison.get("reported_upstream", []))
                for comparison in comparisons.values()
            )
            + sum(
                len(validated_amounts[field_name].get("reported_upstream", []))
                for field_name in ("adjustments", "member_responsibility")
            )
            + sum(
                issue["rule_id"].startswith("UPSTREAM_")
                for issue in issues
            ),
        },
        "validated_amounts": validated_amounts,
        "comparisons": comparisons,
        "adjustment_comparison": adjustment_comparison,
        "reason_codes": reason_codes,
        "calculated_differences": calculated_differences,
        "policy_dependent_checks": policy_dependent_checks,
        "issues": [issue for issue in issues if issue["severity"] == "ERROR"],
        "warnings": [issue for issue in issues if issue["severity"] == "WARNING"],
        "rules_evaluated": rules_evaluated,
        "recommended_actions": recommended_actions,
    }


def _validate_payment_config(config: Mapping[str, Any]) -> dict[str, Any]:
    tolerance = config.get("comparison_tolerance", COMPARISON_TOLERANCE)
    try:
        parsed_tolerance = parse_financial_amount(tolerance)
    except FinancialAmountError as exc:
        raise ValueError("Payment comparison tolerance must be a finite amount.") from exc
    if parsed_tolerance is None or parsed_tolerance < 0:
        raise ValueError("Payment comparison tolerance cannot be negative.")
    paid_not_above_allowed = config.get("paid_must_not_exceed_allowed")
    if paid_not_above_allowed is not None and not isinstance(
        paid_not_above_allowed, bool
    ):
        raise ValueError(
            "paid_must_not_exceed_allowed must be true, false, or omitted."
        )
    interpret_codes = config.get("interpret_reason_codes")
    if interpret_codes is not None and not isinstance(interpret_codes, bool):
        raise ValueError("interpret_reason_codes must be true, false, or omitted.")
    unknown_keys = set(config) - {
        "comparison_tolerance",
        "paid_must_not_exceed_allowed",
        "interpret_reason_codes",
    }
    if unknown_keys:
        raise ValueError("Payment validation config contains unsupported keys.")
    return {
        "comparison_tolerance": parsed_tolerance,
        "paid_must_not_exceed_allowed": paid_not_above_allowed,
        "interpret_reason_codes": interpret_codes,
    }


def _reason_code_observations(
    document_result: Mapping[str, Any],
    interpret: bool = False,
    custom_reference_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    extracted = document_result.get("extracted_fields", {})
    if not isinstance(extracted, Mapping):
        return {}
    source_references = document_result.get("source_references", [])
    observations = {}
    for code_system, field_name in (
        ("CARC", "carc_codes"),
        ("RARC", "rarc_codes"),
    ):
        raw_codes = extracted.get(field_name)
        if raw_codes is None:
            continue
        codes_list = (
            list(raw_codes)
            if isinstance(raw_codes, Sequence) and not isinstance(raw_codes, (str, bytes))
            else []
        )
        matching_refs = (
            [
                dict(reference)
                for reference in source_references
                if isinstance(reference, Mapping)
                and str(reference.get("field_name", "")).casefold() == field_name
            ]
            if isinstance(source_references, Sequence)
            and not isinstance(source_references, (str, bytes))
            else []
        )
        interpretation_result = interpret_reason_codes(
            code_system=code_system,
            codes=codes_list,
            source_references=matching_refs,
            custom_reference_map=custom_reference_map,
        )
        observations[code_system] = {
            "codes": codes_list,
            "source_references": matching_refs,
            "interpretation": (
                interpretation_result.interpretation if interpret else "NOT_PERFORMED"
            ),
            "reference_source": interpretation_result.reference_source,
            "reference_version": interpretation_result.reference_version,
            "effective_date": interpretation_result.effective_date,
            "interpretations": [
                item.model_dump(mode="python")
                for item in interpretation_result.interpretations
            ],
            "unknown_codes": interpretation_result.unknown_codes,
            "review_required": interpretation_result.review_required,
        }
    return observations
