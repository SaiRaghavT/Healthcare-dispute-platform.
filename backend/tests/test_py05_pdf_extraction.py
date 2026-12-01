import fitz
import pytest

from app.modules.payer_preidr.document_ingestion import DocumentReference, extract_pdf_text


def document_reference(**overrides):
    values = {
        "document_id": "doc-qpa-1",
        "filename": "qpa.pdf",
        "media_type": "application/pdf",
    }
    values.update(overrides)
    return DocumentReference(**values)


def make_pdf(*page_texts, encryption=None):
    pdf = fitz.open()
    for text in page_texts:
        page = pdf.new_page()
        if text is not None:
            page.insert_text((72, 72), text)
    options = {}
    if encryption:
        options.update(
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw="owner-secret",
            user_pw=encryption,
        )
    return pdf.tobytes(**options)


def test_extracts_native_text_and_preserves_document_provenance():
    source = document_reference(filename="payment-qpa.pdf", media_type="application/pdf")

    result = extract_pdf_text(source, make_pdf("QPA amount: 1250.00"))

    assert result.processing_status == "completed"
    assert result.review_status == "not_required"
    assert result.source_documents == [source]
    assert len(result.pages) == 1
    page = result.pages[0]
    assert page.source_document == source
    assert page.page_number == 1
    assert page.extraction_method == "pdf_text"
    assert "QPA amount: 1250.00" in page.text
    assert page.confidence is None
    assert page.text_location.start_offset == 0
    assert page.text_location.end_offset == len(page.text)


def test_extracts_each_page_with_one_based_page_numbers():
    result = extract_pdf_text(
        document_reference(),
        make_pdf("first page", "second page", "third page"),
    )

    assert [page.page_number for page in result.pages] == [1, 2, 3]
    assert [page.text.strip() for page in result.pages] == [
        "first page", "second page", "third page"
    ]
    assert result.processing_status == "completed"


def test_empty_page_is_returned_with_warning_and_review_required():
    result = extract_pdf_text(document_reference(), make_pdf("has text", None))

    assert len(result.pages) == 2
    assert result.pages[1].text == ""
    assert result.pages[1].warnings
    assert "OCR was not performed" in result.pages[1].warnings[0]
    assert result.processing_status == "completed"
    assert result.review_status == "required"
    assert result.warnings


@pytest.mark.parametrize("pdf_bytes", [b"", b"not a PDF document", b"%PDF-corrupted"])
def test_empty_or_invalid_pdf_fails_safely(pdf_bytes):
    result = extract_pdf_text(document_reference(), pdf_bytes)

    assert result.processing_status == "failed"
    assert result.review_status == "required"
    assert result.pages == []
    assert len(result.warnings) == 1
    assert "Traceback" not in result.warnings[0]


def test_password_protected_pdf_requires_password_and_rejects_wrong_password():
    encrypted = make_pdf("protected text", encryption="user-secret")

    missing = extract_pdf_text(document_reference(), encrypted)
    wrong = extract_pdf_text(document_reference(), encrypted, password="wrong")

    assert missing.processing_status == "failed"
    assert "password is required" in missing.warnings[0]
    assert wrong.processing_status == "failed"
    assert "authentication failed" in wrong.warnings[0]


def test_password_protected_pdf_can_be_extracted_with_valid_password():
    encrypted = make_pdf("protected text", encryption="user-secret")

    result = extract_pdf_text(document_reference(), encrypted, password="user-secret")

    assert result.processing_status == "completed"
    assert result.pages[0].text.strip() == "protected text"
