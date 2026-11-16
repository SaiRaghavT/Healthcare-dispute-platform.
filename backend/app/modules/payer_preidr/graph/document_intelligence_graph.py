from typing import TypedDict, Optional, Any

from langgraph.graph import StateGraph, START, END

from backend.app.modules.payer_preidr.services.document_extraction_service import (
    extract_document_text,
)
from backend.app.modules.payer_preidr.services.document_classification_service import (
    classify_document,
)
from backend.app.modules.payer_preidr.services.document_field_extraction_service import (
    extract_document_fields,
)


class DocumentIntelligenceState(TypedDict, total=False):
    filename: str
    content: bytes

    extracted_text: str
    file_type: str
    page_count: Optional[int]
    page_texts: list[str] | None
    character_count: int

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


def extract_document_node(state: DocumentIntelligenceState):
    """Extract readable text and metadata from the uploaded document."""

    result = extract_document_text(
        filename=state["filename"],
        content=state["content"],
    )

    return {
        "filename": result.filename,
        "extracted_text": result.extracted_text,
        "file_type": result.file_type,
        "page_count": result.page_count,
        "page_texts": list(result.page_texts) if result.page_texts is not None else None,
        "character_count": result.character_count,
        "status": "TEXT_EXTRACTED",
    }


def classify_document_node(state: DocumentIntelligenceState):
    """Identify the document category using ML model with keyword fallback."""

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
        "status": result.status,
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
