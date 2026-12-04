from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from .financial_amount_service import FinancialAmountError, parse_financial_amount


def normalize_identifier(value: Any) -> str | None:
    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple, set)):
        return None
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
    try:
        return parse_financial_amount(value)
    except FinancialAmountError:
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


def _is_missing(value: Any) -> bool:
    return (
        value is None
        or (isinstance(value, str) and not value.strip())
        or (isinstance(value, (list, tuple, set)) and not value)
    )


def compare_values(
    dispute_value: Any,
    document_value: Any,
    data_type: str,
) -> dict[str, Any]:
    if _is_missing(dispute_value):
        return {
            "status": "NOT_AVAILABLE",
            "dispute_value": dispute_value,
            "document_value": document_value,
        }

    if _is_missing(document_value):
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


def _comparison_outcome(
    claim_value: Any,
    document_value: Any,
    comparison_status: str,
    *,
    has_document_conflict: bool,
) -> str:
    if has_document_conflict:
        return "CONFLICTING_DOCUMENT_VALUES"
    if _is_missing(claim_value) and _is_missing(document_value):
        return "MISSING_IN_BOTH"
    if _is_missing(claim_value):
        return "MISSING_IN_CLAIM"
    if _is_missing(document_value):
        return "MISSING_IN_DOCUMENT"
    return comparison_status


