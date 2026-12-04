import json
import os
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from backend.app.modules.payer_preidr.schemas.agent_results import (
    EvidenceReadinessInput,
    EvidenceReadinessResult,
)
from backend.app.modules.payer_preidr.services.document_classification_service import (
    DOCUMENT_KEYWORDS,
)

DEMO_EVIDENCE_RULES = {
    "professional": ["EOB"],
    "institutional": ["EOB", "CLAIM_FORM"],
    "*": ["EOB"],
}


def load_evidence_rules(raw_rules: str | None = None) -> dict[str, list[str]]:
    """Load configured requirements or clearly synthetic demonstration defaults."""
    raw = raw_rules
    if raw is None:
        raw = os.getenv("PREIDR_EVIDENCE_RULES_JSON")
        if raw is None:
            return {
                claim_type: list(document_types)
                for claim_type, document_types in DEMO_EVIDENCE_RULES.items()
            }
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("PREIDR_EVIDENCE_RULES_JSON must be valid JSON.") from exc
    if not isinstance(parsed, dict) or any(
        not isinstance(key, str)
        or not isinstance(value, list)
        or any(not isinstance(item, str) or not item.strip() for item in value)
        for key, value in parsed.items()
    ):
        raise ValueError(
            "PREIDR_EVIDENCE_RULES_JSON must map claim types to document type lists."
        )
    return {
        key.strip().casefold(): list(dict.fromkeys(item.strip().upper() for item in value))
        for key, value in parsed.items()
    }


def evidence_rule_source(
    rules: Mapping[str, list[str]],
    source: str | None = None,
) -> str:
    if source in {"CONFIGURED", "SYNTHETIC_DEMO", "NOT_CONFIGURED"}:
        return source
    return "CONFIGURED" if rules else "NOT_CONFIGURED"


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_is_present(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_is_present(item) for item in value)
    return True


def _append_recommended_actions(
    target: list[str],
    result: Mapping[str, Any],
) -> None:
    actions = result.get("recommended_actions", [])
    if isinstance(actions, list):
        target.extend(
            action.strip()
            for action in actions
            if isinstance(action, str) and action.strip()
        )


