from decimal import Decimal

import pytest

from app.modules.payer_preidr.document_ingestion import (
    DocumentReference,
    PageExtraction,
    QPAExtractionResult,
    TextLocation,
    assess_qpa_evidence,
    identify_qpa_fields,
    normalize_qpa_fields,
    validate_qpa_fields,
)


def normalized(*documents, processing_status="completed"):
    source_documents = [
        DocumentReference(
            document_id=document_id,
            filename=f"{document_id}.pdf",
            media_type="application/pdf",
        )
        for document_id, _ in documents
    ]
    pages = [
        PageExtraction(
            source_document=document,
            page_number=2,
            extraction_method="pdf_text",
            text=text,
        )
        for document, (_, text) in zip(source_documents, documents)
    ]
    extraction = QPAExtractionResult(
        source_documents=source_documents or [DocumentReference(document_id="doc-empty")],
        pages=pages,
        processing_status=processing_status,
        review_status="required" if processing_status != "completed" else "not_required",
        warnings=["Source extraction needs review."] if processing_status != "completed" else [],
    )
    return normalize_qpa_fields(identify_qpa_fields(extraction))


def field(result, field_name):
    return next(item for item in result.fields if item.field_name == field_name)


def validation_with_candidate_update(candidate_update):
    source = normalized(("doc-1", "QPA: 1250"))
    fields = list(source.fields)
    index = next(i for i, item in enumerate(fields) if item.field_name == "qpa_amount")
    candidate = fields[index].candidates[0].model_copy(update=candidate_update)
    fields[index] = fields[index].model_copy(update={"candidates": [candidate]})
    return validate_qpa_fields(source.model_copy(update={"fields": fields}))


def test_complete_evidence_is_supported_with_exact_source_traceability_preserved():
    validation = validate_qpa_fields(normalized(("doc-1", "QPA: 1250")))
    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")
    evidence = field(result.validation, "qpa_amount").candidates[0]

    assert amount.outcome == "supported"
    assert amount.review_required is False
    assert evidence.source_document.document_id == "doc-1"
    assert evidence.page_number == 2
    assert evidence.text_location == TextLocation(page_number=2, start_offset=5, end_offset=9)
    assert evidence.normalized_value == Decimal("1250")
    assert result.validation is validation
    assert result.assessment_scope == "evidence_quality_and_traceability_only"


def test_missing_evidence_reference_is_insufficient_and_requires_review():
    validation = validate_qpa_fields(normalized(("doc-1", "No QPA amount is labeled.")))

    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")

    assert amount.outcome == "insufficient_evidence"
    assert field(result.validation, "qpa_amount").candidates == []
    assert amount.review_required is True
    assert "evidence_reference_missing" in {item.code for item in amount.findings}
    assert result.review_required is True


@pytest.mark.parametrize(
    "candidate_update,expected_outcome,expected_finding",
    [
        ({"source_document": None}, "unable_to_assess", "evidence_reference_incomplete"),
        (
            {"text_location": TextLocation(page_number=2)},
            "unable_to_assess",
            "evidence_reference_incomplete",
        ),
        (
            {"text_location": TextLocation(page_number=2, start_offset=0, end_offset=4)},
            "unsupported",
            "evidence_source_mismatch",
        ),
    ],
)
def test_incomplete_or_mismatched_source_reference_requires_review(
    candidate_update, expected_outcome, expected_finding
):
    validation = validation_with_candidate_update(candidate_update)
    before = validation.model_dump(mode="python")

    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")

    assert amount.outcome == expected_outcome
    assert amount.review_required is True
    assert expected_finding in {item.code for item in amount.findings}
    assert result.validation.model_dump(mode="python") == before


def test_multiple_documents_with_the_same_value_support_the_field_without_collapsing_sources():
    validation = validate_qpa_fields(
        normalized(("doc-1", "QPA: 1250"), ("doc-2", "QPA: 1250"))
    )

    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")

    assert amount.outcome == "supported"
    candidates = field(result.validation, "qpa_amount").candidates
    assert [item.source_document.document_id for item in candidates] == ["doc-1", "doc-2"]
    assert [item.page_number for item in candidates] == [2, 2]
    assert all(item.text_location.start_offset == 5 for item in candidates)
    assert all(
        "candidate_in_ambiguous_field" in {finding.code for finding in item.findings}
        for item in candidates
    )
    assert amount.review_required is True


