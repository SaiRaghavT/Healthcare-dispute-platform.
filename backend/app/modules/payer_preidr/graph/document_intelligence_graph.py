from pathlib import Path
from typing import Any, Optional, TypedDict

from langgraph.graph import StateGraph, START, END

from backend.app.modules.payer_preidr.schemas.document_ocr import OCRResult
from backend.app.modules.payer_preidr.services.document_classification_service import (
    classify_document,
)
from backend.app.modules.payer_preidr.services.document_field_extraction_service import (
    extract_document_fields,
)
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    MAX_FILE_SIZE,
    SUPPORTED_IMAGE_EXTENSIONS,
    DocumentExtractionError,
    extract_document_text,
)
from backend.app.modules.payer_preidr.services.mock_ocr_adapter import (
    MockOCRFixtureNotFound,
    mock_ocr_adapter,
)
from backend.app.modules.payer_preidr.services.real_ocr_adapter import (
    ModularOCRAdapter,
    RealOCREngineUnavailableError,
)

ocr_adapter = ModularOCRAdapter(mock_fallback_adapter=mock_ocr_adapter)


class DocumentIntelligenceState(TypedDict, total=False):
    filename: str
    content: bytes
    document_id: str

    extracted_text: str
    file_type: str
    page_count: Optional[int]
    page_texts: list[str] | None
    character_count: int
    ocr_result: dict[str, Any] | None
    extraction_provider: str
    extraction_mode: str
    extraction_status: str
    source_references: list[dict[str, Any]]

    document_type: str
    classification_confidence: float
    matched_keywords: list[str]
    classification_method: str
    class_probabilities: dict[str, float]
    classification_review_required: bool

    extracted_fields: dict[str, Any]
    field_confidences: dict[str, float]
    overall_quality: float
    field_evidence: dict[str, str]
    field_candidates: dict[str, list[dict[str, Any]]]
    field_conflicts: list[dict[str, Any]]
    normalized_values: dict[str, Any]
    validation_errors: list[str]
    review_reasons: list[str]
    recommended_actions: list[str]
    conflicts: list[str]
    extraction_method: str
    field_extraction_review_required: bool

    status: str
    review_required: bool
    error: str


def _mock_ocr_extraction_state(
    filename: str,
    extension: str,
    document_id: str,
    ocr_result: OCRResult,
) -> dict[str, Any]:
    return {
        "filename": filename,
        "document_id": document_id,
        "file_type": extension.lstrip("."),
        "extracted_text": ocr_result.extracted_text,
        "page_count": ocr_result.page_count,
        "page_texts": ocr_result.page_texts,
        "character_count": len(ocr_result.extracted_text),
        "ocr_result": ocr_result.model_dump(mode="json"),
        "extraction_provider": ocr_result.extraction_provider,
        "extraction_mode": ocr_result.extraction_mode,
        "extraction_status": ocr_result.extraction_status,
        "status": "TEXT_EXTRACTED",
    }


def extract_document_node(state: DocumentIntelligenceState):
    """Extract readable text and metadata from the uploaded document."""

    filename = state["filename"]
    content = state["content"]
    extension = Path(filename).suffix.lower()
    document_id = state.get("document_id", filename)
    if len(content) > MAX_FILE_SIZE:
        raise DocumentExtractionError("Document exceeds the 10 MB size limit.")

    if extension in SUPPORTED_IMAGE_EXTENSIONS:
        try:
            ocr_result = ocr_adapter.extract(
                filename,
                content,
                document_id=document_id,
            )
        except (MockOCRFixtureNotFound, RealOCREngineUnavailableError) as exc:
            raise DocumentExtractionError(str(exc)) from None
        return _mock_ocr_extraction_state(
            filename,
            extension,
            document_id,
            ocr_result,
        )

    try:
        result = extract_document_text(filename=filename, content=content)
    except DocumentExtractionError as exc:
        if not exc.scanned_document:
            raise
        try:
            ocr_result = ocr_adapter.extract(
                filename,
                content,
                document_id=document_id,
            )
        except (MockOCRFixtureNotFound, RealOCREngineUnavailableError):
            raise exc
        return _mock_ocr_extraction_state(
            filename,
            extension,
            document_id,
            ocr_result,
        )

    return {
        "filename": result.filename,
        "document_id": document_id,
        "extracted_text": result.extracted_text,
        "file_type": result.file_type,
        "page_count": result.page_count,
        "page_texts": list(result.page_texts) if result.page_texts is not None else None,
        "character_count": result.character_count,
        "ocr_result": None,
        "extraction_provider": "PY02_NATIVE",
        "extraction_mode": "DIGITAL_TEXT",
        "extraction_status": "EXTRACTED",
        "status": "TEXT_EXTRACTED",
    }


