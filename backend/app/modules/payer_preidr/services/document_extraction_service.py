from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from docx import Document
from pypdf import PdfReader


SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt"}

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB


@dataclass(frozen=True)
class ExtractionResult:
    filename: str
    file_type: str
    extracted_text: str
    page_count: int | None
    character_count: int
    status: str
    page_texts: tuple[str, ...] | None = None


class DocumentExtractionError(Exception):
    failure_category = "INVALID_INPUT"


def extract_document_text(
    filename: str,
    content: bytes,
) -> ExtractionResult:

    if not filename or not filename.strip():
        raise DocumentExtractionError("Filename is required.")

    if not content:
        raise DocumentExtractionError("Uploaded document is empty.")

    if len(content) > MAX_FILE_SIZE:
        raise DocumentExtractionError(
            "Document exceeds the 10 MB size limit."
        )

    extension = Path(filename).suffix.lower()
    page_texts = None

    if extension not in SUPPORTED_EXTENSIONS:
        raise DocumentExtractionError(
            f"Unsupported file type: {extension}"
        )

    try:
        if extension == ".pdf":
            reader = PdfReader(BytesIO(content))

            if reader.is_encrypted:
                raise DocumentExtractionError(
                    "Password-protected PDFs are not supported."
                )

            pages = [
                page.extract_text() or ""
                for page in reader.pages
            ]

            page_texts = tuple(pages)
            text = "\n".join(pages)
            page_count = len(reader.pages)

        elif extension == ".docx":
            document = Document(BytesIO(content))

            text = "\n".join(
                paragraph.text
                for paragraph in document.paragraphs
            )

            page_count = None

        else:
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise DocumentExtractionError(
                    "TXT file must use UTF-8 encoding."
                ) from exc

            page_count = None

    except DocumentExtractionError:
        raise

    except Exception as exc:
        raise DocumentExtractionError(
            f"Unable to extract document: {exc}"
        ) from exc

    text = text.strip()

    if not text:
        raise DocumentExtractionError(
            "No readable text found. The document may be scanned."
        )

    return ExtractionResult(
        filename=filename,
        file_type=extension.lstrip("."),
        extracted_text=text,
        page_count=page_count,
        character_count=len(text),
        status="EXTRACTED",
        page_texts=page_texts,
    )