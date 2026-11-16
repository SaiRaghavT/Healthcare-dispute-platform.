import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.document_ingestion.qpa_extraction_schemas import (
    DocumentReference,
    PageExtraction,
    QPAExtractionResult,
    QPAFieldCandidate,
    QPAIngestionResult,
    TextLocation,
)


def document_reference(**overrides):
    values = {"document_id": "doc-1", "filename": "qpa.pdf", "media_type": "application/pdf"}
    values.update(overrides)
    return DocumentReference(**values)


def candidate(**overrides):
    values = {
        "source_document": document_reference(),
        "page_number": 2,
        "text_location": TextLocation(page_number=2, start_offset=10, end_offset=18),
        "raw_value": "$1,250.00",
        "currency": "USD",
        "extraction_method": "pdf_text",
        "confidence": 0.8,
    }
    values.update(overrides)
    return QPAFieldCandidate(**values)


def test_document_and_candidate_schema_preserve_provenance_and_accept_boundary_confidence():
    extracted = candidate(confidence=1.0)

    assert extracted.source_document.document_id == "doc-1"
    assert extracted.page_number == 2
    assert extracted.text_location.start_offset == 10
    assert extracted.extraction_method == "pdf_text"
    assert extracted.confidence == 1.0


@pytest.mark.parametrize("confidence", [-0.01, 1.01, float("nan"), float("inf")])
def test_candidate_rejects_confidence_outside_unit_interval(confidence):
    with pytest.raises(ValidationError):
        candidate(confidence=confidence)


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_page_extraction_rejects_confidence_outside_unit_interval(confidence):
    with pytest.raises(ValidationError):
        PageExtraction(
            source_document=document_reference(),
            page_number=1,
            extraction_method="ocr",
            text="QPA $1,250.00",
            confidence=confidence,
        )


@pytest.mark.parametrize("page_number", [0, -1])
def test_page_extraction_and_candidate_reject_invalid_page_numbers(page_number):
    with pytest.raises(ValidationError):
        PageExtraction(
            source_document=document_reference(),
            page_number=page_number,
            extraction_method="pdf_text",
            text="QPA $1,250.00",
        )

    with pytest.raises(ValidationError):
        candidate(page_number=page_number)


def test_candidate_requires_source_document_and_matching_text_location():
    data = candidate().model_dump()
    del data["source_document"]
    with pytest.raises(ValidationError):
        QPAFieldCandidate.model_validate(data)

    with pytest.raises(ValidationError):
        candidate(text_location=TextLocation(page_number=3))


def test_extraction_can_report_review_required_and_failed_without_py05_status():
    result = QPAExtractionResult(
        source_documents=[document_reference()],
        processing_status="failed",
        review_status="required",
        warnings=[" OCR engine unavailable ", ""],
    )
    ingestion = QPAIngestionResult(
        extraction=result,
        processing_status="failed",
        review_status="required",
    )

    assert ingestion.processing_status == "failed"
    assert ingestion.review_status == "required"
    assert ingestion.extraction.warnings == ["OCR engine unavailable"]
    assert "status" not in ingestion.model_dump()


def test_extraction_result_requires_document_provenance():
    with pytest.raises(ValidationError):
        QPAExtractionResult(processing_status="completed", review_status="not_required")


def test_document_reference_rejects_blank_document_id():
    with pytest.raises(ValidationError):
        document_reference(document_id="   ")