def classify_document_node(state: DocumentIntelligenceState):
    """Identify the document category using ML model with keyword fallback."""

    ocr_result = state.get("ocr_result")
    if isinstance(ocr_result, dict):
        result = OCRResult.model_validate(ocr_result)
        confidence = (
            0.0 if result.extraction_status == "UNREADABLE" else 1.0
        )
        return {
            "document_type": result.document_type,
            "classification_confidence": confidence,
            "matched_keywords": [],
            "classification_method": "MOCK_OCR",
            "class_probabilities": (
                {result.document_type: confidence}
                if confidence
                else {}
            ),
            "classification_review_required": confidence < 0.55,
            "review_reasons": (
                ["Mock OCR fixture is unreadable; manual review is required."]
                if confidence == 0.0
                else []
            ),
            "status": "NEEDS_REVIEW" if confidence == 0.0 else "CLASSIFIED",
        }

    result = classify_document(state["extracted_text"])

    return {
        "document_type": result.document_type,
        "classification_confidence": result.confidence,
        "matched_keywords": list(result.matched_keywords),
        "classification_method": result.method,
        "class_probabilities": result.class_probabilities,
        "classification_review_required": result.review_required,
        "review_reasons": list(result.review_reasons),
        "status": result.status,
    }


def extract_fields_node(state: DocumentIntelligenceState):
    """Extract claim-related fields using contextual NLP with regex fallback."""

    ocr_result_data = state.get("ocr_result")
    if isinstance(ocr_result_data, dict):
        return _extract_mock_ocr_fields(OCRResult.model_validate(ocr_result_data))

    result = extract_document_fields(
        state["extracted_text"],
        document_type=state.get("document_type"),
        source_pages=state.get("page_texts"),
    )

    # Combine existing review reasons (from classification) with field extraction review reasons
    combined_reasons = list(state.get("review_reasons", []))
    for reason in result.review_reasons:
        if reason not in combined_reasons:
            combined_reasons.append(reason)

    return {
        "extracted_fields": {
            "claim_id": result.claim_id,
            "member_id": result.member_id,
            "provider_id": result.provider_id,
            "service_date": result.service_date,
            "billed_amount": result.billed_amount,
            "allowed_amount": result.allowed_amount,
            "paid_amount": result.paid_amount,
            "diagnosis_codes": list(result.diagnosis_codes),
            "procedure_codes": list(result.procedure_codes),
        },
        "field_confidences": result.field_confidences,
        "overall_quality": result.overall_quality,
        "field_evidence": result.field_evidence,
        "field_candidates": result.field_candidates,
        "field_conflicts": list(result.field_conflicts),
        "normalized_values": result.normalized_values,
        "validation_errors": list(result.validation_errors),
        "review_reasons": combined_reasons,
        "recommended_actions": list(result.recommended_actions),
        "conflicts": list(result.conflicts),
        "extraction_method": result.method,
        "field_extraction_review_required": result.review_required,
        "source_references": [
            {
                "document_id": state.get("document_id", state["filename"]),
                "field_name": field_name,
                "page_number": candidate.get("location", {}).get("page", 1),
                "source_snippet": candidate.get("source_snippet", ""),
                "value": candidate.get("raw_value"),
                "source_type": "DIGITAL_TEXT",
            }
            for field_name, candidates in result.field_candidates.items()
            for candidate in candidates
            if isinstance(candidate, dict)
        ],
        "status": result.status,
    }


