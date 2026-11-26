import json
import os
import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.app.core.llm import LLMConfigurationError, get_llm_config, get_shared_llm_service
from backend.app.modules.payer_preidr.schemas.agent_results import (
    CommunicationQualityInput,
    CommunicationQualityResult,
)


_NUMBER_PATTERN = re.compile(
    r"(?<![\w])\$?\d[\d,]*(?:\.\d+)?%?(?![\w])"
)
_DATE_PATTERN = re.compile(
    r"(?<!\d)(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})(?!\d)"
)
_REPEATED_WORD_PATTERN = re.compile(r"\b([A-Za-z]+)\s+\1\b", re.IGNORECASE)
_CLAIM_IDENTIFIER_PATTERN = re.compile(
    r"\bclaim(?:\s+(?:id|number))?\s*(?:#|:)?\s*(?:is\s*)?"
    r"([A-Z0-9][A-Z0-9-]{1,}\d[A-Z0-9-]*)\b",
    re.IGNORECASE,
)
_REASON_CODE_PATTERNS = {
    "CARC": re.compile(
        r"\bCARC(?:\s+codes?)?\s*(?:is\s*)?(?:[:#]\s*)?(\d{1,3})\b",
        re.IGNORECASE,
    ),
    "RARC": re.compile(
        r"\bRARC(?:\s+codes?)?\s*(?:is\s*)?(?:[:#]\s*)?([A-Z]{1,2}\d{1,3})\b",
        re.IGNORECASE,
    ),
}
_SENTENCE_PATTERN = re.compile(r"(?<=[.!?])\s+")
_WORD_PATTERN = re.compile(r"[a-z0-9]+")
_SPELLING_SUGGESTIONS = {
    "adress": "address",
    "definately": "definitely",
    "occurence": "occurrence",
    "occurreded": "occurred",
    "recieve": "receive",
    "recieved": "received",
    "seperate": "separate",
    "untill": "until",
    "wich": "which",
}
_AGGRESSIVE_PHRASES = {
    "you failed to": "Describe the issue neutrally and identify the requested action.",
    "your failure": "Use neutral language and state the documented concern.",
    "you are responsible": "State the relevant finding without assigning blame.",
    "unacceptable": "Describe the specific issue and its impact neutrally.",
    "negligent": "Avoid assigning fault; refer to the documented facts.",
    "fraudulent": "Do not characterize conduct without verified evidence and review.",
    "incompetent": "Use neutral, issue-focused language.",
    "demand immediate": "State a specific, reasonable requested action and timeframe.",
}
_UNPROFESSIONAL_TERMS = {
    "damn",
    "hell",
    "idiot",
    "stupid",
    "crap",
}
_INFORMAL_TERMS = {
    "asap": "Provide a specific requested timeframe.",
    "gonna": 'Use formal wording such as "going to."',
    "gotta": 'Use formal wording such as "need to."',
    "hey": "Use a professional greeting.",
    "stuff": "Name the specific information or documents.",
    "wanna": 'Use formal wording such as "would like to."',
    "yeah": "Use a professional, direct response.",
}
_TERMINOLOGY_VARIANTS = {
    "payer": ("payer", "health plan", "insurer"),
}
_AGREEMENT_PATTERNS = (
    (re.compile(r"\b(we|they)\s+is\b", re.IGNORECASE), "are"),
    (re.compile(r"\b(claim|payment|evidence|provider)\s+are\b", re.IGNORECASE), "is"),
    (re.compile(r"\b(we|they)\s+was\b", re.IGNORECASE), "were"),
    (re.compile(r"\b(claim|payment|evidence|provider)\s+were\b", re.IGNORECASE), "was"),
)
_REASON_STOP_WORDS = {
    "a", "an", "and", "because", "by", "for", "from", "in", "is", "it",
    "of", "on", "or", "the", "this", "to", "was", "were",
}
_AMBIGUOUS_PHRASES = (
    "unclear",
    "ambiguous",
    "vague",
    "possibly",
    "perhaps",
    "may be",
    "might be",
    "some time",
    "at the earliest opportunity",
    "as soon as possible",
    "in due course",
    "within a reasonable time",
    "please advise",
    "look into this",
    "handle this",
    "do the needful",
)
_UNCLEAR_REQUEST_PHRASES = frozenset(
    {"please advise", "look into this", "handle this", "do the needful"}
)
_FINANCIAL_CONTEXTS = {
    "billed": ("billed", "charge", "charges"),
    "allowed": ("allowed", "eligible amount"),
    "paid": ("paid", "payment", "reimbursement", "remittance"),
    "disputed": ("dispute amount", "amount in dispute", "requested amount"),
}
_SOURCE_FIELD_CONTEXTS = {
    "billed": ("billedamount", "billed_amount", "chargeamount", "charge_amount"),
    "allowed": ("allowedamount", "allowed_amount"),
    "paid": ("paidamount", "paid_amount", "paymentamount", "payment_amount"),
    "disputed": ("disputedamount", "disputed_amount", "amount"),
}
_REVIEW_RECONCILIATION_STATUSES = {
    "MISMATCH",
    "INVALID_VALUE",
    "MISSING_IN_CLAIM",
    "MISSING_IN_DOCUMENT",
    "MISSING_IN_BOTH",
    "CONFLICTING_DOCUMENT_VALUES",
    "NOT_AVAILABLE",
    "INVALID_SOURCE_VALUE",
}


def load_communication_quality_config() -> dict[str, Any]:
    required_raw = os.getenv("PY10_REQUIRED_INFORMATION_JSON", "[]")
    tone_raw = os.getenv("PY10_TONE_REVIEW_TERMS_JSON", "[]")
    try:
        required_information = json.loads(required_raw)
        tone_review_terms = json.loads(tone_raw)
        max_sentence_words = int(os.getenv("PY10_MAX_SENTENCE_WORDS", "40"))
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("PY10 quality configuration is invalid.") from exc
    if (
        not isinstance(required_information, list)
        or any(not isinstance(item, str) or not item.strip() for item in required_information)
        or not isinstance(tone_review_terms, list)
        or any(not isinstance(item, str) or not item.strip() for item in tone_review_terms)
        or not 1 <= max_sentence_words <= 200
    ):
        raise ValueError("PY10 quality configuration is invalid.")
    return {
        "required_information": [item.strip() for item in required_information],
        "tone_review_terms": [item.strip() for item in tone_review_terms],
        "max_sentence_words": max_sentence_words,
    }


def _present(value: Any) -> bool:
    return value is not None and not (
        isinstance(value, str) and not value.strip()
    )


def _normalize_number(value: str) -> str:
    suffix = "%" if value.endswith("%") else ""
    cleaned = value.removeprefix("$").removesuffix("%").replace(",", "")
    try:
        number = Decimal(cleaned).normalize()
        return format(number, "f") + suffix
    except InvalidOperation:
        return value.casefold()


def _financial_context(value: str) -> str | None:
    folded = value.casefold()
    return next(
        (
            category
            for category, terms in _FINANCIAL_CONTEXTS.items()
            if any(
                re.search(rf"\b{re.escape(term)}\b", folded)
                for term in terms
            )
        ),
        None,
    )


def _source_numbers(value: Any, key: str = "") -> tuple[set[str], dict[str, set[str]]]:
    all_numbers: set[str] = set()
    categorized: dict[str, set[str]] = {
        category: set() for category in _FINANCIAL_CONTEXTS
    }
    if isinstance(value, Mapping):
        for child_key, child_value in value.items():
            child_numbers, child_categories = _source_numbers(
                child_value,
                str(child_key).casefold(),
            )
            all_numbers.update(child_numbers)
            for category, numbers in child_categories.items():
                categorized[category].update(numbers)
        return all_numbers, categorized
    if isinstance(value, (list, tuple, set)):
        for item in value:
            item_numbers, item_categories = _source_numbers(item, key)
            all_numbers.update(item_numbers)
            for category, numbers in item_categories.items():
                categorized[category].update(numbers)
        return all_numbers, categorized
    if value is None:
        return all_numbers, categorized

    numbers = {
        _normalize_number(number)
        for number in _NUMBER_PATTERN.findall(str(value))
    }
    all_numbers.update(numbers)
    category = next(
        (
            name
            for name, keys in _SOURCE_FIELD_CONTEXTS.items()
            if key in keys
        ),
        None,
    )
    if category:
        categorized[category].update(numbers)
    return all_numbers, categorized