def test_one_traceable_and_one_incomplete_reference_is_partially_supported():
    source = normalized(("doc-1", "QPA: 1250"), ("doc-2", "QPA: 1250"))
    fields = list(source.fields)
    index = next(i for i, item in enumerate(fields) if item.field_name == "qpa_amount")
    candidates = list(fields[index].candidates)
    candidates[1] = candidates[1].model_copy(update={"source_document": None})
    fields[index] = fields[index].model_copy(update={"candidates": candidates})
    validation = validate_qpa_fields(source.model_copy(update={"fields": fields}))

    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")

    assert amount.outcome == "partially_supported"
    assert len(field(result.validation, "qpa_amount").candidates) == 2
    assert amount.review_required is True


def test_conflicting_values_are_retained_without_selecting_one():
    validation = validate_qpa_fields(
        normalized(("doc-1", "QPA: 1250"), ("doc-2", "QPA: 1300"))
    )
    before = validation.model_dump(mode="python")

    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")

    assert amount.outcome == "conflicting"
    candidates = field(result.validation, "qpa_amount").candidates
    assert [item.raw_value for item in candidates] == ["1250", "1300"]
    assert [item.normalized_value for item in candidates] == [
        Decimal("1250"),
        Decimal("1300"),
    ]
    assert "conflicting_evidence" in {item.code for item in amount.findings}
    assert amount.review_required is True
    assert result.validation.model_dump(mode="python") == before


@pytest.mark.parametrize("processing_status", ["partial", "failed"])
def test_incomplete_extraction_cannot_be_fully_assessed_and_requires_review(processing_status):
    validation = validate_qpa_fields(
        normalized(processing_status=processing_status)
    )

    result = assess_qpa_evidence(validation)
    amount = field(result, "qpa_amount")

    assert amount.outcome == "unable_to_assess"
    assert field(result.validation, "qpa_amount").candidates == []
    assert "evidence_assessment_unavailable" in {item.code for item in amount.findings}
    assert result.review_required is True


def test_empty_or_invalid_validation_input_is_explicit_and_requires_review():
    validation = validate_qpa_fields(normalized(("doc-1", "QPA: 1250")))
    empty_validation = validation.model_copy(update={"fields": []})

    result = assess_qpa_evidence(empty_validation)

    assert result.fields == []
    assert result.review_required is True
    assert result.warnings == ["No validated QPA fields were available for evidence assessment."]
    with pytest.raises(TypeError, match="QPAFieldValidationResult"):
        assess_qpa_evidence({})


def with_extraction_update(source, **updates):
    identification = source.identification.model_copy(update={
        "extraction": source.identification.extraction.model_copy(update=updates)
    })
    return source.model_copy(update={"identification": identification})


def test_page_document_absent_from_source_list_cannot_support_a_field():
    source = with_extraction_update(
        normalized(("doc-1", "QPA: 1250")),
        source_documents=[DocumentReference(document_id="unrelated")],
    )
    validation = validate_qpa_fields(source)
    result = assess_qpa_evidence(validation)

    amount = field(result, "qpa_amount")
    assert amount.outcome == "unable_to_assess"
    assert amount.review_required
    assert "source_document_unlisted" in amount.findings[0].message
    assert result.validation is validation


def test_conflicting_document_metadata_is_not_silently_resolved():
    source = with_extraction_update(
        normalized(("doc-1", "QPA: 1250")),
        source_documents=[DocumentReference(document_id="doc-1", filename="other.pdf")],
    )
    result = assess_qpa_evidence(validate_qpa_fields(source))
    amount = field(result, "qpa_amount")

    assert amount.outcome == "conflicting"
    assert amount.review_required
    assert "conflicting_evidence_reference" in {item.code for item in amount.findings}


def test_duplicate_page_references_with_different_text_are_conflicting_even_when_value_agrees():
    source = normalized(("doc-1", "QPA: 1250\nfirst context"))
    page = source.identification.extraction.pages[0]
    source = with_extraction_update(source, pages=[
        page, page.model_copy(update={"text": "QPA: 1250\nother context"})
    ])
    validation = validate_qpa_fields(source)
    result = assess_qpa_evidence(validation)

    assert field(result, "qpa_amount").outcome == "conflicting"
    assert result.review_required
    assert len(result.validation.normalization.identification.extraction.pages) == 2


@pytest.mark.parametrize("method", [None, "ocr", "unsupported"])
def test_candidate_extraction_method_must_match_its_source_page(method):
    validation = validation_with_candidate_update({"extraction_method": method})
    amount = field(assess_qpa_evidence(validation), "qpa_amount")

    assert amount.outcome == "unable_to_assess"
    assert amount.review_required