def _extract_mock_ocr_fields(
    result: OCRResult,
) -> dict[str, Any]:
    extracted_fields = {
        "claim_id": result.claim_id,
        "member_id": result.member_id,
        "provider_id": None,
        "provider_name": result.provider_name,
        "service_date": (
            result.service_date.isoformat() if result.service_date else None
        ),
        "billed_amount": result.billed_amount,
        "allowed_amount": result.allowed_amount,
        "paid_amount": result.paid_amount,
        "adjustment_amount": result.adjustment_amount,
        "diagnosis_codes": result.diagnosis_codes,
        "procedure_codes": result.procedure_codes,
        "carc_codes": result.carc_codes,
        "rarc_codes": result.rarc_codes,
        "code_descriptions": [
            item.model_dump(mode="json") for item in result.code_descriptions
        ],
    }
    field_candidates: dict[str, list[dict[str, Any]]] = {}
    field_evidence: dict[str, str] = {}
    source_references = [
        item.model_dump(mode="json") for item in result.source_references
    ]
    for reference in source_references:
        field_name = reference["field_name"]
        candidate = {
            "raw_value": reference.get("value"),
            "source_snippet": reference["source_snippet"],
            "location": {"page": reference["page_number"]},
        }
        field_candidates.setdefault(field_name, []).append(candidate)
        field_evidence.setdefault(field_name, reference["source_snippet"])

    field_conflicts = [
        {
            "field_name": conflict.field_name,
            "candidate_values": [
                candidate.value for candidate in conflict.candidates
            ],
            "candidates": [
                {
                    "raw_value": candidate.value,
                    "source_snippet": candidate.source_snippet,
                    "location": {"page": candidate.page_number},
                }
                for candidate in conflict.candidates
            ],
        }
        for conflict in result.conflicting_fields
    ]
    conflict_names = {
        conflict.field_name for conflict in result.conflicting_fields
    }
    for field_name in conflict_names:
        field_candidates[field_name] = next(
            item["candidates"]
            for item in field_conflicts
            if item["field_name"] == field_name
        )

    reasons = [
        f"Required field {field_name.replace('_', ' ')} was not extracted."
        for field_name in result.missing_fields
    ]
    reasons.extend(
        f"Conflicting values were found for {field_name.replace('_', ' ')}."
        for field_name in conflict_names
    )
    low_confidence_fields = [
        field_name
        for field_name, confidence in result.field_confidence.items()
        if confidence < 0.60 and field_name not in result.missing_fields
    ]
    reasons.extend(
        f"Low-confidence OCR value requires review: {field_name.replace('_', ' ')}."
        for field_name in low_confidence_fields
    )
    if result.extraction_status == "UNREADABLE":
        reasons.append("Mock OCR fixture is unreadable; no fields were extracted.")

    confidence_values = [
        value
        for field_name, value in result.field_confidence.items()
        if field_name not in result.missing_fields
    ]
    overall_quality = (
        sum(confidence_values) / len(confidence_values)
        if confidence_values
        else 0.0
    )
    review_required = bool(reasons) or result.extraction_status != "SUCCESS"
    return {
        "extracted_fields": extracted_fields,
        "field_confidences": result.field_confidence,
        "overall_quality": overall_quality,
        "field_evidence": field_evidence,
        "field_candidates": field_candidates,
        "field_conflicts": field_conflicts,
        "normalized_values": {
            field_name: value
            for field_name, value in extracted_fields.items()
            if value is not None
        },
        "validation_errors": [],
        "review_reasons": reasons,
        "recommended_actions": (
            ["Manually verify the missing, conflicting, or low-confidence fields."]
            if review_required
            else []
        ),
        "conflicts": [
            f"Conflicting values for {field_name}."
            for field_name in sorted(conflict_names)
        ],
        "extraction_method": "MOCK_OCR",
        "field_extraction_review_required": review_required,
        "source_references": source_references,
        "status": "NEEDS_MANUAL_REVIEW" if review_required else "FIELDS_EXTRACTED",
    }