def _reported_conflicts(
    reconciliation_result: Mapping[str, Any],
    document_result: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    conflicts: list[dict[str, Any]] = []
    reconciliation_findings: list[dict[str, Any]] = []
    document_conflicts = document_result.get("conflicts", [])
    if isinstance(document_conflicts, list):
        conflicts.extend(
            {
                "source_agent": "PY-02",
                "status": "CONFLICT_REPORTED",
                "description": item,
            }
            for item in document_conflicts
            if isinstance(item, str) and item.strip()
        )

    field_conflicts = document_result.get("field_conflicts", [])
    if isinstance(field_conflicts, list):
        conflicts.extend(
            {
                **dict(item),
                "source_agent": "PY-02",
                "status": "CONFLICTING_DOCUMENT_VALUES",
            }
            for item in field_conflicts
            if isinstance(item, Mapping)
        )

    comparisons = reconciliation_result.get("comparisons", {})
    if isinstance(comparisons, Mapping):
        for field_name, comparison in comparisons.items():
            if not isinstance(comparison, Mapping):
                continue
            status = comparison.get(
                "reconciliation_status",
                comparison.get("status"),
            )
            normalized_status = str(status).upper()
            comparison_details = {
                **dict(comparison),
                "source_agent": "PY-03",
                "field": str(field_name),
                "status": str(status),
            }
            if normalized_status in (
                "MISMATCH",
                "MISMATCH_REPORTED_UPSTREAM",
                "INVALID_VALUE",
                "INVALID_SOURCE_VALUE",
                "CONFLICTING_DOCUMENT_VALUES",
            ):
                conflicts.append(comparison_details)
            elif normalized_status in (
                "MISSING_IN_CLAIM",
                "MISSING_IN_DOCUMENT",
                "MISSING_IN_BOTH",
                "NOT_AVAILABLE",
            ):
                reconciliation_findings.append(
                    {
                        "code": "RECONCILIATION_INFORMATION_MISSING",
                        **comparison_details,
                    }
                )

    has_reconciliation_conflicts = any(
        item.get("source_agent") == "PY-03" for item in conflicts
    )
    has_reconciliation_findings = bool(reconciliation_findings)
    if (
        not has_reconciliation_conflicts
        and not has_reconciliation_findings
        and reconciliation_result.get("status") in (
            "DISCREPANCIES_FOUND",
            "DOCUMENT_REVIEW_REQUIRED",
            "INVALID_DATA",
            "INSUFFICIENT_DATA",
        )
    ):
        reconciliation_findings.append(
            {
                "code": "RECONCILIATION_REVIEW_REQUIRED",
                "source_agent": "PY-03",
                "status": str(reconciliation_result["status"]),
                "message": "PY-03 reported unresolved reconciliation findings.",
            }
        )
    return conflicts, reconciliation_findings


def _reported_upstream_findings(
    validation_result: Mapping[str, Any],
    payment_validation_result: Mapping[str, Any],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for source_agent, result, review_statuses in (
        (
            "PY-04",
            validation_result,
            {
                "INVALID",
                "INCOMPLETE",
                "CONFLICTS_DETECTED",
                "REVIEW_REQUIRED",
                "FAILED",
            },
        ),
        (
            "PY-06",
            payment_validation_result,
            {"INVALID", "INCOMPLETE", "REVIEW_REQUIRED", "FAILED"},
        ),
    ):
        found_for_agent = False
        for key in ("issues", "warnings", "findings"):
            reported = result.get(key, [])
            if not isinstance(reported, list):
                continue
            for finding in reported:
                if isinstance(finding, Mapping):
                    findings.append(
                        {
                            "code": "UPSTREAM_FINDING",
                            **dict(finding),
                            "source_agent": source_agent,
                        }
                    )
                    found_for_agent = True
        status = result.get("status")
        if status in review_statuses and not found_for_agent:
            findings.append(
                {
                    "code": "UPSTREAM_REVIEW_REQUIRED",
                    "source_agent": source_agent,
                    "status": status,
                    "message": (
                        f"{source_agent} reported {status}; review its result "
                        "before proceeding."
                    ),
                }
            )
    return findings


def _document_reference(
    document: Mapping[str, Any],
    document_id: Any,
    filename: Any,
) -> dict[str, Any]:
    reference: dict[str, Any] = {"source_agent": "PY-02"}
    if _is_present(document_id):
        reference["document_id"] = str(document_id)
    if isinstance(filename, str) and filename.strip():
        reference["filename"] = filename
    document_type = document.get("document_type")
    if isinstance(document_type, str) and document_type.strip():
        reference["document_type"] = document_type
    return reference


def _append_document_sources(
    source_references: list[dict[str, Any]],
    document: Mapping[str, Any],
    document_id: Any,
    filename: Any,
) -> None:
    base_reference = _document_reference(document, document_id, filename)
    source_references.append(dict(base_reference))

    provided_references = document.get("source_references", [])
    if isinstance(provided_references, list):
        source_references.extend(
            {**base_reference, **dict(reference)}
            for reference in provided_references
            if isinstance(reference, Mapping)
        )

    field_evidence = document.get("field_evidence", {})
    if isinstance(field_evidence, Mapping):
        source_references.extend(
            {
                **base_reference,
                "field_name": str(field_name),
                "evidence": evidence,
            }
            for field_name, evidence in field_evidence.items()
            if isinstance(evidence, str) and evidence.strip()
        )

    field_candidates = document.get("field_candidates", {})
    if isinstance(field_candidates, Mapping):
        source_references.extend(
            {
                **base_reference,
                "field_name": str(field_name),
                "value": candidate.get("raw_value"),
                "evidence": candidate.get("source_snippet"),
                "location": candidate.get("location"),
            }
            for field_name, candidates in field_candidates.items()
            if isinstance(candidates, list)
            for candidate in candidates
            if isinstance(candidate, Mapping)
            and (
                _is_present(candidate.get("raw_value"))
                or _is_present(candidate.get("source_snippet"))
            )
        )

    field_conflicts = document.get("field_conflicts", [])
    if isinstance(field_conflicts, list):
        source_references.extend(
            {
                **base_reference,
                "field_name": str(conflict.get("field_name", "")),
                "value": candidate.get("raw_value"),
                "evidence": candidate.get("source_snippet"),
                "location": candidate.get("location"),
            }
            for conflict in field_conflicts
            if isinstance(conflict, Mapping)
            and isinstance(conflict.get("candidates"), list)
            for candidate in conflict["candidates"]
            if isinstance(candidate, Mapping)
            and (
                _is_present(candidate.get("raw_value"))
                or _is_present(candidate.get("source_snippet"))
            )
        )


def _deduplicate_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for finding in findings:
        key = json.dumps(finding, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def _evaluate_document_collection(
    request: EvidenceReadinessInput,
) -> EvidenceReadinessResult:
    raw_documents = request.document_results or []
    documents: list[dict[str, Any]] = []
    available_evidence: list[dict[str, Any]] = []
    source_references: list[dict[str, Any]] = []
    inconclusive_evidence: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    missing_information: list[str] = []
    recommended_actions: list[str] = []
    present_document_types: set[str] = set()
    field_sources: dict[str, list[dict[str, Any]]] = defaultdict(list)
    review_required = False
    seen_document_ids: dict[str, str] = {}
    seen_fingerprints: dict[str, str] = {}
    supported_types = set(DOCUMENT_KEYWORDS) - {"UNKNOWN"}

    for index, raw_document in enumerate(raw_documents, start=1):
        if not isinstance(raw_document, Mapping):
            reason = "PY-02 returned a malformed document result."
            findings.append(
                {
                    "code": "INVALID_DOCUMENT_RESULT",
                    "document_index": index,
                    "message": reason,
                }
            )
            inconclusive_evidence.append(
                {"document_index": index, "reason": reason}
            )
            available_evidence.append(
                {
                    "document_index": index,
                    "document_type": "UNKNOWN",
                    "classification_status": "INVALID_RESULT",
                    "filename": None,
                    "extracted_fields": [],
                    "extracted_values": {},
                    "usability_status": "REQUIRES_REVIEW",
                    "usability_reasons": [reason],
                }
            )
            review_required = True
            continue

        document = dict(raw_document)
        documents.append(document)
        document_id = document.get("document_id", document.get("id"))
        if document_id is not None:
            document_id = str(document_id)
        filename = document.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            filename = None

        try:
            single_result = evaluate_evidence_readiness(
                {
                    "dispute": request.dispute,
                    "document_result": document,
                    "reconciliation_result": {
                        "status": "RECONCILED",
                        "review_required": False,
                        "comparisons": {},
                    },
                    "validation_result": {"status": "VALID", "review_required": False},
                    "payment_validation_result": {
                        "status": "PASSED",
                        "review_required": False,
                    },
                    "evidence_rules": {},
                }
            )
        except ValueError:
            reason = "PY-02 returned invalid extracted-field data for this document."
            findings.append(
                {
                    "code": "INVALID_DOCUMENT_RESULT",
                    "document_index": index,
                    "document_id": document_id,
                    "filename": filename,
                    "message": reason,
                }
            )
            inconclusive_evidence.append(
                {
                    "document_index": index,
                    "document_id": document_id,
                    "filename": filename,
                    "reason": reason,
                }
            )
            available_evidence.append(
                {
                    "document_index": index,
                    **({"document_id": document_id} if document_id else {}),
                    "document_type": "UNKNOWN",
                    "classification_status": "INVALID_RESULT",
                    "filename": filename,
                    "extracted_fields": [],
                    "extracted_values": {},
                    "usability_status": "REQUIRES_REVIEW",
                    "usability_reasons": [reason],
                }
            )
            review_required = True
            continue

        evidence = (
            dict(single_result.available_evidence[0])
            if single_result.available_evidence
            else {
                "document_type": "UNKNOWN",
                "classification_status": "NOT_REPORTED",
                "filename": filename,
                "extracted_fields": [],
                "usability_status": "REQUIRES_REVIEW",
            }
        )
        evidence["document_index"] = index
        if document_id is not None:
            evidence["document_id"] = document_id
        extracted = document.get("extracted_fields", {})
        if not isinstance(extracted, Mapping):
            extracted = {}
        evidence["extracted_values"] = dict(extracted)
        document_field_conflicts = document.get("field_conflicts", [])
        if isinstance(document_field_conflicts, list) and document_field_conflicts:
            evidence["field_conflicts"] = document_field_conflicts
            evidence["unconfirmed_fields"] = list(
                dict.fromkeys(
                    str(conflict.get("field_name"))
                    for conflict in document_field_conflicts
                    if isinstance(conflict, Mapping)
                    and _is_present(conflict.get("field_name"))
                )
            )
        for field in ("review_reasons", "validation_errors"):
            values = document.get(field)
            if isinstance(values, list) and values:
                evidence[field] = values
        for field in (
            "classification_confidence",
            "classification_method",
            "class_probabilities",
            "field_confidences",
            "file_type",
            "page_count",
            "extraction_method",
        ):
            if field in document:
                evidence[field] = document[field]

        document_type = document.get("document_type")
        normalized_type = (
            document_type.strip().upper()
            if isinstance(document_type, str) and document_type.strip()
            else ""
        )
        if normalized_type in supported_types:
            present_document_types.add(normalized_type)
        elif normalized_type in ("", "UNKNOWN", "UNCLASSIFIED"):
            reason = "Document type is unknown or was not classified."
            evidence["usability_status"] = "REQUIRES_REVIEW"
            evidence.setdefault("usability_reasons", []).append(reason)
            inconclusive_evidence.append(
                {
                    "document_index": index,
                    **({"document_id": document_id} if document_id else {}),
                    "filename": filename,
                    "reason": reason,
                }
            )
            findings.append(
                {
                    "code": "DOCUMENT_UNCLASSIFIED",
                    "document_id": document_id,
                    "filename": filename,
                    "message": reason,
                }
            )
            review_required = True
        else:
            reason = f"Document type {normalized_type} is not supported by PY-02."
            evidence["usability_status"] = "REQUIRES_REVIEW"
            evidence.setdefault("usability_reasons", []).append(reason)
            inconclusive_evidence.append(
                {
                    "document_index": index,
                    **({"document_id": document_id} if document_id else {}),
                    "filename": filename,
                    "reason": reason,
                }
            )
            findings.append(
                {
                    "code": "DOCUMENT_TYPE_UNSUPPORTED",
                    "document_id": document_id,
                    "filename": filename,
                    "document_type": normalized_type,
                    "message": reason,
                }
            )
            review_required = True

        fingerprint = document.get("upload_sha256")
        duplicate_of = document.get("duplicate_of")
        if isinstance(fingerprint, str) and fingerprint:
            previous_id = seen_fingerprints.get(fingerprint)
            if previous_id is not None:
                duplicate_of = duplicate_of or previous_id
            else:
                seen_fingerprints[fingerprint] = str(
                    document_id or f"document-{index}"
                )
        if document_id is not None:
            previous_id = seen_document_ids.get(document_id)
            if previous_id is not None:
                duplicate_of = duplicate_of or previous_id
            else:
                seen_document_ids[document_id] = document_id
        if isinstance(duplicate_of, str) and duplicate_of:
            evidence["duplicate_of"] = duplicate_of
            evidence["usability_status"] = "DUPLICATE"
            findings.append(
                {
                    "code": "DUPLICATE_DOCUMENT_UPLOAD",
                    "document_id": document_id,
                    "duplicate_of": duplicate_of,
                    "filename": filename,
                    "message": "This upload duplicates an earlier document and was not counted twice.",
                }
            )

        if single_result.inconclusive_evidence:
            for item in single_result.inconclusive_evidence:
                inconclusive_evidence.append(
                    {
                        "document_index": index,
                        **({"document_id": document_id} if document_id else {}),
                        **dict(item),
                    }
                )
        missing_information.extend(single_result.missing_information)
        for item in single_result.findings:
            if item.get("code") != "EVIDENCE_RULES_NOT_CONFIGURED":
                findings.append(
                    {
                        "document_index": index,
                        **({"document_id": document_id} if document_id else {}),
                        **dict(item),
                    }
                )
        _append_recommended_actions(recommended_actions, document)

        for field_name, value in extracted.items():
            if not _is_present(value):
                continue
            normalized_values = document.get("normalized_values", {})
            normalized_value = (
                normalized_values.get(field_name, value)
                if isinstance(normalized_values, Mapping)
                else value
            )
            value_key = json.dumps(normalized_value, sort_keys=True, default=str)
            field_sources[str(field_name)].append(
                {
                    "document_index": index,
                    "document_id": document_id,
                    "filename": filename,
                    "value": value,
                    "normalized_value": normalized_value,
                    "value_key": value_key,
                }
            )
        conflicts.extend(
            _reported_conflicts({}, document)[0]
        )
        _append_document_sources(
            source_references,
            document,
            document_id,
            filename,
        )
        available_evidence.append(evidence)
        if evidence.get("usability_status") == "REQUIRES_REVIEW":
            review_required = True

    cross_document_conflicts: list[dict[str, Any]] = []
    for field_name, sources in field_sources.items():
        distinct_values = {source["value_key"] for source in sources}
        if len(distinct_values) < 2:
            continue
        conflict = {
            "code": "CROSS_DOCUMENT_FIELD_CONFLICT",
            "source_agent": "PY-02",
            "status": "CONFLICTING_DOCUMENT_VALUES",
            "field_name": field_name,
            "candidate_values": list(
                {
                    source["value_key"]: source["normalized_value"]
                    for source in sources
                }.values()
            ),
            "sources": [
                {
                    key: source[key]
                    for key in ("document_id", "filename", "value")
                    if source.get(key) is not None
                }
                for source in sources
            ],
            "message": f"Supporting documents contain conflicting values for {field_name}.",
        }
        cross_document_conflicts.append(conflict)
        conflicts.append(conflict)
        findings.append(conflict)
        involved_indexes = {
            source["document_index"] for source in sources
        }
        for evidence in available_evidence:
            if evidence.get("document_index") in involved_indexes:
                evidence["usability_status"] = "REQUIRES_REVIEW"
                evidence.setdefault("unconfirmed_fields", []).append(field_name)
                evidence.setdefault("usability_reasons", []).append(
                    f"Conflicting {field_name} values were found across supporting documents."
                )
        inconclusive_evidence.append(
            {
                "field_name": field_name,
                "reason": conflict["message"],
                "sources": conflict["sources"],
            }
        )
        review_required = True

    primary_document = documents[0] if documents else {}
    primary_conflicts, reconciliation_findings = _reported_conflicts(
        request.reconciliation_result,
        primary_document,
    )
    conflicts.extend(primary_conflicts)
    upstream_findings = _reported_upstream_findings(
        request.validation_result,
        request.payment_validation_result,
    )
    review_required = bool(
        review_required
        or conflicts
        or reconciliation_findings
        or upstream_findings
        or any(
            document.get("review_required") is True
            for document in documents
        )
        or request.reconciliation_result.get("review_required") is True
        or request.reconciliation_result.get("status")
        in (
            "DISCREPANCIES_FOUND",
            "DOCUMENT_REVIEW_REQUIRED",
            "INVALID_DATA",
            "INSUFFICIENT_DATA",
        )
        or request.validation_result.get("review_required") is True
        or request.validation_result.get("status")
        in (
            "INVALID",
            "INCOMPLETE",
            "CONFLICTS_DETECTED",
            "REVIEW_REQUIRED",
            "FAILED",
        )
        or request.payment_validation_result.get("review_required") is True
        or request.payment_validation_result.get("status")
        in ("INVALID", "INCOMPLETE", "REVIEW_REQUIRED", "FAILED")
    )

    claim_type = str(request.dispute.get("claimType") or "").strip().casefold()
    normalized_rules = {
        key.strip().casefold(): values
        for key, values in request.evidence_rules.items()
    }
    required_documents = normalized_rules.get(
        claim_type,
        normalized_rules.get("*", []),
    )
    rule_source = evidence_rule_source(
        request.evidence_rules,
        request.evidence_rule_source,
    )
    missing_evidence = [
        item
        for item in required_documents
        if item.strip().upper() not in present_document_types
    ]
    if not required_documents:
        findings.append(
            {
                "code": "EVIDENCE_RULES_NOT_CONFIGURED",
                "message": "Required evidence completeness was not assessed because no rule applies to this claim type.",
            }
        )
    elif rule_source == "SYNTHETIC_DEMO":
        findings.append(
            {
                "code": "SYNTHETIC_DEMO_EVIDENCE_RULES",
                "message": (
                    "Readiness uses illustrative demonstration requirements; "
                    "they are not payer policy or regulatory criteria."
                ),
            }
        )
    if missing_evidence:
        findings.extend(
            {
                "code": "REQUIRED_DOCUMENT_MISSING",
                "document_type": item,
                "message": f"Configured evidence requirement is not present: {item}.",
            }
            for item in missing_evidence
        )
        recommended_actions.extend(
            f"Provide the configured {item} supporting document."
            for item in missing_evidence
        )

    if conflicts:
        findings.append(
            {
                "code": "CONFLICTING_EVIDENCE_REPORTED",
                "message": "One or more documents or upstream agents reported conflicting evidence.",
            }
        )
    findings.extend(reconciliation_findings)
    findings.extend(upstream_findings)
    for finding in reconciliation_findings:
        field_name = finding.get("field")
        status = finding.get("status")
        if status == "MISSING_IN_DOCUMENT":
            recommended_actions.append(
                f"Provide supporting-document information for {field_name}."
            )
        elif status == "MISSING_IN_CLAIM":
            recommended_actions.append(f"Resolve missing claim information for {field_name}.")
        elif status == "MISSING_IN_BOTH":
            recommended_actions.append(
                f"Obtain claim and supporting-document information for {field_name}."
            )
    for finding in upstream_findings:
        action = finding.get("recommended_action")
        recommended_actions.append(
            action.strip()
            if isinstance(action, str) and action.strip()
            else f"Review {finding['source_agent']} findings before proceeding."
        )
    if review_required:
        recommended_actions.append(
            "Review the inconclusive or conflicting evidence before proceeding."
        )

    if missing_evidence:
        readiness_status = "INCOMPLETE"
    elif review_required:
        readiness_status = "REVIEW_REQUIRED"
    elif not required_documents:
        readiness_status = "NOT_ASSESSED"
    else:
        readiness_status = "READY"

    return EvidenceReadinessResult(
        readiness_status=readiness_status,
        evidence_rule_source=rule_source,
        evidence_score=None,
        available_evidence=available_evidence,
        missing_evidence=missing_evidence,
        missing_information=list(dict.fromkeys(missing_information)),
        inconclusive_evidence=inconclusive_evidence,
        conflicting_evidence=_deduplicate_findings(conflicts),
        review_required=review_required,
        findings=_deduplicate_findings(findings),
        recommended_actions=list(dict.fromkeys(recommended_actions)),
        source_references=source_references,
    )


def evaluate_evidence_readiness(
    payload: EvidenceReadinessInput | Mapping[str, Any],
) -> EvidenceReadinessResult:
    request = (
        payload
        if isinstance(payload, EvidenceReadinessInput)
        else EvidenceReadinessInput.model_validate(payload)
    )
    if request.document_results is not None:
        return _evaluate_document_collection(request)
    dispute = request.dispute
    document = request.document_result
    extracted = document.get("extracted_fields", {})
    if not isinstance(extracted, Mapping):
        raise ValueError("document_result.extracted_fields must be a mapping.")

    filename = document.get("filename")
    document_type = document.get("document_type")
    classification_status = document.get("status")
    field_evidence = document.get("field_evidence", {})
    if not isinstance(field_evidence, Mapping):
        field_evidence = {}
    field_candidates = document.get("field_candidates", {})
    if not isinstance(field_candidates, Mapping):
        field_candidates = {}
    field_conflicts = document.get("field_conflicts", [])
    if not isinstance(field_conflicts, list):
        field_conflicts = []
    provided_references = document.get("source_references", [])
    if not isinstance(provided_references, list):
        provided_references = []
    usable_extracted_fields = sorted(
        str(name)
        for name, value in extracted.items()
        if _is_present(value)
    )

    available_evidence: list[dict[str, Any]] = []
    source_references: list[dict[str, Any]] = []
    document_id = document.get("document_id", document.get("id"))
    has_document_record = bool(
        _is_present(filename)
        or _is_present(document_type)
        or _is_present(document_id)
        or _is_present(classification_status)
        or extracted
        or field_evidence
        or field_candidates
        or field_conflicts
        or provided_references
    )
    if has_document_record:
        has_usable_document = bool(
            _is_present(document_type)
            and str(document_type).strip().upper() != "UNKNOWN"
            and classification_status in ("FIELDS_EXTRACTED", "CLASSIFIED")
            and usable_extracted_fields
            and document.get("review_required") is not True
            and not document.get("review_reasons")
            and not document.get("validation_errors")
            and not document.get("field_conflicts")
            and not document.get("conflicts")
        )
        available_evidence.append(
            {
                **(
                    {"document_id": document_id}
                    if _is_present(document_id)
                    else {}
                ),
                "document_type": document_type or "UNKNOWN",
                "classification_status": classification_status or "NOT_REPORTED",
                "filename": filename,
                "extracted_fields": usable_extracted_fields,
                "usability_status": (
                    "USABLE" if has_usable_document else "REQUIRES_REVIEW"
                ),
            }
        )
        source_references.append(
            {
                "source_agent": "PY-02",
                **(
                    {"document_id": document_id}
                    if _is_present(document_id)
                    else {}
                ),
                "filename": filename,
                "document_type": document_type or "UNKNOWN",
            }
        )
        source_references.extend(
            {
                "source_agent": "PY-02",
                **(
                    {"document_id": document_id}
                    if _is_present(document_id)
                    else {}
                ),
                **dict(reference),
            }
            for reference in provided_references
            if isinstance(reference, Mapping)
        )
        source_references.extend(
            {
                "source_agent": "PY-02",
                **(
                    {"document_id": document_id}
                    if _is_present(document_id)
                    else {}
                ),
                "filename": filename,
                "field_name": str(field_name),
                "evidence": evidence,
            }
            for field_name, evidence in field_evidence.items()
            if isinstance(evidence, str) and evidence.strip()
        )
        source_references.extend(
            {
                "source_agent": "PY-02",
                **(
                    {"document_id": document_id}
                    if _is_present(document_id)
                    else {}
                ),
                "filename": filename,
                "field_name": str(field_name),
                "value": candidate.get("raw_value"),
                "evidence": candidate.get("source_snippet"),
                "location": candidate.get("location"),
            }
            for field_name, candidates in field_candidates.items()
            if isinstance(candidates, list)
            for candidate in candidates
            if isinstance(candidate, Mapping)
            and (
                _is_present(candidate.get("raw_value"))
                or _is_present(candidate.get("source_snippet"))
            )
        )
        source_references.extend(
            {
                "source_agent": "PY-02",
                **(
                    {"document_id": document_id}
                    if _is_present(document_id)
                    else {}
                ),
                "filename": filename,
                "field_name": str(conflict.get("field_name", "")),
                "value": candidate.get("raw_value"),
                "evidence": candidate.get("source_snippet"),
                "location": candidate.get("location"),
            }
            for conflict in field_conflicts
            if isinstance(conflict, Mapping)
            and isinstance(conflict.get("candidates"), list)
            for candidate in conflict["candidates"]
            if isinstance(candidate, Mapping)
            and (
                _is_present(candidate.get("raw_value"))
                or _is_present(candidate.get("source_snippet"))
            )
        )

    claim_type = str(dispute.get("claimType") or "").strip().casefold()
    normalized_rules = {
        key.strip().casefold(): values
        for key, values in request.evidence_rules.items()
    }
    required_documents = normalized_rules.get(
        claim_type,
        normalized_rules.get("*", []),
    )
    rule_source = evidence_rule_source(
        request.evidence_rules,
        request.evidence_rule_source,
    )
    known_document_types = {
        str(document_type).strip().upper()
    } if _is_present(document_type) else set()
    missing_evidence = [
        item
        for item in required_documents
        if item.strip().upper() not in known_document_types
    ]

    review_reasons = document.get("review_reasons", [])
    validation_errors = document.get("validation_errors", [])
    missing_information = list(
        dict.fromkeys(
            item.strip()
            for collection in (review_reasons, validation_errors)
            if isinstance(collection, list)
            for item in collection
            if isinstance(item, str) and item.strip()
        )
    )
    has_document = has_document_record
    no_usable_extracted_fields = has_document and not usable_extracted_fields
    if no_usable_extracted_fields:
        missing_information.append(
            "No usable information was extracted from the document."
        )

    inconclusive_evidence: list[dict[str, Any]] = []
    if not _is_present(document_type) or str(document_type).upper() == "UNKNOWN":
        if available_evidence:
            inconclusive_evidence.append(
                {
                    "filename": filename,
                    "reason": "Document type is unknown or was not classified.",
                }
            )
    if document.get("review_required") is True or (
        available_evidence
        and classification_status not in ("FIELDS_EXTRACTED", "CLASSIFIED")
    ):
        inconclusive_evidence.append(
            {
                "filename": filename,
                "reason": "Document processing is incomplete or requires manual review.",
            }
        )
    if missing_information:
        inconclusive_evidence.append(
            {
                "filename": filename,
                "reason": "PY-02 reported missing, incomplete, or invalid extracted information.",
            }
        )

    conflicts, reconciliation_findings = _reported_conflicts(
        request.reconciliation_result,
        document,
    )
    upstream_findings = _reported_upstream_findings(
        request.validation_result,
        request.payment_validation_result,
    )
    review_required = bool(
        conflicts
        or reconciliation_findings
        or upstream_findings
        or inconclusive_evidence
        or request.reconciliation_result.get("review_required") is True
        or request.reconciliation_result.get("status")
        in (
            "DISCREPANCIES_FOUND",
            "DOCUMENT_REVIEW_REQUIRED",
            "INVALID_DATA",
            "INSUFFICIENT_DATA",
        )
        or request.validation_result.get("review_required") is True
        or request.validation_result.get("status")
        in (
            "INVALID",
            "INCOMPLETE",
            "CONFLICTS_DETECTED",
            "REVIEW_REQUIRED",
            "FAILED",
        )
        or request.payment_validation_result.get("review_required") is True
        or request.payment_validation_result.get("status")
        in ("INVALID", "INCOMPLETE", "REVIEW_REQUIRED", "FAILED")
    )
    findings: list[dict[str, Any]] = []
    if not required_documents:
        findings.append(
            {
                "code": "EVIDENCE_RULES_NOT_CONFIGURED",
                "message": "Required evidence completeness was not assessed because no rule applies to this claim type.",
            }
        )
    elif rule_source == "SYNTHETIC_DEMO":
        findings.append(
            {
                "code": "SYNTHETIC_DEMO_EVIDENCE_RULES",
                "message": (
                    "Readiness uses illustrative demonstration requirements; "
                    "they are not payer policy or regulatory criteria."
                ),
            }
        )
    if missing_evidence:
        findings.extend(
            {
                "code": "REQUIRED_DOCUMENT_MISSING",
                "document_type": item,
                "message": f"Configured evidence requirement is not present: {item}.",
            }
            for item in missing_evidence
        )
    if conflicts:
        findings.append(
            {
                "code": "CONFLICTING_EVIDENCE_REPORTED",
                "message": "One or more upstream agents reported conflicting evidence.",
            }
        )
    findings.extend(reconciliation_findings)
    findings.extend(upstream_findings)
    if no_usable_extracted_fields or (
        missing_information and not validation_errors
    ):
        findings.append(
            {
                "code": "EVIDENCE_CONTENT_INCOMPLETE",
                "message": "The required document is present, but its extracted content is incomplete.",
                "missing_information": missing_information,
            }
        )
    if isinstance(validation_errors, list) and validation_errors:
        findings.append(
            {
                "code": "INVALID_EXTRACTED_EVIDENCE",
                "message": "PY-02 reported invalid extracted evidence.",
                "missing_information": missing_information,
            }
        )

    actions: list[str] = []
    for result in (
        document,
        request.reconciliation_result,
        request.validation_result,
        request.payment_validation_result,
    ):
        _append_recommended_actions(actions, result)
    actions.extend(
        f"Provide the configured {item} supporting document."
        for item in missing_evidence
    )
    for finding in reconciliation_findings:
        field_name = finding.get("field")
        status = finding.get("status")
        if status == "MISSING_IN_DOCUMENT":
            actions.append(
                f"Provide supporting-document information for {field_name}."
            )
        elif status == "MISSING_IN_CLAIM":
            actions.append(f"Resolve missing claim information for {field_name}.")
        elif status == "MISSING_IN_BOTH":
            actions.append(
                f"Obtain claim and supporting-document information for {field_name}."
            )
    for finding in upstream_findings:
        action = finding.get("recommended_action")
        if isinstance(action, str) and action.strip():
            actions.append(action.strip())
        else:
            actions.append(
                f"Review {finding['source_agent']} findings before proceeding."
            )
    if no_usable_extracted_fields:
        actions.append(
            "Provide a readable document containing usable claim information."
        )
    if review_required:
        actions.append("Review the inconclusive or conflicting evidence before proceeding.")

    if missing_evidence:
        readiness_status = "INCOMPLETE"
    elif review_required:
        readiness_status = "REVIEW_REQUIRED"
    elif not required_documents:
        readiness_status = "NOT_ASSESSED"
    else:
        readiness_status = "READY"

    return EvidenceReadinessResult(
        readiness_status=readiness_status,
        evidence_rule_source=rule_source,
        evidence_score=None,
        available_evidence=available_evidence,
        missing_evidence=missing_evidence,
        missing_information=missing_information,
        inconclusive_evidence=inconclusive_evidence,
        conflicting_evidence=conflicts,
        review_required=review_required,
        findings=findings,
        recommended_actions=list(dict.fromkeys(actions)),
        source_references=source_references,
    )
