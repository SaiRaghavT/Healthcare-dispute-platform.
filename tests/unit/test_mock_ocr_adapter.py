import base64
import struct
import unittest
import zlib
from io import BytesIO

from pypdf import PdfWriter

from backend.app.modules.payer_preidr.schemas.document_ocr import OCRResult
from backend.app.modules.payer_preidr.services.document_upload_service import (
    validate_uploaded_document,
)
from backend.app.modules.payer_preidr.services.mock_ocr_adapter import (
    FIXTURES_BY_ID,
    MockOCRAdapter,
    MockOCRFixtureNotFound,
    fixture_marker,
)


_ONE_PIXEL_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////"
    "2wBDAf//////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQ"
    "AAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAH/"
    "xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAE/AKf/xAAUEQEAAAAAAAAAAAAAAAAAAAAA"
    "/9oACAEDAQE/AKf/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/AKf/2Q=="
)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    payload = chunk_type + data
    return (
        struct.pack(">I", len(data))
        + payload
        + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)
    )


def _fixture_content(fixture_id: str) -> bytes:
    fixture = FIXTURES_BY_ID[fixture_id]
    marker = fixture_marker(fixture_id)
    if fixture.extension == ".pdf":
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        buffer = BytesIO()
        writer.write(buffer)
        return buffer.getvalue() + b"\n" + marker
    if fixture.extension == ".png":
        image = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + _png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + _png_chunk(b"IEND", b"")
        )
        return image + marker
    return _ONE_PIXEL_JPEG + marker


class MockOCRAdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = MockOCRAdapter()

    def test_scanned_pdf_eob_preserves_decimal_values_and_pages(self):
        result = self.adapter.extract(
            "mock-ocr-eob.pdf",
            _fixture_content("scanned-eob"),
            document_id="doc-eob-1",
        )

        self.assertIsInstance(result, OCRResult)
        self.assertEqual(result.extraction_provider, "MOCK_OCR")
        self.assertEqual(result.extraction_mode, "MOCK_OCR")
        self.assertEqual(result.document_type, "EOB")
        self.assertEqual(result.document_id, "doc-eob-1")
        self.assertEqual(str(result.billed_amount), "1500.00")
        self.assertEqual(result.page_count, 2)
        self.assertEqual(result.page_texts[1].startswith("Paid Amount"), True)

    def test_png_era_extracts_carc_rarc_with_simulated_descriptions(self):
        result = self.adapter.extract(
            "mock-ocr-era.png",
            _fixture_content("era-remittance"),
            document_id="doc-era-1",
        )

        self.assertEqual(result.document_type, "ERA")
        self.assertEqual(result.carc_codes, ["1"])
        self.assertEqual(result.rarc_codes, ["N2"])
        self.assertTrue(all(item.simulated for item in result.code_descriptions))
        self.assertTrue(
            all(item.reference_source == "MOCK_FIXTURE" for item in result.code_descriptions)
        )
        self.assertIn("not an official", result.code_descriptions[0].description)

    def test_jpg_denial_letter_has_its_own_document_type_and_fields(self):
        result = self.adapter.extract(
            "mock-ocr-denial-letter.jpg",
            _fixture_content("denial-letter"),
            document_id="doc-denial-1",
        )

        self.assertEqual(result.document_type, "DENIAL_LETTER")
        self.assertEqual(result.claim_id, "MOCK-CLM-DENIAL-3001")
        self.assertIsNone(result.billed_amount)

    def test_missing_fields_are_reported(self):
        result = self.adapter.extract(
            "mock-ocr-missing-fields.pdf",
            _fixture_content("missing-fields"),
            document_id="doc-missing-1",
        )

        self.assertEqual(result.extraction_status, "PARTIAL")
        self.assertIn("service_date", result.missing_fields)
        self.assertIn("paid_amount", result.missing_fields)

    def test_conflicting_values_are_not_returned_as_verified(self):
        result = self.adapter.extract(
            "mock-ocr-conflicting-values.png",
            _fixture_content("conflicting-values"),
            document_id="doc-conflict-1",
        )

        self.assertIsNone(result.billed_amount)
        self.assertEqual(len(result.conflicting_fields), 1)
        conflict = result.conflicting_fields[0]
        self.assertEqual(conflict.field_name, "billed_amount")
        self.assertEqual(
            [candidate.page_number for candidate in conflict.candidates],
            [1, 2],
        )

    def test_low_confidence_fixture_is_explicit(self):
        result = self.adapter.extract(
            "mock-ocr-low-confidence.jpg",
            _fixture_content("low-confidence"),
            document_id="doc-low-confidence-1",
        )

        self.assertEqual(result.extraction_status, "PARTIAL")
        self.assertEqual(result.field_confidence["claim_id"], 0.38)

    def test_unreadable_fixture_returns_no_extracted_values(self):
        result = self.adapter.extract(
            "mock-ocr-unreadable.pdf",
            _fixture_content("unreadable"),
            document_id="doc-unreadable-1",
        )

        self.assertEqual(result.extraction_status, "UNREADABLE")
        self.assertEqual(result.extracted_text, "")
        self.assertIsNone(result.claim_id)
        self.assertTrue(result.missing_fields)

    def test_source_references_retain_field_and_page(self):
        result = self.adapter.extract(
            "mock-ocr-eob.pdf",
            _fixture_content("scanned-eob"),
            document_id="doc-source-1",
        )
        reference = next(
            item for item in result.source_references
            if item.field_name == "paid_amount"
        )

        self.assertEqual(reference.page_number, 2)
        self.assertEqual(reference.value, "900.00")
        self.assertEqual(reference.source_type, "MOCK_FIXTURE")

    def test_fixture_selection_requires_allowlisted_name_and_marker(self):
        with self.assertRaises(MockOCRFixtureNotFound):
            self.adapter.extract(
                "ordinary-scan.pdf",
                _fixture_content("scanned-eob"),
                document_id="doc-ordinary",
            )
        with self.assertRaises(MockOCRFixtureNotFound):
            self.adapter.extract(
                "mock-ocr-eob.pdf",
                _fixture_content("era-remittance"),
                document_id="doc-wrong-marker",
            )

    def test_image_upload_validation_checks_signatures(self):
        png = _fixture_content("era-remittance")
        jpg = _fixture_content("denial-letter")
        self.assertEqual(
            validate_uploaded_document("mock-ocr-era.png", png),
            ".png",
        )
        self.assertEqual(
            validate_uploaded_document("mock-ocr-denial-letter.jpg", jpg),
            ".jpg",
        )
        with self.assertRaises(ValueError):
            validate_uploaded_document("mock-ocr-era.png", b"not a PNG")


if __name__ == "__main__":
    unittest.main()