def _normalize_date(value: str) -> str | None:
    text = value.strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        for date_format in ("%m/%d/%Y", "%m/%d/%y"):
            try:
                return datetime.strptime(text, date_format).date().isoformat()
            except ValueError:
                pass
    return None


def _source_dates(value: Any, key: str = "") -> set[str]:
    dates: set[str] = set()
    if isinstance(value, Mapping):
        for child_key, child_value in value.items():
            dates.update(_source_dates(child_value, str(child_key).casefold()))
        return dates
    if isinstance(value, (list, tuple, set)):
        for item in value:
            dates.update(_source_dates(item, key))
        return dates
    if value is None or "date" not in key:
        return dates

    for match in _DATE_PATTERN.finditer(str(value)):
        normalized = _normalize_date(match.group())
        if normalized:
            dates.add(normalized)
    return dates


def _source_claim_identifiers(
    dispute: Mapping[str, Any],
    reconciliation_result: Mapping[str, Any],
) -> set[str]:
    identifiers: set[str] = set()
    comparisons = reconciliation_result.get("comparisons", {})
    comparison = comparisons.get("claim_id") if isinstance(comparisons, Mapping) else None
    if isinstance(comparison, Mapping):
        if _comparison_status(comparison) != "MATCH":
            return identifiers
        for key in ("claim_value", "document_value"):
            value = comparison.get(key)
            if _present(value):
                identifiers.add(
                    re.sub(r"[^a-z0-9]", "", str(value).casefold())
                )
    else:
        claim_id = dispute.get("claimId")
        if _present(claim_id):
            identifiers.add(re.sub(r"[^a-z0-9]", "", str(claim_id).casefold()))
    return identifiers


def _source_service_dates(
    dispute: Mapping[str, Any],
    reconciliation_result: Mapping[str, Any],
) -> set[str]:
    values: set[str] = set()
    dispute_date = dispute.get("serviceDate")
    if _present(dispute_date):
        normalized = _normalize_date(str(dispute_date))
        if normalized:
            values.add(normalized)
    comparisons = reconciliation_result.get("comparisons", {})
    comparison = (
        comparisons.get("service_date")
        if isinstance(comparisons, Mapping)
        else None
    )
    if isinstance(comparison, Mapping):
        if _comparison_status(comparison) != "MATCH":
            return set()
        for key in ("claim_value", "document_value"):
            value = comparison.get(key)
            if _present(value):
                normalized = _normalize_date(str(value))
                if normalized:
                    values.add(normalized)
    return values


def _comparison_status(comparison: Mapping[str, Any]) -> str:
    return str(
        comparison.get(
            "reconciliation_status",
            comparison.get("status", ""),
        )
    ).upper()