def _field_evidence(
    document_result: Mapping[str, Any],
    field_name: str,
    conflict: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    candidate_map = document_result.get("field_candidates", {})
    candidates = (
        candidate_map.get(field_name)
        if isinstance(candidate_map, Mapping)
        else None
    )
    if (
        not isinstance(candidates, (list, tuple)) or not candidates
    ) and conflict is not None:
        candidates = conflict.get("candidates")

    evidence: list[dict[str, Any]] = []
    if isinstance(candidates, (list, tuple)):
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            item: dict[str, Any] = {}
            if "raw_value" in candidate:
                item["value"] = candidate["raw_value"]
            snippet = candidate.get("source_snippet")
            if isinstance(snippet, str) and snippet.strip():
                item["snippet"] = snippet
            location = candidate.get("location")
            if isinstance(location, Mapping):
                item["location"] = dict(location)
            page_number = candidate.get("page_number")
            if isinstance(page_number, int) and not isinstance(page_number, bool):
                item["page_number"] = page_number
            for source_field in ("document_id", "filename"):
                source_value = candidate.get(source_field)
                if isinstance(source_value, str) and source_value.strip():
                    item[source_field] = source_value
            if item:
                evidence.append(item)

    if evidence:
        return evidence

    field_evidence = document_result.get("field_evidence", {})
    snippet = (
        field_evidence.get(field_name)
        if isinstance(field_evidence, Mapping)
        else None
    )
    if isinstance(snippet, str) and snippet.strip():
        return [{"snippet": snippet}]
    return []


def _comparison_explanation(
    field_name: str,
    outcome: str,
    claim_value: Any,
    document_value: Any,
) -> str:
    label = field_name.replace("_", " ")
    if outcome == "MATCH":
        return f"Claim and document {label} values match after normalization."
    if outcome == "MISMATCH":
        return (
            f"Claim {label} value {claim_value!r} differs from document "
            f"value {document_value!r} after normalization."
        )
    if outcome == "MISSING_IN_CLAIM":
        return f"The claim does not provide a {label} value."
    if outcome == "MISSING_IN_DOCUMENT":
        return f"The document does not provide a {label} value."
    if outcome == "MISSING_IN_BOTH":
        return f"Neither the claim nor the document provides a {label} value."
    if outcome == "CONFLICTING_DOCUMENT_VALUES":
        return (
            f"The document contains conflicting {label} candidates; "
            "no candidate was treated as confirmed."
        )
    if outcome == "INVALID_VALUE":
        return (
            f"Claim or document {label} value could not be normalized "
            "using the supported format."
        )
    return f"The {label} comparison could not be completed."


def reconcile_claim(
    dispute: Mapping[str, Any],
    document_result: Mapping[str, Any],
    document_results: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:

    if not isinstance(dispute, Mapping):
        raise TypeError("dispute must be a mapping")

    if not isinstance(document_result, Mapping):
        raise TypeError("document_result must be a mapping")

    if document_results is not None:
        if isinstance(document_results, (str, bytes, bytearray)):
            raise TypeError("document_results must be a sequence of mappings")
        if any(not isinstance(document, Mapping) for document in document_results):
            raise ValueError("Every document result must be a mapping.")
        if len(document_results) > 1:
            merged_document, low_confidence_fields = _merge_document_results(
                document_results
            )
            result = _reconcile_single_document(dispute, merged_document)
            result["document_results"] = [
                {
                    key: document.get(key)
                    for key in ("document_id", "id", "filename", "document_type")
                    if document.get(key) is not None
                }
                for document in document_results
            ]
            result["aggregated_document_result"] = merged_document
            result["low_confidence_fields"] = low_confidence_fields
            if low_confidence_fields:
                result["status"] = "DOCUMENT_REVIEW_REQUIRED"
                result["review_required"] = True
            for comparison in result["comparisons"].values():
                comparison["source_documents"] = [
                    evidence.get("filename") or evidence.get("document_id")
                    for evidence in comparison.get("evidence", [])
                    if evidence.get("filename") or evidence.get("document_id")
                ]
            return result
        if len(document_results) == 1:
            document_result = document_results[0]

    extracted_fields = document_result.get("extracted_fields", {})

    if not isinstance(extracted_fields, Mapping):
        raise ValueError("Document extracted_fields must be a mapping")

    claim_data = dispute.get("claim")
    if claim_data is None:
        claim_data = {}
    elif not isinstance(claim_data, Mapping):
        raise ValueError("Dispute claim must be a mapping when provided.")

    field_mappings = {
        "claim_id": (dispute.get("claimId"), extracted_fields.get("claim_id"), "identifier"),
        "service_date": (dispute.get("serviceDate"), extracted_fields.get("service_date"), "date"),
        "billed_amount": (dispute.get("billedAmount"), extracted_fields.get("billed_amount"), "amount"),
        "allowed_amount": (dispute.get("allowedAmount"), extracted_fields.get("allowed_amount"), "amount"),
        "paid_amount": (dispute.get("paidAmount"), extracted_fields.get("paid_amount"), "amount"),
        "diagnosis_codes": (claim_data.get("diagnosisCodes"), extracted_fields.get("diagnosis_codes"), "codes"),
    }
    if "procedureCodes" in claim_data:
        field_mappings["procedure_codes"] = (
            claim_data.get("procedureCodes"),
            extracted_fields.get("procedure_codes"),
            "codes",
        )
    adjustment_conflicts = document_result.get("field_conflicts", [])
    has_adjustment_conflict = (
        isinstance(adjustment_conflicts, Sequence)
        and not isinstance(adjustment_conflicts, (str, bytes, bytearray))
        and any(
            isinstance(conflict, Mapping)
            and conflict.get("field_name") == "adjustment_amount"
            for conflict in adjustment_conflicts
        )
    )
    has_adjustment_document_value = (
        extracted_fields.get("adjustment_amount") is not None
        or has_adjustment_conflict
    )
    if (
        ("adjustments" in dispute or "adjustmentAmount" in claim_data)
        and has_adjustment_document_value
    ):
        field_mappings["adjustment_amount"] = (
            dispute.get("adjustments", claim_data.get("adjustmentAmount")),
            extracted_fields.get("adjustment_amount"),
            "amount",
        )
    for field_name, claim_key in (
        ("carc_codes", "carcCodes"),
        ("rarc_codes", "rarcCodes"),
    ):
        if claim_key in claim_data or claim_key in dispute:
            field_mappings[field_name] = (
                claim_data.get(claim_key, dispute.get(claim_key)),
                extracted_fields.get(field_name),
                "codes",
            )

    raw_field_conflicts = document_result.get("field_conflicts", [])
    field_conflicts = (
        [item for item in raw_field_conflicts if isinstance(item, Mapping)]
        if isinstance(raw_field_conflicts, (list, tuple))
        else []
    )
    conflicted_fields = {
        str(item.get("field_name"))
        for item in field_conflicts
        if item.get("field_name")
    }

    conflicts_by_field = {
        str(item.get("field_name")): item
        for item in field_conflicts
        if item.get("field_name")
    }
    document_reference = document_result.get("filename")
    if not isinstance(document_reference, str) or not document_reference.strip():
        document_reference = None

    comparisons: dict[str, dict[str, Any]] = {}
    discrepancies: list[dict[str, Any]] = []

    for field_name, (dispute_value, document_value, data_type) in field_mappings.items():
        has_document_conflict = field_name in conflicted_fields
        if has_document_conflict:
            document_value = None
        comparison = compare_values(
            dispute_value,
            document_value,
            data_type,
        )
        outcome = _comparison_outcome(
            dispute_value,
            document_value,
            comparison["status"],
            has_document_conflict=has_document_conflict,
        )
        evidence = _field_evidence(
            document_result,
            field_name,
            conflicts_by_field.get(field_name),
        )
        comparison.update(
            {
                "field": field_name,
                "claim_value": dispute_value,
                "reconciliation_status": outcome,
                "explanation": _comparison_explanation(
                    field_name,
                    outcome,
                    dispute_value,
                    document_value,
                ),
                "evidence": evidence,
                "source_document": document_reference,
            }
        )
        if has_document_conflict:
            comparison["document_candidates"] = conflicts_by_field[
                field_name
            ].get("candidate_values", [])
        comparisons[field_name] = comparison
        if outcome not in ("MATCH", "NOT_COMPARABLE"):
            discrepancies.append(
                {
                    "field": field_name,
                    "claim_value": dispute_value,
                    "document_value": document_value,
                    "status": outcome,
                    "reconciliation_status": outcome,
                    "explanation": comparison["explanation"],
                    "evidence": evidence,
                    "source_document": document_reference,
                    **(
                        {"document_candidates": comparison["document_candidates"]}
                        if has_document_conflict
                        else {}
                    ),
                }
            )

    statuses = [item["status"] for item in comparisons.values()]

    mismatch_count = statuses.count("MISMATCH")
    invalid_count = statuses.count("INVALID_VALUE")
    matched_count = statuses.count("MATCH")
    unavailable_count = statuses.count("NOT_AVAILABLE")

    document_conflicts = document_result.get("conflicts", [])
    has_document_conflicts = bool(field_conflicts) or (
        isinstance(document_conflicts, Sequence)
        and not isinstance(document_conflicts, (str, bytes, bytearray))
        and bool(document_conflicts)
    )
    document_requires_review = (
        document_result.get("review_required", True)
        or document_result.get("status") != "FIELDS_EXTRACTED"
        or has_document_conflicts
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
        "discrepancies": discrepancies,
        "document_conflicts": {
            "messages": (
                list(document_conflicts)
                if isinstance(document_conflicts, Sequence)
                and not isinstance(document_conflicts, (str, bytes, bytearray))
                else []
            ),
            "fields": field_conflicts,
        },
        "non_comparable_fields": {
            "member_id": {
                "status": "NOT_COMPARABLE",
                "reconciliation_status": "NOT_COMPARABLE",
                "reason": "PY-01 member is free text; PY-02 member_id is an identifier.",
                "document_value": extracted_fields.get("member_id"),
            },
            "provider_id": {
                "status": "NOT_COMPARABLE",
                "reconciliation_status": "NOT_COMPARABLE",
                "reason": "PY-01 provider is free text; PY-02 provider_id is an identifier.",
                "document_value": extracted_fields.get("provider_id"),
            },
            **(
                {}
                if "procedureCodes" in claim_data
                else {
                    "procedure_codes": {
                        "status": "NOT_COMPARABLE",
                        "reconciliation_status": "NOT_COMPARABLE",
                        "reason": (
                            "PY-01 does not provide procedureCodes in the current claim contract."
                        ),
                        "document_value": extracted_fields.get("procedure_codes"),
                    }
                }
            ),
        },
        "document_only_fields": {
            "procedure_codes": extracted_fields.get("procedure_codes"),
            **(
                {}
                if "adjustments" in dispute or "adjustmentAmount" in claim_data
                else {
                    "adjustment_amount": extracted_fields.get(
                        "adjustment_amount"
                    )
                }
            ),
            **{
                field_name: extracted_fields.get(field_name)
                for field_name, claim_key in (
                    ("carc_codes", "carcCodes"),
                    ("rarc_codes", "rarcCodes"),
                )
                if claim_key not in claim_data and claim_key not in dispute
            },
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


_COMPARISON_TYPES = {
    "claim_id": "identifier",
    "service_date": "date",
    "billed_amount": "amount",
    "allowed_amount": "amount",
    "paid_amount": "amount",
    "adjustment_amount": "amount",
    "diagnosis_codes": "codes",
    "procedure_codes": "codes",
    "carc_codes": "codes",
    "rarc_codes": "codes",
}


def _merge_document_results(
    documents: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    extracted_fields_by_document: list[Mapping[str, Any]] = []
    field_names: set[str] = set()
    for document in documents:
        fields = document.get("extracted_fields", {})
        if not isinstance(fields, Mapping):
            raise ValueError("Document extracted_fields must be a mapping.")
        extracted_fields_by_document.append(fields)
        field_names.update(str(name) for name in fields)
        conflicts = document.get("field_conflicts", [])
        if isinstance(conflicts, Sequence) and not isinstance(
            conflicts, (str, bytes, bytearray)
        ):
            field_names.update(
                str(conflict.get("field_name"))
                for conflict in conflicts
                if isinstance(conflict, Mapping) and conflict.get("field_name")
            )

    merged_fields: dict[str, Any] = {}
    merged_candidates: dict[str, list[dict[str, Any]]] = {}
    merged_conflicts: list[dict[str, Any]] = []
    low_confidence_fields: set[str] = set()
    for field_name in sorted(field_names):
        values: list[tuple[Any, dict[str, Any], bool]] = []
        has_source_conflict = False
        for document, extracted in zip(
            documents, extracted_fields_by_document, strict=True
        ):
            source_conflicts = document.get("field_conflicts", [])
            source_conflict = next(
                (
                    conflict
                    for conflict in source_conflicts
                    if isinstance(conflict, Mapping)
                    and conflict.get("field_name") == field_name
                )
                if isinstance(source_conflicts, Sequence)
                and not isinstance(source_conflicts, (str, bytes, bytearray))
                else None,
                None,
            )
            if source_conflict is not None:
                has_source_conflict = True
                candidates = source_conflict.get("candidates", [])
                if isinstance(candidates, Sequence) and not isinstance(
                    candidates, (str, bytes, bytearray)
                ):
                    for candidate in candidates:
                        if isinstance(candidate, Mapping):
                            values.append(
                                (
                                    candidate.get("raw_value", candidate.get("value")),
                                    _with_document_source(candidate, document),
                                    True,
                                )
                            )

            value = extracted.get(field_name)
            if value is None or value == "" or value == []:
                continue
            candidate_map = document.get("field_candidates", {})
            field_candidates = (
                candidate_map.get(field_name, [])
                if isinstance(candidate_map, Mapping)
                else []
            )
            candidates = [
                _with_document_source(candidate, document)
                for candidate in field_candidates
                if isinstance(candidate, Mapping)
            ] if isinstance(field_candidates, Sequence) and not isinstance(
                field_candidates, (str, bytes, bytearray)
            ) else []
            if not candidates:
                candidates = [
                    _with_document_source({"raw_value": value}, document)
                ]
            confidence_map = document.get("field_confidences", {})
            confidence = (
                confidence_map.get(field_name)
                if isinstance(confidence_map, Mapping)
                else None
            )
            is_low_confidence = (
                isinstance(confidence, (int, float))
                and not isinstance(confidence, bool)
                and confidence < 0.60
            )
            if is_low_confidence:
                low_confidence_fields.add(field_name)
            values.extend((value, candidate, is_low_confidence) for candidate in candidates)

        candidates_by_value: list[tuple[Any, list[dict[str, Any]]]] = []
        data_type = _COMPARISON_TYPES.get(field_name)
        for value, candidate, _ in values:
            existing = next(
                (
                    item
                    for item in candidates_by_value
                    if data_type is not None
                    and compare_values(item[0], value, data_type)["status"] == "MATCH"
                    or data_type is None and item[0] == value
                ),
                None,
            )
            if existing is None:
                candidates_by_value.append((value, [candidate]))
            elif candidate not in existing[1]:
                existing[1].append(candidate)

        is_conflict = has_source_conflict or len(candidates_by_value) > 1
        if is_conflict:
            all_candidates = [
                candidate
                for _, candidates in candidates_by_value
                for candidate in candidates
            ]
            # Preserve conflicting source candidates even if the extracted value is empty.
            if not all_candidates:
                all_candidates = [candidate for _, candidate, _ in values]
            merged_conflicts.append(
                {
                    "field_name": field_name,
                    "candidate_values": list(
                        dict.fromkeys(
                            str(value)
                            for value, _, _ in values
                            if value is not None
                        )
                    ),
                    "candidates": all_candidates,
                }
            )
            merged_fields[field_name] = None
        elif field_name in low_confidence_fields:
            merged_fields[field_name] = None
        elif candidates_by_value:
            merged_fields[field_name] = candidates_by_value[0][0]
        else:
            merged_fields[field_name] = None

        merged_candidates[field_name] = [
            candidate
            for _, candidates in candidates_by_value
            for candidate in candidates
        ]

    source_references: list[dict[str, Any]] = []
    for document in documents:
        document_id = document.get("document_id", document.get("id"))
        filename = document.get("filename")
        references = document.get("source_references", [])
        if isinstance(references, Sequence) and not isinstance(
            references, (str, bytes, bytearray)
        ):
            source_references.extend(
                {
                    **(
                        {"document_id": str(document_id)}
                        if document_id is not None
                        else {}
                    ),
                    **({"filename": filename} if isinstance(filename, str) else {}),
                    **dict(reference),
                }
                for reference in references
                if isinstance(reference, Mapping)
            )

    review_required = any(
        document.get("review_required") is True
        or document.get("status") != "FIELDS_EXTRACTED"
        or document.get("conflicts")
        or document.get("field_conflicts")
        for document in documents
    ) or bool(merged_conflicts or low_confidence_fields)
    return (
        {
            "status": "NEEDS_MANUAL_REVIEW" if review_required else "FIELDS_EXTRACTED",
            "review_required": review_required,
            "filename": None,
            "extracted_fields": merged_fields,
            "field_candidates": merged_candidates,
            "field_conflicts": merged_conflicts,
            "conflicts": [
                f"Conflicting values were found across uploaded documents for {item['field_name']}."
                for item in merged_conflicts
            ],
            "source_references": source_references,
        },
        sorted(low_confidence_fields),
    )


def _with_document_source(
    candidate: Mapping[str, Any],
    document: Mapping[str, Any],
) -> dict[str, Any]:
    result = dict(candidate)
    document_id = document.get("document_id", document.get("id"))
    filename = document.get("filename")
    if document_id is not None:
        result["document_id"] = str(document_id)
    if isinstance(filename, str) and filename.strip():
        result["filename"] = filename
    return result


def _reconcile_single_document(
    dispute: Mapping[str, Any],
    document_result: Mapping[str, Any],
) -> dict[str, Any]:
    return reconcile_claim(dispute, document_result)
