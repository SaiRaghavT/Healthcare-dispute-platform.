from app.modules.payer_preidr.document_ingestion import (
    DocumentReference,
    PageExtraction,
    QPAExtractionResult,
    TextLocation,
    identify_qpa_fields,
)


def page(text, page_number=1, document_id="doc-1", warnings=None):
    document = DocumentReference(document_id=document_id, filename="qpa.pdf", media_type="application/pdf")
    return PageExtraction(
        source_document=document,
        page_number=page_number,
        extraction_method="pdf_text",
        text=text,
        text_location=TextLocation(page_number=page_number, start_offset=0, end_offset=len(text)),
        warnings=warnings or [],
    )


def extraction(*pages, review_status="not_required", warnings=None, processing_status="completed"):
    documents = list({item.source_document.document_id: item.source_document for item in pages}.values())
    if not documents:
        documents = [DocumentReference(document_id="doc-empty")]
    return QPAExtractionResult(
        source_documents=documents,
        pages=list(pages),
        processing_status=processing_status,
        review_status=review_status,
        warnings=warnings or [],
    )


def field(result, name):
    return next(item for item in result.fields if item.field_name == name)


def test_identifies_explicit_fields_with_document_page_and_character_offsets():
    text = (
        "Qualifying Payment Amount: $1,234.50\n"
        "Currency: USD\n"
        "QPA Source: payer record\n"
        "Methodology: contract rates\n"
        "Methodology Version: 2026-A"
    )
    result = identify_qpa_fields(extraction(page(text, page_number=3, document_id="doc-a")))

    amount = field(result, "qpa_amount")
    assert amount.status == "identified"
    candidate = amount.candidates[0]
    assert candidate.source_document.document_id == "doc-a"
    assert candidate.page_number == 3
    assert text[candidate.text_location.start_offset:candidate.text_location.end_offset] == "$1,234.50"
    assert candidate.raw_value == "$1,234.50"
    assert candidate.confidence is None
    assert field(result, "currency").candidates[0].raw_value == "USD"
    assert field(result, "source").candidates[0].raw_value == "payer record"
    assert field(result, "methodology").candidates[0].raw_value == "contract rates"
    assert field(result, "methodology_version").candidates[0].raw_value == "2026-A"


def test_missing_qpa_is_not_found_and_requires_review_without_inventing_a_value():
    result = identify_qpa_fields(extraction(page("The payment document contains no labeled amount.")))

    qpa = field(result, "qpa_amount")
    assert qpa.status == "not_found"
    assert qpa.candidates == []
    assert qpa.review_required is True
    assert result.review_status == "required"


def test_repeated_identical_values_are_all_preserved_and_marked_ambiguous():
    result = identify_qpa_fields(
        extraction(page("QPA: $500\nQPA amount: $500", page_number=2))
    )

    qpa = field(result, "qpa_amount")
    assert qpa.status == "ambiguous"
    assert [item.raw_value for item in qpa.candidates] == ["$500", "$500"]
    assert [item.text_location.page_number for item in qpa.candidates] == [2, 2]
    assert all(item.confidence is None for item in qpa.candidates)
    assert qpa.review_required is True


def test_conflicting_values_across_pages_are_preserved_without_selection():
    result = identify_qpa_fields(
        extraction(
            page("QPA: $500", page_number=1, document_id="doc-a"),
            page("Qualifying Payment Amount: $600", page_number=4, document_id="doc-b"),
        )
    )

    qpa = field(result, "qpa_amount")
    assert qpa.status == "conflict"
    assert [item.raw_value for item in qpa.candidates] == ["$500", "$600"]
    assert [(item.source_document.document_id, item.page_number) for item in qpa.candidates] == [
        ("doc-a", 1), ("doc-b", 4)
    ]
    assert qpa.review_required is True
    assert result.review_status == "required"


def test_values_are_not_parsed_or_currency_symbols_inferred():
    result = identify_qpa_fields(extraction(page("QPA: USD 1,234.50")))

    qpa = field(result, "qpa_amount")
    assert qpa.candidates[0].raw_value == "USD 1,234.50"
    assert not qpa.candidates[0].model_dump().get("currency")
    assert qpa.candidates[0].confidence is None


def test_separator_whitespace_matches_and_captured_raw_text_stops_at_line_end():
    text = "QPA \t:  \t$1,234.50 \t\nThis following line is not part of the value."
    result = identify_qpa_fields(extraction(page(text)))
    candidate = field(result, "qpa_amount").candidates[0]
    start = candidate.text_location.start_offset
    end = candidate.text_location.end_offset

    assert candidate.raw_value == "$1,234.50 \t"
    assert text[start:end] == candidate.raw_value
    assert "following line" not in candidate.raw_value
    assert end - start == len(candidate.raw_value)


def test_separator_whitespace_does_not_allow_label_or_value_to_cross_lines():
    result = identify_qpa_fields(
        extraction(page("QPA\n: $500\nCurrency:\nUSD"))
    )

    assert field(result, "qpa_amount").status == "not_found"
    assert field(result, "currency").status == "not_found"


def test_methodology_version_is_not_misidentified_as_methodology():
    result = identify_qpa_fields(extraction(page("Methodology Version: v2")))

    assert field(result, "methodology_version").status == "identified"
    assert field(result, "methodology_version").candidates[0].raw_value == "v2"
    assert field(result, "methodology").status == "not_found"
    assert field(result, "methodology").review_required is False


def test_missing_optional_fields_do_not_require_review_when_qpa_is_identified():
    result = identify_qpa_fields(extraction(page("QPA: 1250")))

    assert field(result, "qpa_amount").status == "identified"
    assert field(result, "currency").status == "not_found"
    assert field(result, "source").status == "not_found"
    assert field(result, "methodology").status == "not_found"
    assert field(result, "methodology_version").status == "not_found"
    assert all(not item.review_required for item in result.fields)
    assert result.review_status == "not_required"


def test_unlabeled_amount_is_not_guessed_as_qpa():
    result = identify_qpa_fields(extraction(page("Amount: $500")))

    assert field(result, "qpa_amount").status == "not_found"
    assert field(result, "qpa_amount").candidates == []


def test_extraction_warnings_and_review_requirement_are_preserved():
    source_page = page("", page_number=5, warnings=["Page contains no extractable native text."])
    original = extraction(
        source_page,
        review_status="required",
        warnings=["Input extraction requires review."],
        processing_status="partial",
    )

    result = identify_qpa_fields(original)

    assert result.extraction is original
    assert result.extraction.warnings == ["Input extraction requires review."]
    assert result.extraction.pages[0].warnings == ["Page contains no extractable native text."]
    assert result.processing_status == "partial"
    assert result.review_status == "required"
    assert "Input extraction requires review." in result.warnings
    assert field(result, "qpa_amount").status == "not_found"