def _upstream_findings(
    request: CommunicationQualityInput,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    reconciliation = request.reconciliation_result
    comparisons = reconciliation.get("comparisons", {})
    if isinstance(comparisons, Mapping):
        for field_name, comparison in comparisons.items():
            if not isinstance(comparison, Mapping):
                continue
            status = _comparison_status(comparison)
            if status in ("", "MATCH", "NOT_COMPARABLE"):
                continue
            findings.append(
                {
                    **dict(comparison),
                    "source_agent": "PY-03",
                    "field": str(field_name),
                    "status": status,
                }
            )
    else:
        comparisons = {}

    if not comparisons:
        discrepancies = reconciliation.get("discrepancies", [])
        if isinstance(discrepancies, list):
            findings.extend(
                {**dict(item), "source_agent": "PY-03"}
                for item in discrepancies
                if isinstance(item, Mapping)
            )
    if not any(item.get("source_agent") == "PY-03" for item in findings):
        status = str(reconciliation.get("status", "")).upper()
        if status in {
            "DISCREPANCIES_FOUND",
            "DOCUMENT_REVIEW_REQUIRED",
            "INVALID_DATA",
            "INSUFFICIENT_DATA",
        }:
            findings.append(
                {
                    "source_agent": "PY-03",
                    "status": status,
                    "message": f"PY-03 reported {status}.",
                }
            )

    for source_agent, result in (
        ("PY-04", request.validation_result),
        ("PY-06", request.payment_validation_result),
    ):
        found = False
        for key in ("issues", "warnings", "findings"):
            reported = result.get(key, [])
            if not isinstance(reported, list):
                continue
            for item in reported:
                if isinstance(item, Mapping):
                    findings.append(
                        {
                            **dict(item),
                            "source_agent": source_agent,
                            "finding_type": key,
                        }
                    )
                    found = True
        status = str(result.get("status", "")).upper()
        if (
            not found
            and status
            in {
                "INVALID",
                "INCOMPLETE",
                "CONFLICTS_DETECTED",
                "REVIEW_REQUIRED",
                "FAILED",
            }
        ):
            findings.append(
                {
                    "source_agent": source_agent,
                    "status": status,
                    "message": f"{source_agent} reported {status}.",
                }
            )

    evidence = request.evidence_readiness_result
    evidence_findings = evidence.get("findings", [])
    evidence_references = evidence.get("source_references", [])
    if isinstance(evidence_findings, list):
        findings.extend(
            {
                **dict(item),
                "source_agent": "PY-09",
                "source_references": item.get("source_references", evidence_references),
            }
            for item in evidence_findings
            if isinstance(item, Mapping)
        )
    for key in ("missing_evidence", "inconclusive_evidence", "conflicting_evidence"):
        items = evidence.get(key, [])
        if not isinstance(items, list):
            continue
        findings.extend(
            {
                "source_agent": "PY-09",
                "finding_type": key,
                "item": item,
                "source_references": evidence.get("source_references", []),
            }
            for item in items
        )
    status = str(evidence.get("readiness_status", "")).upper()
    if (
        status in ("INCOMPLETE", "REVIEW_REQUIRED", "NOT_ASSESSED")
        and not evidence_findings
        and not any(
            evidence.get(key)
            for key in ("missing_evidence", "inconclusive_evidence", "conflicting_evidence")
        )
    ):
        findings.append(
            {
                "source_agent": "PY-09",
                "status": status,
                "message": f"PY-09 reported {status}.",
            }
        )
    return findings


def _validation_issues(
    validation_result: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    issues: list[Mapping[str, Any]] = []
    for key in ("issues", "warnings", "findings"):
        reported = validation_result.get(key, [])
        if isinstance(reported, list):
            issues.extend(item for item in reported if isinstance(item, Mapping))
    return issues


def _validation_has_error(
    validation_result: Mapping[str, Any],
    field_name: str,
) -> bool:
    normalized_field = re.sub(r"[^a-z0-9]", "", field_name.casefold())
    return any(
        re.sub(r"[^a-z0-9]", "", str(issue.get("field", "")).casefold())
        .removeprefix("dispute")
        == normalized_field
        and str(issue.get("severity", "")).upper() == "ERROR"
        for issue in _validation_issues(validation_result)
    )


def _verified_comparison_value(
    dispute: Mapping[str, Any],
    reconciliation_result: Mapping[str, Any],
    validation_result: Mapping[str, Any],
    field_name: str,
    evidence_readiness_result: Mapping[str, Any] | None = None,
) -> Any:
    comparisons = reconciliation_result.get("comparisons", {})
    comparison = comparisons.get(field_name) if isinstance(comparisons, Mapping) else None
    if (
        not isinstance(comparison, Mapping)
        or _comparison_status(comparison) != "MATCH"
        or _validation_has_error(validation_result, field_name)
        or (
            evidence_readiness_result is not None
            and _evidence_conflicts_field(evidence_readiness_result, field_name)
        )
    ):
        return None
    value = comparison.get("claim_value")
    if not _present(value):
        value = dispute.get(
            "claimId" if field_name == "claim_id" else "serviceDate"
        )
    return value if _present(value) else None


def _evidence_conflicts_field(
        evidence_result: Mapping[str, Any],
        field_name: str,
) -> bool:
        normalized_field = re.sub(r"[^a-z0-9]", "", field_name.casefold())
        records: list[Any] = []
        for key in ("conflicting_evidence", "findings"):
            values = evidence_result.get(key, [])
            if isinstance(values, list):
                records.extend(values)
        return any(
            isinstance(record, Mapping)
            and re.sub(
                r"[^a-z0-9]",
                "",
                str(record.get("field_name", record.get("field", ""))).casefold(),
            )
            == normalized_field
            for record in records
        )


def _template_missing_fields(request: CommunicationQualityInput) -> list[str]:
        verified_values = {
            "claimId": _verified_comparison_value(
                request.dispute,
                request.reconciliation_result,
                request.validation_result,
                "claim_id",
                request.evidence_readiness_result,
            ),
            "serviceDate": _verified_comparison_value(
                request.dispute,
                request.reconciliation_result,
                request.validation_result,
                "service_date",
                request.evidence_readiness_result,
            ),
            "provider": (
                request.dispute.get("provider")
                if str(request.validation_result.get("status", "")).upper() == "VALID"
                and not _validation_has_error(request.validation_result, "provider")
                else None
            ),
            "reason": None,
        }
        missing = []
        for field_name in request.required_information:
            value = (
                verified_values[field_name]
                if field_name in verified_values
                else request.dispute.get(field_name)
            )
            if not _present(value) or _validation_has_error(
                request.validation_result,
                field_name,
            ):
                missing.append(field_name)
        for issue in _validation_issues(request.validation_result):
            message = str(issue.get("message", "")).casefold()
            rule_id = str(issue.get("rule_id", "")).casefold()
            if "missing" in message or rule_id.startswith("completeness."):
                field_name = str(issue.get("field", "")).strip()
                if field_name:
                    missing.append(field_name.split(".")[-1])
        return list(dict.fromkeys(missing))


def _verified_financial_value(
        request: CommunicationQualityInput,
        field_name: str,
) -> Any:
        payment_result = request.payment_validation_result
        if str(payment_result.get("status", "")).upper() != "PASSED":
            return None
        if _validation_has_error(request.validation_result, field_name):
            return None
        comparisons = request.reconciliation_result.get("comparisons", {})
        comparison = comparisons.get(field_name) if isinstance(comparisons, Mapping) else None
        if (
            not isinstance(comparison, Mapping)
            or _comparison_status(comparison) != "MATCH"
            or _evidence_conflicts_field(request.evidence_readiness_result, field_name)
        ):
            return None
        return comparison.get("claim_value")


def _financial_category_verified(
        request: CommunicationQualityInput,
        category: str,
) -> bool:
        field_name = {
            "billed": "billed_amount",
            "allowed": "allowed_amount",
            "paid": "paid_amount",
            "disputed": "disputed_amount",
        }.get(category)
        if field_name is None:
            return False
        return _present(_verified_financial_value(request, field_name))


def _reason_code_source(
    request: CommunicationQualityInput,
    code_system: str,
) -> tuple[set[str], dict[str, str], list[dict[str, Any]]]:
    reason_codes = request.payment_validation_result.get("reason_codes", {})
    record = reason_codes.get(code_system, {}) if isinstance(reason_codes, Mapping) else {}
    codes = record.get("codes", []) if isinstance(record, Mapping) else []
    source_codes = {
        str(code).strip().upper()
        for code in codes
        if isinstance(code, (str, int)) and str(code).strip()
    } if isinstance(codes, (list, tuple, set)) else set()

    reference_data = request.validation_result.get("code_reference_status", {})
    reference_record = (
        reference_data.get(code_system, {})
        if isinstance(reference_data, Mapping)
        else {}
    )
    reference_codes = (
        reference_record.get("codes", [])
        if isinstance(reference_record, Mapping)
        else []
    )
    reference_status = {
        str(item.get("code", "")).strip().upper(): str(item.get("status", ""))
        for item in reference_codes
        if isinstance(item, Mapping) and item.get("code") is not None
    } if isinstance(reference_codes, (list, tuple)) else {}

    references = record.get("source_references", []) if isinstance(record, Mapping) else []
    return (
        source_codes,
        reference_status,
        [
            dict(reference)
            for reference in references
            if isinstance(reference, Mapping)
        ]
        if isinstance(references, (list, tuple))
        else [],
    )


def _communication_source_references(
    request: CommunicationQualityInput,
) -> list[dict[str, Any]]:
    references: list[dict[str, Any]] = []
    evidence_references = request.evidence_readiness_result.get(
        "source_references",
        [],
    )
    if isinstance(evidence_references, (list, tuple)):
        references.extend(
            dict(reference)
            for reference in evidence_references
            if isinstance(reference, Mapping)
        )

    comparisons = request.reconciliation_result.get("comparisons", {})
    if isinstance(comparisons, Mapping):
        for field_name, comparison in comparisons.items():
            if not isinstance(comparison, Mapping):
                continue
            comparison_evidence = comparison.get("evidence", [])
            if not isinstance(comparison_evidence, (list, tuple)):
                continue
            for evidence in comparison_evidence:
                if isinstance(evidence, Mapping):
                    references.append(
                        {
                            "source_agent": "PY-03",
                            "field_name": str(field_name),
                            **dict(evidence),
                        }
                    )

    for code_system in ("CARC", "RARC"):
        _, _, code_references = _reason_code_source(request, code_system)
        references.extend(
            {"source_agent": "PY-06", **reference}
            for reference in code_references
        )

    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for reference in references:
        key = json.dumps(reference, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(reference)
    return unique


def _display_verified_value(value: Any) -> str:
        return str(value) if _present(value) else "[requires human review]"


def _with_period(value: Any) -> str:
        text = str(value).strip()
        return text if text.endswith((".", "!", "?")) else text + "."


def _generated_template(payload: CommunicationQualityInput) -> str:
    dispute = payload.dispute
    claim_id = _verified_comparison_value(
        dispute,
        payload.reconciliation_result,
        payload.validation_result,
        "claim_id",
            payload.evidence_readiness_result,
    )
    service_date = _verified_comparison_value(
        dispute,
        payload.reconciliation_result,
        payload.validation_result,
        "service_date",
            payload.evidence_readiness_result,
    )
    provider = (
        dispute.get("provider")
        if _present(dispute.get("provider"))
            and str(payload.validation_result.get("status", "")).upper() == "VALID"
        and not _validation_has_error(payload.validation_result, "provider")
        else None
    )
    subject = (
        f"Subject: Dispute review for claim {claim_id}"
        if claim_id is not None
        else "Subject: Dispute review [claim identifier requires human review]"
    )
    lines = [
        subject,
        "",
        "Hello [recipient],",
        "",
        "This draft requires human review before use.",
        "Claim ID: "
        + (str(claim_id) if claim_id is not None else "[requires human review]"),
        "Service date: "
        + (
            str(service_date)
            if service_date is not None
            else "[requires human review]"
        ) + ".",
        "Provider: "
        + _with_period(
            provider if provider is not None else "[requires confirmation]"
        ),
        "Reason provided: [requires completion].",
    ]

    template = payload.communication_template
    if template == "MISSING_INFORMATION":
        missing_fields = _template_missing_fields(payload)
        missing_text = ", ".join(missing_fields) if missing_fields else "[information to confirm]"
        lines.extend(
            [
                "",
                f"Please provide or confirm the following information: {missing_text}.",
                "The requested information is needed to continue review.",
            ]
        )
    elif template == "SUPPORTING_DOCUMENTATION":
        missing_documents = payload.evidence_readiness_result.get(
            "missing_evidence",
            [],
        )
        document_text = (
            ", ".join(
                item for item in missing_documents if isinstance(item, str)
            )
            if isinstance(missing_documents, list)
            else ""
        ) or "[supporting document types to confirm]"
        lines.extend(
            [
                "",
                f"Please provide the following supporting documentation: {document_text}.",
            ]
        )
    elif template == "CLAIM_PAYMENT_DISCREPANCY":
        financial_fields = (
            ("Billed amount", "billed_amount"),
            ("Allowed amount", "allowed_amount"),
            ("Paid amount", "paid_amount"),
        )
        lines.extend(["", "Please clarify the reported claim/payment discrepancy."])
        lines.extend(
            f"{label}: "
            f"{_display_verified_value(_verified_financial_value(payload, field_name))}."
            for label, field_name in financial_fields
        )
    elif template == "EVIDENCE_CLARIFICATION":
        readiness = payload.evidence_readiness_result
        missing_documents = readiness.get("missing_evidence", [])
        missing_text = (
            ", ".join(item for item in missing_documents if isinstance(item, str))
            if isinstance(missing_documents, list)
            else ""
        ) or "[evidence items to confirm]"
        lines.extend(
            [
                "",
                "Evidence readiness status: "
                + str(readiness.get("readiness_status") or "[requires review]")
                + ".",
                f"Please clarify or provide the following evidence: {missing_text}.",
            ]
        )
    elif template == "DISPUTE_STATUS":
        lines.extend(
            [
                "",
                "Current workflow status: [status to confirm].",
                "Please request an approved status update from [payer contact].",
            ]
        )
    elif template == "INTERNAL_REVIEWER_SUMMARY":
        statuses = [
            f"{label}: {result.get('status') or result.get('readiness_status')}"
            for label, result in (
                ("PY-03", payload.reconciliation_result),
                ("PY-04", payload.validation_result),
                ("PY-06", payload.payment_validation_result),
                ("PY-09", payload.evidence_readiness_result),
            )
            if _present(result.get("status") or result.get("readiness_status"))
        ]
        finding_sources = list(
            dict.fromkeys(
                str(finding.get("source_agent"))
                for finding in _upstream_findings(payload)
                if finding.get("source_agent")
            )
        )
        lines.extend(
            [
                "",
                "Internal reviewer summary; not approved for external use.",
                "Upstream statuses: "
                + (", ".join(statuses) if statuses else "[status review required]")
                + ".",
                "Findings require review from: "
                + (", ".join(finding_sources) if finding_sources else "[reviewer to determine]")
                + ".",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "We request a review of the available information.",
                "Please advise on the appropriate next steps.",
            ]
        )

    if template != "INTERNAL_REVIEWER_SUMMARY":
        for label, result in (
            ("Reconciliation", payload.reconciliation_result),
            ("Validation", payload.validation_result),
            ("Payment validation", payload.payment_validation_result),
            ("Evidence readiness", payload.evidence_readiness_result),
        ):
            status = result.get("status") or result.get("readiness_status")
            if _present(status):
                lines.append(f"{label} status: {status}.")

    lines.extend(["", "Regards,", "[sender]"])
    return "\n".join(lines)


def _grammar_findings(draft: str, max_sentence_words: int | None) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    seen_repeated_sentences: set[str] = set()
    for match in _REPEATED_WORD_PATTERN.finditer(draft):
        findings.append(
            {
                "kind": "REPEATED_WORD",
                "word": match.group(1),
                "text": match.group(),
                "explanation": "The same word appears twice consecutively.",
            }
        )

    for match in re.finditer(r"\b[A-Za-z']+\b", draft):
        replacement = _SPELLING_SUGGESTIONS.get(match.group().casefold())
        if replacement:
            findings.append(
                {
                    "kind": "POSSIBLE_SPELLING_ERROR",
                    "word": match.group(),
                    "text": match.group(),
                    "suggestion": replacement,
                    "explanation": "This word matches a limited built-in typo list.",
                }
            )

    for line in draft.splitlines():
        stripped_line = line.strip()
        if not stripped_line:
            continue
        is_label_or_heading = bool(
            re.match(r"^[A-Za-z][A-Za-z ]{0,30}:\s", stripped_line)
            or stripped_line.endswith(":")
        )
        if is_label_or_heading or re.match(r"^(?:[-*]|\d+[.)])\s", stripped_line):
            continue
        segments = [
            segment.strip()
            for segment in _SENTENCE_PATTERN.split(stripped_line)
            if segment.strip()
        ]
        for segment in segments:
            word_count = len(segment.split())
            if max_sentence_words is not None and word_count > max_sentence_words:
                findings.append(
                    {
                        "kind": "LONG_SENTENCE",
                        "text": segment,
                        "word_count": word_count,
                        "configured_limit": max_sentence_words,
                        "explanation": "The sentence exceeds the configured readability limit.",
                    }
                )
            if re.search(
                r"\b(?:and|because|but|for|of|that|to|which|with|while)$",
                segment,
                re.IGNORECASE,
            ) or re.match(r"^(?:and|although|because|but|which|while)\b", segment, re.IGNORECASE):
                findings.append(
                    {
                        "kind": "INCOMPLETE_SENTENCE",
                        "text": segment,
                        "explanation": "The sentence appears to end or begin with an unfinished clause.",
                    }
                )
            first_letter = re.search(r"[A-Za-z]", segment)
            if first_letter and segment[first_letter.start()].islower():
                findings.append(
                    {
                        "kind": "INCORRECT_CAPITALIZATION",
                        "text": segment,
                        "explanation": "A sentence appears to begin with a lowercase letter.",
                    }
                )

            repeated_sentence_key = re.sub(r"\W+", " ", segment.casefold()).strip()
            if repeated_sentence_key and repeated_sentence_key in seen_repeated_sentences:
                findings.append(
                    {
                        "kind": "REPEATED_SENTENCE",
                        "text": segment,
                        "explanation": "This sentence repeats earlier wording.",
                    }
                )
            elif repeated_sentence_key:
                seen_repeated_sentences.add(repeated_sentence_key)

        if (
            not is_label_or_heading
            and len(stripped_line.split()) >= 3
            and not stripped_line.endswith((".", "!", "?", ":", ";", ","))
            and not stripped_line.endswith("]")
        ):
            findings.append(
                {
                    "kind": "MISSING_PUNCTUATION",
                    "text": stripped_line,
                    "explanation": "The line appears to end without sentence punctuation.",
                }
            )

    for pattern, replacement in _AGREEMENT_PATTERNS:
        for match in pattern.finditer(draft):
            findings.append(
                {
                    "kind": "SUBJECT_VERB_AGREEMENT",
                    "text": match.group(),
                    "suggestion": f"{match.group(1)} {replacement}",
                    "explanation": "The subject and verb may not agree.",
                }
            )
    return findings


def _suggested_corrections(
    grammar_findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    corrections: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for finding in grammar_findings:
        kind = finding["kind"]
        text = str(finding.get("text", ""))
        correction: str | None = None
        if kind == "REPEATED_WORD":
            correction = re.sub(
                rf"\b{re.escape(str(finding['word']))}\s+{re.escape(str(finding['word']))}\b",
                str(finding["word"]),
                text,
                count=1,
                flags=re.IGNORECASE,
            )
        elif kind == "POSSIBLE_SPELLING_ERROR":
            correction = str(finding["suggestion"])
        elif kind == "MISSING_PUNCTUATION":
            correction = text + "."
        elif kind == "INCORRECT_CAPITALIZATION":
            first_letter = re.search(r"[A-Za-z]", text)
            if first_letter:
                index = first_letter.start()
                correction = text[:index] + text[index].upper() + text[index + 1:]
        elif kind == "SUBJECT_VERB_AGREEMENT":
            correction = str(finding["suggestion"])
        elif kind in ("LONG_SENTENCE", "INCOMPLETE_SENTENCE", "REPEATED_SENTENCE"):
            correction = "Consider shortening, completing, or removing this sentence."

        if correction and correction != text:
            key = (kind, text, correction)
            if key not in seen:
                seen.add(key)
                corrections.append(
                    {
                        "kind": kind,
                        "original_text": text,
                        "suggested_text": correction,
                    }
                )
    return corrections


def _tone_findings(draft: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    folded = draft.casefold()
    for phrase, suggestion in _AGGRESSIVE_PHRASES.items():
        for match in re.finditer(rf"\b{re.escape(phrase)}\b", folded):
            if not _is_instruction_or_negated(folded, match.start()):
                findings.append(
                    {
                        "kind": "AGGRESSIVE_OR_ACCUSATORY",
                        "phrase": match.group(),
                        "suggestion": suggestion,
                    }
                )
    for term in _UNPROFESSIONAL_TERMS:
        for match in re.finditer(rf"\b{re.escape(term)}\b", folded):
            findings.append(
                {
                    "kind": "UNPROFESSIONAL_LANGUAGE",
                    "phrase": match.group(),
                    "suggestion": "Replace the wording with a neutral description of the issue.",
                }
            )
    for term, suggestion in _INFORMAL_TERMS.items():
        for match in re.finditer(rf"\b{re.escape(term)}\b", folded):
            findings.append(
                {
                    "kind": "EXCESSIVELY_INFORMAL",
                    "phrase": match.group(),
                    "suggestion": suggestion,
                }
            )
    for concept, variants in _TERMINOLOGY_VARIANTS.items():
        present_variants = [
            variant
            for variant in variants
            if re.search(rf"\b{re.escape(variant)}\b", folded)
        ]
        if len(present_variants) > 1:
            findings.append(
                {
                    "kind": "INCONSISTENT_TERMINOLOGY",
                    "concept": concept,
                    "terms": present_variants,
                    "suggestion": "Choose one term for this concept and use it consistently.",
                }
            )
    return findings


def _is_instruction_or_negated(
    draft: str,
    start: int,
    *,
    allow_no_discrepancy: bool = False,
) -> bool:
    prefix = draft[max(0, start - 80):start].casefold()
    if re.search(r"\b(?:do not|don't|never)\s+(?:state|claim|say|describe|represent)\b[^.!?;]{0,60}$", prefix):
        return True
    if re.search(r"\b(?:avoid|do not use|don't use)\b[^.!?;]{0,60}$", prefix):
        return True
    if not allow_no_discrepancy and re.search(
        r"\b(?:not|never)\b(?:\s+\w+){0,2}\s+$",
        prefix,
    ):
        return True
    return False


def _has_asserted_phrase(
    draft: str,
    phrases: tuple[str, ...],
    *,
    allow_no_discrepancy: bool = False,
) -> bool:
    for phrase in phrases:
        for match in re.finditer(re.escape(phrase), draft, re.IGNORECASE):
            if not _is_instruction_or_negated(
                draft,
                match.start(),
                allow_no_discrepancy=allow_no_discrepancy,
            ):
                return True
    return False


def _required_information_present(
    field_name: str,
    value: Any,
    draft: str,
) -> bool:
    value_text = str(value).casefold()
    if value_text in draft:
        return True
    if field_name != "reason":
        return False

    source_words = set(_WORD_PATTERN.findall(value_text)) - _REASON_STOP_WORDS
    draft_words = set(_WORD_PATTERN.findall(draft))
    if not source_words:
        return False
    required_matches = min(2, len(source_words))
    return len(source_words & draft_words) >= required_matches


def evaluate_communication_quality(
    payload: CommunicationQualityInput | Mapping[str, Any],
) -> CommunicationQualityResult:
    request = (
        payload
        if isinstance(payload, CommunicationQualityInput)
        else CommunicationQualityInput.model_validate(payload)
    )
    draft = request.communication_draft
    effective_draft = draft or ""
    draft_folded = effective_draft.casefold()
    upstream_findings = _upstream_findings(request)
    source_references = _communication_source_references(request)
    source_numbers, categorized_source_numbers = _source_numbers(
        {
            "dispute": request.dispute,
            "reconciliation": request.reconciliation_result,
            "validation": request.validation_result,
            "payment_validation": request.payment_validation_result,
            "evidence_readiness": request.evidence_readiness_result,
        }
    )
    claim_identifier_matches = list(
        _CLAIM_IDENTIFIER_PATTERN.finditer(effective_draft)
    )
    source_claim_identifiers = _source_claim_identifiers(
        request.dispute,
        request.reconciliation_result,
    )
    if _validation_has_error(request.validation_result, "claimId") or _evidence_conflicts_field(
        request.evidence_readiness_result,
        "claim_id",
    ):
        source_claim_identifiers.clear()
    unsupported_statements: list[dict[str, Any]] = []
    contradictions: list[dict[str, Any]] = []
    for code_system, pattern in _REASON_CODE_PATTERNS.items():
        source_codes, reference_status, code_references = _reason_code_source(
            request,
            code_system,
        )
        for match in pattern.finditer(effective_draft):
            code = match.group(1).upper()
            if code not in source_codes:
                unsupported_statements.append(
                    {
                        "kind": "UNSUPPORTED_REASON_CODE",
                        "code_system": code_system,
                        "value": code,
                        "explanation": (
                            f"The {code_system} code is not present in the supplied workflow context."
                        ),
                        "source_references": code_references,
                    }
                )
            elif reference_status.get(code) != "REFERENCE_MATCH":
                unsupported_statements.append(
                    {
                        "kind": "UNVERIFIED_REASON_CODE",
                        "code_system": code_system,
                        "value": code,
                        "explanation": (
                            f"The {code_system} code has no matching configured reference verification."
                        ),
                        "source_references": code_references,
                    }
                )
    for match in claim_identifier_matches:
        value = match.group(1)
        normalized = re.sub(r"[^a-z0-9]", "", value.casefold())
        if (
            normalized not in source_claim_identifiers
            or _evidence_conflicts_field(
                request.evidence_readiness_result,
                "claim_id",
            )
        ):
            unsupported_statements.append(
                {
                    "kind": "UNSUPPORTED_CLAIM_IDENTIFIER",
                    "field": "claim_id",
                    "value": value,
                    "explanation": (
                        "The claim identifier does not match an identifier in "
                        "the supplied dispute or reconciliation context."
                    ),
                }
            )

    date_matches = list(_DATE_PATTERN.finditer(effective_draft))
    date_source = dict(request.dispute)
    service_date_comparison = (
        request.reconciliation_result.get("comparisons", {}).get("service_date")
        if isinstance(request.reconciliation_result.get("comparisons", {}), Mapping)
        else None
    )
    service_date_unresolved = (
        _validation_has_error(request.validation_result, "serviceDate")
        or _evidence_conflicts_field(
            request.evidence_readiness_result,
            "service_date",
        )
        or (
            isinstance(service_date_comparison, Mapping)
            and _comparison_status(service_date_comparison) != "MATCH"
        )
    )
    if service_date_unresolved:
        date_source.pop("serviceDate", None)
    source_dates = _source_dates(date_source)
    source_service_dates = _source_service_dates(
        request.dispute,
        request.reconciliation_result,
    )
    if service_date_unresolved:
        source_service_dates.clear()
    if isinstance(service_date_comparison, Mapping):
        if (
            _comparison_status(service_date_comparison) == "MATCH"
            and not _evidence_conflicts_field(
                request.evidence_readiness_result,
                "service_date",
            )
        ):
            for key in ("claim_value", "document_value"):
                value = service_date_comparison.get(key)
                if _present(value):
                    normalized = _normalize_date(str(value))
                    if normalized:
                        source_dates.add(normalized)
    for match in date_matches:
        value = match.group()
        normalized = _normalize_date(value)
        prefix = effective_draft[max(0, match.start() - 32):match.start()]
        is_service_date = bool(
            re.search(r"\bservice\s+date\b[^.!?]{0,20}$", prefix, re.IGNORECASE)
        )
        supported_dates = source_service_dates if is_service_date else source_dates
        if normalized is None or normalized not in supported_dates:
            unsupported_statements.append(
                {
                    "kind": "UNSUPPORTED_DATE",
                    "field": "date",
                    "value": value,
                    "explanation": (
                        "The date is invalid or does not appear in the supplied "
                        "dispute and reconciliation context."
                    ),
                }
            )
    service_date_mentions = [
        _normalize_date(match.group())
        for match in date_matches
        if re.search(
            r"\bservice\s+date\b[^.!?]{0,20}$",
            effective_draft[max(0, match.start() - 32):match.start()],
            re.IGNORECASE,
        )
    ]
    distinct_service_dates = {
        value for value in service_date_mentions if value is not None
    }
    if len(distinct_service_dates) > 1:
        contradictions.append(
            {
                "kind": "CONFLICTING_SERVICE_DATES",
                "source_agent": "PY-10",
                "values": sorted(distinct_service_dates),
                "statement": (
                    "The communication refers to more than one service date."
                ),
            }
        )

    excluded_numeric_spans = [
        (match.start(), match.end())
        for match in claim_identifier_matches + date_matches
    ]
    financial_claims: dict[str, set[str]] = {
        category: set() for category in _FINANCIAL_CONTEXTS
    }
    for match in _NUMBER_PATTERN.finditer(effective_draft):
        if any(
            match.start() < end and start < match.end()
            for start, end in excluded_numeric_spans
        ):
            continue
        value = match.group()
        prefix = effective_draft[max(0, match.start() - 48):match.start()]
        if re.search(r"\b(?:section|page|paragraph|item)\s*$", prefix, re.IGNORECASE):
            continue
        category = _financial_context(prefix)
        normalized = _normalize_number(value)
        if category:
            financial_claims[category].add(normalized)
        supported_numbers = (
            categorized_source_numbers.get(category, set())
            if category
            else source_numbers
        )
        financial_value_verified = (
            category is not None
            and _financial_category_verified(request, category)
        )
        if normalized not in supported_numbers or (
            category is not None and not financial_value_verified
        ):
            unsupported_statements.append(
                {
                    "kind": (
                        "UNRESOLVED_FINANCIAL_VALUE"
                        if category and normalized in supported_numbers
                        else "POTENTIALLY_UNSUPPORTED_NUMERIC_CLAIM"
                    ),
                    "value": value,
                    "explanation": (
                        f"The {category} amount is not supported by a matching "
                        "financial field in the supplied workflow context."
                        if category
                        else "The number does not appear in the supplied workflow context."
                    ),
                }
            )
    for category, values in financial_claims.items():
        if len(values) > 1:
            contradictions.append(
                {
                    "kind": "CONFLICTING_FINANCIAL_STATEMENTS",
                    "source_agent": "PY-10",
                    "field": category,
                    "values": sorted(values),
                    "statement": (
                        f"The communication states more than one {category} amount."
                    ),
                }
            )

    normalized_claim_identifiers = {
        re.sub(r"[^a-z0-9]", "", match.group(1).casefold())
        for match in claim_identifier_matches
    }
    if len(normalized_claim_identifiers) > 1:
        contradictions.append(
            {
                "kind": "CONFLICTING_CLAIM_IDENTIFIERS",
                "source_agent": "PY-10",
                "values": [match.group(1) for match in claim_identifier_matches],
                "statement": (
                    "The communication refers to more than one claim identifier."
                ),
            }
        )

    reconciliation_status = str(
        request.reconciliation_result.get("status", "")
    ).upper()
    if reconciliation_status in (
        "DISCREPANCIES_FOUND",
        "MISMATCH",
        "INVALID_DATA",
        "DOCUMENT_REVIEW_REQUIRED",
    ) and _has_asserted_phrase(
        draft_folded,
        ("fully reconciled", "no discrepancy", "no discrepancies"),
        allow_no_discrepancy=True,
    ):
        contradictions.append(
            {
                "source_agent": "PY-03",
                "statement": "The draft describes reconciliation as complete despite an upstream discrepancy.",
            }
        )

    reconciliation_comparisons = request.reconciliation_result.get(
        "comparisons",
        {},
    )
    if isinstance(reconciliation_comparisons, Mapping):
        for field_name, comparison in reconciliation_comparisons.items():
            if (
                not isinstance(comparison, Mapping)
                or _comparison_status(comparison)
                not in _REVIEW_RECONCILIATION_STATUSES
            ):
                continue
            field_name = str(field_name)
            field_text = re.sub(r"[^a-z0-9]", "", field_name.casefold())
            aliases = {
                "claimid": ("claim id", "claim number", "claim "),
                "servicedate": ("service date",),
                "billedamount": ("billed", "charge"),
                "allowedamount": ("allowed", "eligible amount"),
                "paidamount": ("paid", "payment", "remittance"),
                "carccodes": ("carc",),
                "rarccodes": ("rarc",),
            }.get(field_text, (field_name.replace("_", " "),))
            if not any(alias in draft_folded for alias in aliases):
                continue
            contradictions.append(
                {
                    "source_agent": "PY-03",
                    "field": field_name,
                    "status": _comparison_status(comparison),
                    "claim_value": comparison.get("claim_value"),
                    "document_value": comparison.get("document_value"),
                    "source_document": comparison.get("source_document"),
                    "evidence": comparison.get("evidence", []),
                    "statement": (
                        f"The communication discusses {field_name.replace('_', ' ')}, "
                        "which has an unresolved reconciliation finding."
                    ),
                }
            )

    for issue in _validation_issues(request.validation_result):
        if str(issue.get("severity", "")).upper() != "ERROR":
            continue
        field_name = str(issue.get("field", "")).strip()
        normalized_field = re.sub(
            r"[^a-z0-9]",
            "",
            field_name.casefold().split(".")[-1],
        )
        field_aliases = {
            "claimid": ("claim id", "claim number"),
            "servicedate": ("service date",),
            "billedamount": ("billed amount", "billed"),
            "allowedamount": ("allowed amount", "allowed"),
            "paidamount": ("paid amount", "payment"),
        }.get(normalized_field, (normalized_field,))
        if field_name and any(
            re.search(rf"\b{re.escape(alias)}\b", draft_folded)
            for alias in field_aliases
        ):
            contradictions.append(
                {
                    "source_agent": "PY-04",
                    "field": field_name,
                    "rule_id": issue.get("rule_id"),
                    "statement": (
                        "The communication refers to information with an upstream "
                        "validation error."
                    ),
                    "explanation": issue.get("message"),
                }
            )

    payment_status = str(
        request.payment_validation_result.get("status", "")
    ).upper()
    if payment_status in ("FAILED", "INVALID", "REVIEW_REQUIRED", "INCOMPLETE") and _has_asserted_phrase(
        draft_folded,
        ("payment passed", "payment validated", "paid in full"),
    ):
        contradictions.append(
            {
                "source_agent": "PY-06",
                "statement": "The draft describes payment as resolved despite an upstream payment finding.",
            }
        )
    if payment_status in ("FAILED", "INVALID", "REVIEW_REQUIRED", "INCOMPLETE"):
        payment_issues = _validation_issues(request.payment_validation_result)
        payment_fields = {
            re.sub(r"[^a-z0-9]", "", str(issue.get("field", "")).casefold())
            for issue in payment_issues
            if issue.get("field")
        }
        financial_labels = {
            "billedamount": ("billed", "charge"),
            "allowedamount": ("allowed", "eligible amount"),
            "paidamount": ("paid", "payment", "remittance"),
            "disputedamount": ("dispute amount", "amount in dispute"),
        }
        for field_name, labels in financial_labels.items():
            if field_name in payment_fields and any(
                re.search(rf"\b{re.escape(label)}\b", draft_folded)
                for label in labels
            ):
                contradictions.append(
                    {
                        "source_agent": "PY-06",
                        "field": field_name,
                        "statement": (
                            "The communication discusses a financial field with "
                            "an unresolved payment-validation finding."
                        ),
                        "upstream_findings": [
                            dict(issue)
                            for issue in payment_issues
                            if re.sub(
                                r"[^a-z0-9]",
                                "",
                                str(issue.get("field", "")).casefold(),
                            )
                            == field_name
                        ],
                    }
                )

    readiness_status = str(
        request.evidence_readiness_result.get("readiness_status", "")
    ).upper()
    if readiness_status in ("INCOMPLETE", "REVIEW_REQUIRED", "NOT_ASSESSED") and _has_asserted_phrase(
        draft_folded,
        ("all evidence is complete", "all evidence is included"),
    ):
        contradictions.append(
            {
                "source_agent": "PY-09",
                "statement": "The draft describes evidence as complete despite an upstream readiness result.",
            }
        )
    missing_evidence = request.evidence_readiness_result.get(
        "missing_evidence",
        [],
    )
    if isinstance(missing_evidence, list):
        for document_type in missing_evidence:
            if (
                isinstance(document_type, str)
                and re.search(
                    rf"\b{re.escape(document_type.casefold())}\b"
                    r".{0,30}\b(?:attached|included|submitted|provided)\b",
                    draft_folded,
                )
            ):
                contradictions.append(
                    {
                        "source_agent": "PY-09",
                        "field": document_type,
                        "statement": (
                            f"The communication says {document_type} evidence is "
                            "present although PY-09 reports it missing."
                        ),
                        "source_references": request.evidence_readiness_result.get(
                            "source_references",
                            [],
                        ),
                    }
                )

    conflicting_evidence = request.evidence_readiness_result.get(
        "conflicting_evidence",
        [],
    )
    if isinstance(conflicting_evidence, list):
        field_aliases = {
            "claimid": ("claim id", "claim number", "claim "),
            "servicedate": ("service date",),
            "billedamount": ("billed", "charge"),
            "allowedamount": ("allowed", "eligible amount"),
            "paidamount": ("paid", "payment", "remittance"),
        }
        for conflict in conflicting_evidence:
            if not isinstance(conflict, Mapping):
                continue
            field_name = str(
                conflict.get("field_name", conflict.get("field", ""))
            )
            normalized_field = re.sub(
                r"[^a-z0-9]",
                "",
                field_name.casefold(),
            )
            aliases = field_aliases.get(
                normalized_field,
                (field_name.replace("_", " ").casefold(),),
            )
            if field_name and any(alias in draft_folded for alias in aliases):
                contradictions.append(
                    {
                        "source_agent": "PY-09",
                        "field": field_name,
                        "status": conflict.get("status", "CONFLICTING_EVIDENCE"),
                        "source_references": request.evidence_readiness_result.get(
                            "source_references",
                            [],
                        ),
                        "statement": (
                            "The communication discusses information that PY-09 "
                            "identified as conflicting across the evidence collection."
                        ),
                    }
                )

    missing_information: list[str] = []
    for field_name in request.required_information:
        value = request.dispute.get(field_name)
        if not _present(value) or not _required_information_present(
            field_name,
            value,
            draft_folded,
        ):
            missing_information.append(field_name)
    configured_missing_information = set(missing_information)
    if request.generate_communication_draft:
        generated_fields = (
            (
                "claimId",
                _verified_comparison_value(
                    request.dispute,
                    request.reconciliation_result,
                    request.validation_result,
                    "claim_id",
                ),
            ),
            (
                "serviceDate",
                _verified_comparison_value(
                    request.dispute,
                    request.reconciliation_result,
                    request.validation_result,
                    "service_date",
                ),
            ),
            (
                "provider",
                request.dispute.get("provider")
                if not _validation_has_error(
                    request.validation_result,
                    "provider",
                )
                else None,
            ),
            (
                "reason",
                None,
            ),
        )
        for field_name, value in generated_fields:
            if not _present(value):
                missing_information.append(field_name)
    for issue in _validation_issues(request.validation_result):
        message = str(issue.get("message", ""))
        rule_id = str(issue.get("rule_id", "")).casefold()
        if (
            "missing" in message.casefold()
            or rule_id.startswith("completeness.")
        ):
            field_name = str(issue.get("field", "")).strip()
            missing_information.append(
                field_name.split(".")[-1] if field_name else message
            )
    if (
        str(request.validation_result.get("status", "")).upper() == "INCOMPLETE"
        and not request.validation_result.get("issues")
    ):
        missing_information.append("PY-04 validation is incomplete.")
    reported_missing_evidence = request.evidence_readiness_result.get(
        "missing_evidence",
        [],
    )
    if isinstance(reported_missing_evidence, list):
        missing_information.extend(
            f"Evidence: {item}"
            for item in reported_missing_evidence
            if isinstance(item, str) and item.strip()
        )
    missing_information = list(dict.fromkeys(missing_information))

    clarity_score: float | None = None
    evaluated_checks: list[dict[str, Any]] = []
    if request.max_sentence_words is not None:
        sentences = [
            sentence.strip()
            for sentence in _SENTENCE_PATTERN.split(effective_draft)
            if sentence.strip()
        ]
        if not sentences and effective_draft.strip():
            sentences = [effective_draft.strip()]
        acceptable = sum(
            len(sentence.split()) <= request.max_sentence_words
            for sentence in sentences
        )
        clarity_score = (
            round(100 * acceptable / len(sentences), 2)
            if sentences
            else 0.0
        )
        evaluated_checks.append(
            {
                "rule_id": "MAX_SENTENCE_WORDS",
                "configured_limit": request.max_sentence_words,
                "sentences_checked": len(sentences),
                "sentences_within_limit": acceptable,
                "score": clarity_score,
            }
        )

    matched_tone_terms = [
        term
        for term in request.tone_review_terms
        if _has_asserted_phrase(draft_folded, (term,))
    ]
    if request.tone_review_terms:
        tone_assessment = (
            "REVIEW_TERMS_FOUND"
            if matched_tone_terms
            else "NO_CONFIGURED_REVIEW_TERMS_FOUND"
        )
        evaluated_checks.append(
            {
                "rule_id": "CONFIGURED_TONE_REVIEW_TERMS",
                "matched_terms": matched_tone_terms,
                "configured_terms": request.tone_review_terms,
            }
        )
    else:
        tone_assessment = "NOT_ASSESSED_NO_TONE_RULES_CONFIGURED"

    completeness_score: float | None = None
    if request.required_information:
        completeness_score = round(
            100
            * (
                len(request.required_information)
                - len(
                    configured_missing_information.intersection(
                        request.required_information
                    )
                )
            )
            / len(request.required_information),
            2,
        )
        evaluated_checks.append(
            {
                "rule_id": "REQUIRED_INFORMATION_PRESENT",
                "configured_fields": list(request.required_information),
                "missing_fields": missing_information,
                "score": completeness_score,
            }
        )

    generated_draft = (
        _generated_template(request)
        if request.generate_communication_draft
        else None
    )
    suggested_improvements: list[str] = []
    if not effective_draft and not generated_draft:
        suggested_improvements.append(
            "Provide a communication draft or request a draft generated from the available dispute context."
        )
    if missing_information:
        suggested_improvements.append(
            "Add the configured missing information before requesting human approval."
        )
    if contradictions:
        suggested_improvements.append(
            "Resolve the listed contradictions against the upstream agent results."
        )
    if unsupported_statements:
        suggested_improvements.append(
            "Verify numeric, date, or identifier statements that are not supported by the supplied workflow context."
        )
    ambiguous_statements = []
    for phrase in _AMBIGUOUS_PHRASES:
        for match in re.finditer(rf"\b{re.escape(phrase)}\b", draft_folded):
            if not _is_instruction_or_negated(draft_folded, match.start()):
                ambiguous_statements.append(
                    {
                        "kind": (
                            "UNCLEAR_REQUEST"
                            if phrase in _UNCLEAR_REQUEST_PHRASES
                            else "AMBIGUOUS_WORDING"
                        ),
                        "phrase": phrase,
                        "explanation": (
                            "The requested action or timing is not specific."
                            if phrase in _UNCLEAR_REQUEST_PHRASES
                            else "The wording may leave the requested action or timing unclear."
                        ),
                    }
                )
    grammar_findings = _grammar_findings(
        effective_draft,
        request.max_sentence_words,
    )
    tone_findings = _tone_findings(effective_draft)
    terminology_findings = [
        finding
        for finding in tone_findings
        if finding.get("kind") == "INCONSISTENT_TERMINOLOGY"
    ]
    tone_findings = [
        finding
        for finding in tone_findings
        if finding.get("kind") != "INCONSISTENT_TERMINOLOGY"
    ]
    suggested_corrections = _suggested_corrections(
        grammar_findings,
    )
    if ambiguous_statements:
        suggested_improvements.append(
            "Clarify vague wording, timing, or requested action before human approval."
        )
    if grammar_findings:
        suggested_improvements.append(
            "Review the limited heuristic grammar findings and suggested corrections before approval."
        )
    if tone_findings:
        suggested_improvements.append(
            "Replace aggressive, unprofessional, or informal wording with neutral professional language."
        )
    if terminology_findings:
        suggested_improvements.append(
            "Use consistent terminology throughout the communication."
        )
    if any(item.get("kind") == "UNCLEAR_REQUEST" for item in ambiguous_statements):
        suggested_improvements.append(
            "State the requested action and any needed timeframe explicitly."
        )
    if effective_draft or generated_draft:
        suggested_improvements.append(
            "Review tone and all factual statements before external use; no external language model was used."
        )
    if matched_tone_terms:
        suggested_improvements.append(
            "Review wording flagged by the configured tone terms before approval."
        )

    has_communication = bool(effective_draft or generated_draft)
    if matched_tone_terms:
        tone_assessment = "REVIEW_TERMS_FOUND"
    elif tone_findings:
        tone_assessment = "PROFESSIONALISM_REVIEW_REQUIRED"

    quality_score: float | None = None
    evaluation_dimensions: list[dict[str, Any]] = []
    identified_issues: list[dict[str, Any]] = []
    explanation: str | None = None
    ai_evaluation_dict: dict[str, Any] | None = None
    suggested_draft_improvement: dict[str, Any] | None = None
    ai_execution: dict[str, Any] | None = None
    ai_enrichment: dict[str, Any] | None = None
    suggested_improvements_clean = [
        item
        for item in dict.fromkeys(suggested_improvements)
        if "no external language model was used" not in item.lower()
    ]

    if not has_communication:
        ai_execution = {
            "mandatory": True,
            "mandatory_when_draft_present": True,
            "executed": False,
            "status": "SKIPPED_NO_DRAFT",
            "message": "No communication draft or generated draft was supplied for AI evaluation.",
        }
    else:
        target_draft = effective_draft or generated_draft or ""
        try:
            llm_service = get_shared_llm_service()
        except LLMConfigurationError:
            llm_service = None

        if llm_service is None or not llm_service.is_enabled:
            err_code = "LLM_CONFIGURATION_ERROR" if llm_service is None else "LLM_DISABLED"
            fallback_cfg = getattr(llm_service, "config", None) or get_llm_config()
            ai_execution = {
                "mandatory": True,
                "executed": False,
                "status": "CREDENTIALS_MISSING",
                "provider": fallback_cfg.provider,
                "model": fallback_cfg.model or None,
                "latency_ms": None,
                "error_code": err_code,
                "message": "AI communication quality credentials are missing or AI mode is disabled.",
                "redaction_applied": False,
            }
            ai_enrichment = {
                "available": False,
                "status": "UNAVAILABLE",
                "source": "DETERMINISTIC_FALLBACK",
                "error_code": "LLM_ERROR",
                "provider_error_code": err_code,
                "message": "AI evaluation unavailable; human review required before sending.",
                "material_review_required": True,
                "redaction_applied": False,
            }
            explanation = "AI communication quality evaluation could not execute; mandatory human review is required."
            suggested_improvements_clean.append(
                "Configure AI provider credentials or complete manual human review before sending."
            )
        else:
            ai_res = llm_service.evaluate_communication_quality_ai_sync(
                draft_text=target_draft,
                dispute_data=request.dispute,
                upstream_findings=upstream_findings,
                deterministic_findings={
                    "tone_findings": tone_findings,
                    "contradictions": contradictions,
                    "unsupported_statements": unsupported_statements,
                },
            )
            if ai_res.llm_status in ("SUCCEEDED", "MOCK") and ai_res.ai_enrichment_available:
                ai_evaluation_dict = ai_res.model_dump(mode="python")
                quality_score = float(ai_res.quality_score)
                evaluation_dimensions = [d.model_dump(mode="json") for d in ai_res.dimensions]
                identified_issues = [i.model_dump(mode="json") for i in ai_res.identified_issues]
                explanation = ai_res.explanation
                if not matched_tone_terms and not tone_findings:
                    tone_assessment = ai_res.tone_assessment
                dim_map = {d.dimension: d.score for d in ai_res.dimensions}
                if clarity_score is None and "clarity_readability" in dim_map:
                    clarity_score = dim_map["clarity_readability"]
                if completeness_score is None and "completeness" in dim_map:
                    completeness_score = dim_map["completeness"]
                for ai_item in ai_res.ambiguous_or_contradictory_statements:
                    ambiguous_statements.append(
                        {
                            "kind": ai_item.category,
                            "severity": ai_item.severity,
                            "phrase": ai_item.quote,
                            "explanation": ai_item.explanation,
                            "source": "AI_LLM",
                        }
                    )
                suggested_improvements_clean = list(
                    dict.fromkeys([*suggested_improvements_clean, *ai_res.suggested_improvements])
                )
                if ai_res.refined_draft:
                    suggested_draft_improvement = {
                        "refined_draft": ai_res.refined_draft,
                        "tone_improvements": list(ai_res.suggested_improvements),
                        "grammar_corrections": [],
                        "evidence_citations": [],
                        "source": ai_res.source,
                        "llm_status": ai_res.llm_status,
                        "provider": ai_res.provider,
                        "model": ai_res.model,
                        "latency_ms": ai_res.latency_ms,
                        "ai_enrichment_available": True,
                        "redaction_applied": ai_res.redaction_applied,
                    }
                ai_execution = {
                    "mandatory": True,
                    "executed": True,
                    "status": ai_res.llm_status,
                    "provider": ai_res.provider,
                    "model": ai_res.model,
                    "latency_ms": ai_res.latency_ms,
                    "redaction_applied": ai_res.redaction_applied,
                }
                ai_enrichment = {
                    "available": True,
                    "status": ai_res.llm_status,
                    "source": ai_res.source,
                    "provider": ai_res.provider,
                    "model": ai_res.model,
                    "latency_ms": ai_res.latency_ms,
                    "redaction_applied": ai_res.redaction_applied,
                }
            else:
                fail_status = (
                    "INVALID_RESPONSE"
                    if ai_res.error_code in ("LLM_SCHEMA_ERROR", "LLM_REFUSAL")
                    else "FAILED"
                )
                ai_execution = {
                    "mandatory": True,
                    "executed": False,
                    "status": fail_status,
                    "provider": ai_res.provider,
                    "model": ai_res.model,
                    "latency_ms": ai_res.latency_ms,
                    "error_code": ai_res.error_code or "LLM_ERROR",
                    "message": ai_res.error_message or "AI communication evaluation failed.",
                    "redaction_applied": ai_res.redaction_applied,
                }
                ai_enrichment = {
                    "available": False,
                    "status": "UNAVAILABLE",
                    "source": "DETERMINISTIC_FALLBACK",
                    "error_code": "LLM_ERROR",
                    "provider_error_code": ai_res.error_code or "LLM_ERROR",
                    "message": ai_res.error_message or "AI communication evaluation failed.",
                    "material_review_required": True,
                    "redaction_applied": ai_res.redaction_applied,
                }
                explanation = f"AI communication evaluation failed ({fail_status}); mandatory human review is required."
                suggested_improvements_clean.append(
                    "AI communication quality evaluation failed; review draft manually before approval."
                )

    return CommunicationQualityResult(
        communication_status=(
            "REVIEW_REQUIRED" if has_communication else "NO_DRAFT"
        ),
        clarity_score=clarity_score,
        completeness_score=completeness_score,
        quality_score=quality_score,
        tone_assessment=tone_assessment,
        evaluation_dimensions=evaluation_dimensions,
        identified_issues=identified_issues,
        explanation=explanation,
        missing_information=missing_information,
        contradictions=contradictions,
        unsupported_statements=unsupported_statements,
        ambiguous_statements=ambiguous_statements,
        tone_findings=tone_findings,
        terminology_findings=terminology_findings,
        grammar_findings=grammar_findings,
        upstream_findings=upstream_findings,
        source_references=source_references,
        suggested_improvements=suggested_improvements_clean,
        suggested_corrections=suggested_corrections,
        template_used=request.communication_template if generated_draft else None,
        generated_draft=generated_draft,
        original_draft=draft,
        human_review_required=has_communication,
        evaluated_checks=evaluated_checks,
        ai_evaluation=ai_evaluation_dict,
        suggested_draft_improvement=suggested_draft_improvement,
        ai_execution=ai_execution,
        ai_enrichment=ai_enrichment,
    )
