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

    def test_extracts_docx_with_tables_and_paragraphs(self):
        document = Document()
        document.add_paragraph("Header: Explanation of Benefits")
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Claim ID"
        table.cell(0, 1).text = "CLM-TABLE-99"
        table.cell(1, 0).text = "Diagnosis Code"
        table.cell(1, 1).text = "U07.1"

        buffer = BytesIO()
        document.save(buffer)

        result = extract_document_text(
            "claim_with_table.docx",
            buffer.getvalue(),
        )

        self.assertEqual(result.file_type, "docx")
        self.assertIn("Header: Explanation of Benefits", result.extracted_text)
        self.assertIn("CLM-TABLE-99", result.extracted_text)
        self.assertIn("U07.1", result.extracted_text)

    def test_rejects_corrupt_docx(self):
        corrupt_bytes = b"PK\x03\x04corrupt_zip_payload_not_a_valid_docx"
        with self.assertRaises(DocumentExtractionError):
            extract_document_text("broken.docx", corrupt_bytes)

    def test_rejects_corrupt_pdf(self):
        corrupt_bytes = b"%PDF-1.4 corrupt content that cannot be parsed by pdf reader"
        with self.assertRaises(DocumentExtractionError):
            extract_document_text("broken.pdf", corrupt_bytes)

    def test_rejects_non_utf8_txt(self):
        # Invalid UTF-8 sequence
        corrupt_bytes = b"\xff\xfe\x00\x00\xaa\xbb"
        with self.assertRaises(DocumentExtractionError):
            extract_document_text("invalid.txt", corrupt_bytes)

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