def route_after_classification(state: DocumentIntelligenceState):
    """Route unknown or low-confidence documents for manual review."""

    if (
        state.get("document_type") == "UNKNOWN"
        or state.get("classification_confidence", 0) < 0.34
    ):
        return "manual_review"

    return "extract_fields"


def manual_review_node(state: DocumentIntelligenceState):
    """Extract available fields and mark uncertain classifications for review."""

    extracted = extract_fields_node(state)
    reasons = list(extracted.get("review_reasons", []))
    actions = list(extracted.get("recommended_actions", []))

    if state.get("document_type") == "UNKNOWN":
        if not any("UNKNOWN" in r for r in reasons):
            reasons.append("Document classified as UNKNOWN category")
        if not any("category" in a for a in actions):
            actions.append("Manually assign document category")

    if state.get("classification_confidence", 0) < 0.34:
        low_conf_msg = (
            f"Classification confidence ({state.get('classification_confidence', 0):.2f}) "
            "is below manual review threshold (0.34)"
        )
        if not any("threshold" in r for r in reasons):
            reasons.append(low_conf_msg)
        if not any("verify document" in a for a in actions):
            actions.append("Manually verify document classification")

    if not reasons:
        reasons.append("Document classification requires human review.")

    return {
        **extracted,
        "review_required": True,
        "status": "NEEDS_MANUAL_REVIEW",
        "review_reasons": reasons,
        "recommended_actions": actions,
    }


def finalize_node(state: DocumentIntelligenceState):
    """Check extracted fields, validation results, and determine the final processing status."""

    fields = state.get("extracted_fields", {})
    reasons = list(state.get("review_reasons", []))
    actions = list(state.get("recommended_actions", []))
    validation_errors = state.get("validation_errors", [])
    conflicts = state.get("conflicts", [])
    field_review_required = state.get("field_extraction_review_required", False)

    if state.get("document_type") == "UNKNOWN" and not any(
        "UNKNOWN" in reason for reason in reasons
    ):
        reasons.append("Unknown document classification requires human review.")
        actions.append("Manually assign the document category.")
    if field_review_required and not reasons:
        reasons.append("Field extraction requires human review.")

    has_fields = any(
        value is not None and value != [] and value != () and value != ""
        for value in fields.values()
    )

    if not has_fields:
        if not any("No claim fields" in r for r in reasons):
            reasons.append("No claim fields extracted from document")
            actions.append("Ensure uploaded document contains legible healthcare claim data")
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    # If any validation errors or conflicts occurred, route to manual review
    if validation_errors or conflicts:
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    if reasons:
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    # If classification confidence is below acceptable threshold (< 0.50), review required
    if (
        state.get("classification_review_required", False)
        or state.get("classification_confidence", 0) < 0.50
        or field_review_required
        or state.get("document_type") == "UNKNOWN"
    ):
        if not any("Classification confidence" in r for r in reasons):
            reasons.append(
                f"Classification confidence ({state.get('classification_confidence', 0):.2f}) requires human review"
            )
            actions.append("Confirm document classification")
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    return {
        "review_required": False,
        "status": "FIELDS_EXTRACTED",
        "review_reasons": reasons,
        "recommended_actions": actions,
    }


def build_document_intelligence_graph():
    """Build and compile the document intelligence workflow."""

    builder = StateGraph(DocumentIntelligenceState)

    builder.add_node("extract_document", extract_document_node)
    builder.add_node("classify_document", classify_document_node)
    builder.add_node("extract_fields", extract_fields_node)
    builder.add_node("manual_review", manual_review_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "extract_document")
    builder.add_edge("extract_document", "classify_document")

    builder.add_conditional_edges(
        "classify_document",
        route_after_classification,
        {
            "extract_fields": "extract_fields",
            "manual_review": "manual_review",
        },
    )

    builder.add_edge("extract_fields", "finalize")
    builder.add_edge("manual_review", END)
    builder.add_edge("finalize", END)

    return builder.compile()


document_intelligence_graph = build_document_intelligence_graph()
