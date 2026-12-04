"""Native, page-by-page PDF text extraction for QPA document ingestion."""

from __future__ import annotations

try:
    import fitz
except ModuleNotFoundError:
    fitz = None

from .qpa_extraction_schemas import (
    DocumentReference,
    PageExtraction,
    QPAExtractionResult,
    TextLocation,
)


def _failed_result(document: DocumentReference, warning: str) -> QPAExtractionResult:
    return QPAExtractionResult(
        source_documents=[document],
        processing_status="failed",
        review_status="required",
        warnings=[warning],
    )


def extract_pdf_text(
    document: DocumentReference,
    pdf_bytes: bytes,
    password: str | None = None,
) -> QPAExtractionResult:
    """Extract native text from each PDF page without OCR or value interpretation.

    Confidence remains unset because this stage extracts text only and does not
    assess whether that text is accurate evidence for a QPA value.
    """
    if not pdf_bytes:
        return _failed_result(document, "PDF input is empty.")
    if fitz is None:
        return _failed_result(document, "PyMuPDF (fitz) is not installed.")

    try:
        pdf = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return _failed_result(document, "PDF could not be opened or is corrupted.")

    try:
        if pdf.needs_pass:
            if not password:
                return _failed_result(document, "PDF is password-protected; a password is required.")
            try:
                authenticated = pdf.authenticate(password)
            except Exception:
                authenticated = 0
            if not authenticated:
                return _failed_result(document, "PDF password authentication failed.")

        if pdf.page_count == 0:
            return _failed_result(document, "PDF contains no pages.")

        pages: list[PageExtraction] = []
        warnings: list[str] = []
        page_failures = False
        review_required = False

        for page_index in range(pdf.page_count):
            page_number = page_index + 1
            page_warnings: list[str] = []
            try:
                # ExtractionSchema strips surrounding whitespace during model
                # validation, so normalize first to keep offsets consistent.
                text = pdf.load_page(page_index).get_text("text").strip()
            except Exception:
                text = ""
                page_failures = True
                review_required = True
                page_warnings.append("Native text extraction failed for this page.")

            if not text.strip() and not page_warnings:
                review_required = True
                page_warnings.append(
                    "Page contains no extractable native text; OCR was not performed."
                )

            location = (
                TextLocation(page_number=page_number, start_offset=0, end_offset=len(text))
                if text
                else None
            )
            pages.append(
                PageExtraction(
                    source_document=document,
                    page_number=page_number,
                    extraction_method="pdf_text",
                    text=text,
                    confidence=None,
                    text_location=location,
                    warnings=page_warnings,
                )
            )
            warnings.extend(f"Page {page_number}: {warning}" for warning in page_warnings)

        return QPAExtractionResult(
            source_documents=[document],
            pages=pages,
            processing_status="partial" if page_failures else "completed",
            review_status="required" if review_required else "not_required",
            warnings=warnings,
        )
    except Exception:
        return _failed_result(document, "PDF text extraction could not be completed.")
    finally:
        pdf.close()
