"""Deterministic claim-level financial validation for PY-06."""

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import Any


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
    "memberresponsibility": "member_responsibility",
    "member_responsibility": "member_responsibility",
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
        amount = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None, "INVALID_NUMBER"
    if not amount.is_finite():
        return None, "NON_FINITE"
    if isinstance(value, float) and not isfinite(value):
        return None, "NON_FINITE"
    if amount < 0:
        return amount, "NEGATIVE"
    return amount, None


def _decimal_text(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _canonical_field(value: Any) -> str | None:
    field = str(value or "").strip().split(".")[-1]
    return _FIELD_ALIASES.get(field.replace(" ", "").casefold())


def _upstream_findings(
    field_name: str,
    reconciliation_result: Mapping[str, Any],
    validation_result: Mapping[str, Any],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    comparisons = reconciliation_result.get("comparisons", {})
    if isinstance(comparisons, Mapping):
        reconciliation_item = comparisons.get(field_name)
        if isinstance(reconciliation_item, Mapping) and reconciliation_item.get("status") in (
            "MISMATCH",
            "INVALID_VALUE",
        ):
            findings.append(
                {
                    "agent_id": "PY-03",
                    "field": field_name,
                    "status": reconciliation_item.get("status"),
                    "message": "PY-03 reported a financial comparison finding.",
                }
            )

    validation_issues: list[Any] = []
    issues = validation_result.get("issues", [])
    if isinstance(issues, Sequence) and not isinstance(issues, (str, bytes)):
        validation_issues.extend(issues)
    categorized = validation_result.get("issues_by_category", {})
    if isinstance(categorized, Mapping):
        for category_issues in categorized.values():
            if isinstance(category_issues, Sequence) and not isinstance(
                category_issues, (str, bytes)
            ):
                validation_issues.extend(category_issues)

    seen: set[tuple[str, str, str]] = set()
    for issue in validation_issues:
        if not isinstance(issue, Mapping):
            continue
        issue_field = _canonical_field(issue.get("field"))
        if issue_field != field_name:
            continue
        message = str(issue.get("message") or "PY-04 reported a financial finding.")
        severity = str(issue.get("severity") or "WARNING")
        status = (
            "INCOMPLETE"
            if "missing" in message.casefold()
            else severity
        )
        key = ("PY-04", message, severity)
        if key in seen:
            continue
        seen.add(key)
        findings.append(
            {
                "agent_id": "PY-04",
                "field": issue.get("field"),
                "status": status,
                "severity": severity,
                "message": message,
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


def _requires_upstream_review(findings: Sequence[Mapping[str, Any]]) -> bool:
    return any(finding.get("status") != "INCOMPLETE" for finding in findings)


def validate_payment(
    dispute: Mapping[str, Any],
    document_result: Mapping[str, Any],
    reconciliation_result: Mapping[str, Any],
    validation_result: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate supplied claim-level financial values without imputing missing data.

    Cross-source amounts are considered equal when their exact Decimal difference
    is at most one cent. Source values are retained unchanged in the result.

    FAILED means a supplied value violates a non-negative or amount-bound rule.
    REVIEW_REQUIRED means a mismatch or upstream finding needs review. INCOMPLETE
    means missing values prevent one or more checks and no stronger finding exists.
    PASSED means all applicable checks passed. Workflow execution may still complete
    successfully when this financial result is FAILED; the result describes the data.
    """
    for name, value in (
        ("dispute", dispute),
        ("document_result", document_result),
        ("reconciliation_result", reconciliation_result),
        ("validation_result", validation_result),
    ):
        if not isinstance(value, Mapping):
            raise TypeError(f"{name} must be a mapping.")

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

    for field_name, field_sources in sources.items():
        validated_amounts[field_name] = {}
        parsed_values[field_name] = {}
        for source_name, (raw_value, source_field) in field_sources.items():
            amount, error = _parse_amount(raw_value)
            parsed_values[field_name][source_name] = amount if error is None else None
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
                for source, entry in (("dispute", dispute_entry), ("document", document_entry))
                if entry
            },
            "tolerance": str(COMPARISON_TOLERANCE),
            "difference": None,
            "status": "INCOMPLETE",
            "reported_upstream": upstream,
        }
        reviewable_upstream = _requires_upstream_review(upstream)
        if dispute_amount is not None and document_amount is not None:
            difference = abs(dispute_amount - document_amount)
            mismatch = difference > COMPARISON_TOLERANCE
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
                                f"Absolute difference no greater than {COMPARISON_TOLERANCE}."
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

    bounds = (
        (
            "disputed_amount_vs_billed",
            "disputed_amount",
            "billed_amount",
            "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED",
            "Disputed amount must not exceed the available billed amount.",
        ),
        (
            "allowed_amount_vs_billed",
            "allowed_amount",
            "billed_amount",
            "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED",
            "Allowed amount must not exceed billed amount.",
        ),
        (
            "paid_amount_vs_billed",
            "paid_amount",
            "billed_amount",
            "PAYMENT_PAID_NOT_GREATER_THAN_BILLED",
            "Paid amount must not exceed billed amount.",
        ),
    )
    for comparison_name, amount_field, billed_field, rule_id, condition in bounds:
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
            matching_upstream_bound = any(
                finding["agent_id"] == "PY-04"
                and "exceeds" in finding["message"].casefold()
                and "billed amount" in finding["message"].casefold()
                for finding in upstream
            )
            outcome = "FAILED_REPORTED_UPSTREAM" if matching_upstream_bound else "FAILED"
            if matching_upstream_bound:
                upstream_error = True
            else:
                issues.append(
                    _issue(
                        rule_id=rule_id,
                        field_name=comparison_name,
                        source_fields=source_fields,
                        original_values=original_values,
                        expected_condition=condition,
                        actual_result="; ".join(violations),
                        severity="ERROR",
                        explanation="Available valid financial values violate the supported claim-level amount bound.",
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

    error_count = sum(issue["severity"] == "ERROR" for issue in issues)
    warning_count = sum(issue["severity"] == "WARNING" for issue in issues)
    if error_count or upstream_error:
        status = "FAILED"
    elif mismatch_count or upstream_review:
        status = "REVIEW_REQUIRED"
    elif incomplete_checks:
        status = "INCOMPLETE"
    elif warning_count:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASSED"

    recommended_actions = list(dict.fromkeys(
        "Review the affected amount against its source document and resolve any discrepancy."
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
            ),
        },
        "validated_amounts": validated_amounts,
        "comparisons": comparisons,
        "issues": [issue for issue in issues if issue["severity"] == "ERROR"],
        "warnings": [issue for issue in issues if issue["severity"] == "WARNING"],
        "rules_evaluated": rules_evaluated,
        "recommended_actions": recommended_actions,
    }
