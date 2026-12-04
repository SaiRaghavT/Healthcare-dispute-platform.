from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from docx import Document
from pypdf import PdfReader


SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt"}
SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}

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

    def __init__(self, message: str, *, scanned_document: bool = False):
        super().__init__(message)
        self.scanned_document = scanned_document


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

            parts = [
                paragraph.text
                for paragraph in document.paragraphs
            ]
            for table in document.tables:
                for row in table.rows:
                    row_cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    filtered_cells: list[str] = []
                    for c in row_cells:
                        if not filtered_cells or filtered_cells[-1] != c:
                            filtered_cells.append(c)
                    if filtered_cells:
                        parts.append("\t".join(filtered_cells))

            text = "\n".join(parts)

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
            "No readable text found. The document may be scanned.",
            scanned_document=extension == ".pdf",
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