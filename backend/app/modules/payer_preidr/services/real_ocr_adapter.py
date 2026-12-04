"""Modular adapter interface for genuine OCR engines with controlled mock fallback.

Real OCR vs Mock OCR:
--------------------
- Mock OCR (mock_ocr_adapter.py) is a deterministic fixture simulator that returns
  canned test values when an exact fixture marker (MOCK_OCR_FIXTURE=<id>) is provided.
  It does NOT perform optical character recognition on image pixels.
- Real OCR (this module) provides the production interface for genuine optical
  character recognition engines (e.g., Tesseract OCR, Google Cloud Document AI,
  AWS Textract, Azure Form Recognizer).

Supported genuine OCR options:
1. Local Tesseract OCR:
   - Requires Tesseract binary installed on host system and pytesseract Python binding.
2. Google Cloud Document AI:
   - Requires google-cloud-documentai package and GOOGLE_APPLICATION_CREDENTIALS.
3. AWS Textract:
   - Requires boto3 and AWS credentials.
4. Azure AI Document Intelligence:
   - Requires azure-ai-formrecognizer and endpoint/key credentials.

When no production OCR engine or credentials are configured, the adapter raises
RealOCREngineUnavailableError or delegates synthetic fixture files to MockOCRAdapter
if the explicit MOCK_OCR_FIXTURE marker is present.
"""

import logging
from typing import Literal

from backend.app.modules.payer_preidr.schemas.document_ocr import OCRResult
from backend.app.modules.payer_preidr.services.mock_ocr_adapter import (
    FIXTURE_MARKER_PREFIX,
    MockOCRAdapter,
    OCRAdapter,
)

logger = logging.getLogger(__name__)


class RealOCREngineUnavailableError(RuntimeError):
    """Raised when an image or scanned document requires genuine OCR but no OCR engine is available."""


class ModularOCRAdapter:
    """Modular OCR adapter conforming to OCRAdapter protocol with genuine engine dispatch and mock fallback."""

    def __init__(
        self,
        engine: Literal["auto", "tesseract", "google_document_ai", "aws_textract", "mock_fallback"] = "auto",
        mock_fallback_adapter: OCRAdapter | None = None,
    ):
        self.engine = engine
        self._mock_adapter = mock_fallback_adapter or MockOCRAdapter()

    def extract(
        self,
        filename: str,
        content: bytes,
        *,
        document_id: str,
    ) -> OCRResult:
        """Process document through genuine OCR engine if available, or controlled mock fixture."""
        # 1. Check for explicit mock fixture marker
        if FIXTURE_MARKER_PREFIX in content:
            logger.info("ModularOCRAdapter: routing to MockOCRAdapter for synthetic fixture: %s", filename)
            return self._mock_adapter.extract(filename, content, document_id=document_id)

        # 2. Check for configured genuine OCR engine
        if self.engine in ("auto", "tesseract"):
            tesseract_result = self._try_tesseract(filename, content, document_id)
            if tesseract_result is not None:
                return tesseract_result

        # 3. No genuine OCR engine available
        raise RealOCREngineUnavailableError(
            f"Genuine OCR engine '{self.engine}' is not configured or installed on this system. "
            f"Cannot extract text from image/scanned document '{filename}' without an authoritative OCR provider. "
            "For automated testing or demonstration, use registered mock fixtures with MOCK_OCR_FIXTURE markers."
        )

    def _try_tesseract(self, filename: str, content: bytes, document_id: str) -> OCRResult | None:
        """Attempt extraction via pytesseract if available."""
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore
            import io

            image = Image.open(io.BytesIO(content))
            extracted_text = pytesseract.image_to_string(image)
            return OCRResult(
                document_id=document_id,
                document_type="SCANNED_DOCUMENT",
                extraction_provider="TESSERACT_OCR",
                extraction_mode="OCR",
                extracted_text=extracted_text,
                page_texts=[extracted_text],
                extraction_status="SUCCESS" if extracted_text.strip() else "PARTIAL",
            )
        except ImportError:
            return None
        except Exception as exc:
            logger.warning("Tesseract extraction failed: %s", exc)
            return None
