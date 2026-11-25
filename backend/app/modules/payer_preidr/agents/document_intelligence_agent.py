from typing import Any

from backend.app.modules.payer_preidr.graph.document_intelligence_graph import (
    document_intelligence_graph,
)


class DocumentIntelligenceAgent:
    """
    PY-02: Document Intelligence Agent.

    Responsibilities:
    1. Accept an uploaded document.
    2. Execute the document intelligence LangGraph workflow.
    3. Extract and classify document information using ML/NLP.
    4. Provide classification scores and field validation.
    5. Return structured fields and processing status.
    6. Flag documents and fields that require manual review.
    """

    def __init__(self):
        self.graph = document_intelligence_graph

    def process_document(
        self,
        filename: str,
        content: bytes,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Process a single uploaded document.

        Args:
            filename: Original uploaded filename.
            content: Raw document bytes.

        Returns:
            Structured document intelligence result.

        Raises:
            ValueError: If required input is missing.
            DocumentExtractionError: If document extraction fails.
        """

        if not isinstance(filename, str) or not filename.strip():
            raise ValueError("A valid filename is required.")

        if not isinstance(content, bytes) or not content:
            raise ValueError("Valid document content is required.")

        initial_state = {
            "filename": filename.strip(),
            "content": content,
            "document_id": document_id or filename.strip(),
        }

        result = self.graph.invoke(initial_state)

        return {
            "filename": result.get("filename"),
            "document_id": result.get("document_id", document_id or filename.strip()),
            "file_type": result.get("file_type"),
            "page_count": result.get("page_count"),
            "character_count": result.get("character_count"),
            "document_type": result.get("document_type"),
            "classification_confidence": result.get(
                "classification_confidence"
            ),
            "matched_keywords": result.get("matched_keywords", []),
            "extracted_fields": result.get("extracted_fields", {}),
            "status": result.get("status"),
            "review_required": result.get("review_required", True),
            # ML/NLP enhancements
            "classification_method": result.get("classification_method", "ML"),
            "class_probabilities": result.get("class_probabilities", {}),
            "field_confidences": result.get("field_confidences", {}),
            "overall_quality": result.get("overall_quality", 0.0),
            "field_evidence": result.get("field_evidence", {}),
            "field_candidates": result.get("field_candidates", {}),
            "field_conflicts": result.get("field_conflicts", []),
            "normalized_values": result.get("normalized_values", {}),
            "validation_errors": result.get("validation_errors", []),
            "review_reasons": result.get("review_reasons", []),
            "recommended_actions": result.get("recommended_actions", []),
            "conflicts": result.get("conflicts", []),
            "extraction_method": result.get("extraction_method", "NLP_HYBRID"),
            "extraction_provider": result.get("extraction_provider", "PY02_NATIVE"),
            "extraction_mode": result.get("extraction_mode", "DIGITAL_TEXT"),
            "extraction_status": result.get("extraction_status", "EXTRACTED"),
            "source_references": result.get("source_references", []),
            "ocr_result": result.get("ocr_result"),
            "ai_classification": result.get("ai_classification"),
            "ai_extraction": result.get("ai_extraction"),
            "ai_execution": result.get("ai_execution"),
            "ai_enrichment": result.get("ai_enrichment"),
        }


# Reusable agent instance for application integration.
document_intelligence_agent = DocumentIntelligenceAgent()
