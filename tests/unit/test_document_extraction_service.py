import unittest
from io import BytesIO

from docx import Document
from pypdf import PdfWriter

from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
    extract_document_text,
)


class DocumentExtractionTests(unittest.TestCase):

    def test_extracts_txt_file(self):
        content = b"Claim ID: CLM-1001\nBilled Amount: 500"

        result = extract_document_text("claim.txt", content)

        self.assertEqual(result.file_type, "txt")
        self.assertIn("CLM-1001", result.extracted_text)
        self.assertEqual(result.status, "EXTRACTED")

    def test_extracts_docx_file(self):
        document = Document()
        document.add_paragraph("Claim ID: CLM-1002")

        buffer = BytesIO()
        document.save(buffer)

        result = extract_document_text(
            "claim.docx",
            buffer.getvalue()
        )

        self.assertIn("CLM-1002", result.extracted_text)

    def test_extracts_pdf_file(self):
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)

        buffer = BytesIO()
        writer.write(buffer)

        with self.assertRaises(DocumentExtractionError):
            extract_document_text("claim.pdf", buffer.getvalue())

    def test_rejects_unsupported_file(self):
        with self.assertRaises(DocumentExtractionError):
            extract_document_text("claim.xlsx", b"sample")

    def test_rejects_empty_file(self):
        with self.assertRaises(DocumentExtractionError):
            extract_document_text("claim.txt", b"")

    def test_rejects_missing_filename(self):
        with self.assertRaises(DocumentExtractionError):
            extract_document_text("", b"sample")

    def test_rejects_large_file(self):
        content = b"A" * (11 * 1024 * 1024)

        with self.assertRaises(DocumentExtractionError):
            extract_document_text("claim.txt", content)


if __name__ == "__main__":
    unittest.main()