@pytest.mark.parametrize("status,expected", [
    ("partial", "partially_supported"),
    ("pending", "unable_to_assess"),
    ("failed", "unable_to_assess"),
])
def test_available_candidate_does_not_hide_incomplete_extraction(status, expected):
    validation = validate_qpa_fields(normalized(("doc-1", "QPA: 1250"), processing_status=status))
    amount = field(assess_qpa_evidence(validation), "qpa_amount")

    assert amount.outcome == expected
    assert amount.review_required
    assert "evidence_assessment_incomplete" in {item.code for item in amount.findings}


def test_conflicting_values_still_report_each_incomplete_reference():
    source = normalized(("doc-1", "QPA: 1250"), ("doc-2", "QPA: 1300"))
    fields = list(source.fields)
    index = next(i for i, item in enumerate(fields) if item.field_name == "qpa_amount")
    candidates = list(fields[index].candidates)
    candidates[1] = candidates[1].model_copy(update={"source_document": None})
    fields[index] = fields[index].model_copy(update={"candidates": candidates})
    validation = validate_qpa_fields(source.model_copy(update={"fields": fields}))
    before = validation.model_dump(mode="python")
    amount = field(assess_qpa_evidence(validation), "qpa_amount")

    assert amount.outcome == "conflicting"
    incomplete = next(item for item in amount.findings if item.code == "evidence_reference_incomplete")
    assert incomplete.candidate_index == 1
    assert incomplete.page_number == 2
    assert validation.model_dump(mode="python") == before


def test_assessment_json_round_trip_preserves_decimal_and_every_stage():
    from app.modules.payer_preidr.document_ingestion import QPAEvidenceAssessmentResult

    validation = validate_qpa_fields(normalized(("doc-1", "QPA: 1234567890123456789012345")))
    result = assess_qpa_evidence(validation)
    restored = QPAEvidenceAssessmentResult.model_validate_json(result.model_dump_json())

    assert restored == result
    assert field(restored.validation, "qpa_amount").candidates[0].normalized_value == Decimal(
        "1234567890123456789012345"
    )


def test_all_identified_metadata_fields_are_assessed_without_policy_decisions():
    text = "QPA: -5\nCurrency: USD\nSource: payer file\nMethodology: supplied method\nMethodology Version: v1"
    result = assess_qpa_evidence(validate_qpa_fields(normalized(("doc-1", text))))

    assert len(result.fields) == 5
    assert all(item.outcome == "supported" for item in result.fields)
    assert field(result.validation, "qpa_amount").candidates[0].normalized_value == Decimal("-5")


@pytest.mark.parametrize("update", [
    {"page_number": None},
    {"page_number": 0},
    {"page_number": 3},
    {"text_location": None},
    {"text_location": TextLocation(page_number=3, start_offset=5, end_offset=9)},
    {"raw_value": None},
    {"field_name": "currency"},
])
def test_unusable_candidate_provenance_cannot_be_supported(update):
    validation = validation_with_candidate_update(update)
    amount = field(assess_qpa_evidence(validation), "qpa_amount")

    assert amount.outcome == "unable_to_assess"
    assert amount.review_required
    assert "evidence_reference_incomplete" in {item.code for item in amount.findings}


def test_identical_duplicate_pages_do_not_invent_a_reference_conflict():
    source = normalized(("doc-1", "QPA: 1250"))
    page = source.identification.extraction.pages[0]
    source = with_extraction_update(source, pages=[page, page.model_copy(deep=True)])

    assert field(assess_qpa_evidence(validate_qpa_fields(source)), "qpa_amount").outcome == "supported"


def test_pdf_to_evidence_assessment_retains_every_pipeline_result():
    import fitz

    from app.modules.payer_preidr.document_ingestion import extract_pdf_text

    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), "QPA: 1250\nCurrency: USD")
        pdf_bytes = pdf.tobytes()
    document = DocumentReference(document_id="pdf-end-to-end", filename="qpa.pdf")
    extraction = extract_pdf_text(document, pdf_bytes)
    validation = validate_qpa_fields(normalize_qpa_fields(identify_qpa_fields(extraction)))
    before = validation.model_dump(mode="python")
    result = assess_qpa_evidence(validation)

    assert field(result, "qpa_amount").outcome == "supported"
    assert field(result, "currency").outcome == "supported"
    assert result.validation.normalization.identification.extraction is extraction
    assert result.validation.model_dump(mode="python") == before
    candidate = field(result.validation, "qpa_amount").candidates[0]
    assert candidate.source_document == document
    assert candidate.page_number == 1
