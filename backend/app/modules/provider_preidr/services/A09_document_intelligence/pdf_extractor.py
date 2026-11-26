"""PDF text extraction supporting pypdf and pymupdf."""

from __future__ import annotations

import io
from typing import Any

from langchain_core.documents import Document

try:
    import pymupdf
    _HAVE_PYMUPDF = True
except ImportError:
    _HAVE_PYMUPDF = False

try:
    import pypdf
    _HAVE_PYPDF = True
except ImportError:
    _HAVE_PYPDF = False


class PDFExtractor:

    def extract(
        self,
        file_bytes: bytes,
        document_id: str,
        source: str,
    ) -> list[Document]:
        documents: list[Document] = []

        if _HAVE_PYPDF:
            reader = pypdf.PdfReader(io.BytesIO(file_bytes))
            for page_number, page in enumerate(reader.pages, start=1):
                page_text = (page.extract_text() or "").strip()
                documents.append(
                    Document(
                        page_content=page_text,
                        metadata={
                            "document_id": document_id,
                            "source": source,
                            "page_number": page_number,
                            "format": "pdf",
                        },
                    )
                )
            return documents

        if _HAVE_PYMUPDF:
            pdf = pymupdf.open(stream=file_bytes, filetype="pdf")
            try:
                for page_number, page in enumerate(pdf, start=1):
                    page_text = page.get_text("text").strip()
                    documents.append(
                        Document(
                            page_content=page_text,
                            metadata={
                                "document_id": document_id,
                                "source": source,
                                "page_number": page_number,
                                "format": "pdf",
                            },
                        )
                    )
            finally:
                pdf.close()
            return documents

        # Fallback if no PDF parser is installed: decode as text
        text = file_bytes.decode("utf-8", errors="ignore")
        return [
            Document(
                page_content=text,
                metadata={
                    "document_id": document_id,
                    "source": source,
                    "page_number": 1,
                    "format": "raw_text",
                },
            )
        ]
