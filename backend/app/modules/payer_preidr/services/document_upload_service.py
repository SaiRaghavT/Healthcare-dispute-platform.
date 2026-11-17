from io import BytesIO
from pathlib import Path
import zipfile

from .document_extraction_service import (
    MAX_FILE_SIZE,
    SUPPORTED_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
)

MAX_WORKFLOW_DOCUMENTS = 10
MAX_TOTAL_UPLOAD_SIZE = MAX_FILE_SIZE


class DocumentUploadError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def validate_uploaded_document(filename: str, content: bytes) -> str:
    if not filename or not filename.strip():
        raise DocumentUploadError("Uploaded filename is required.")
    if len(content) > MAX_FILE_SIZE:
        raise DocumentUploadError("Document exceeds the 10 MB size limit.", 413)
    if not content:
        raise DocumentUploadError("Uploaded document content is empty.")

    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS | SUPPORTED_IMAGE_EXTENSIONS:
        raise DocumentUploadError("Unsupported file type.")
    if extension == ".pdf" and not content.lstrip().startswith(b"%PDF-"):
        raise DocumentUploadError("Uploaded document content is invalid.")
    if extension in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"):
        raise DocumentUploadError("Uploaded document content is invalid.")
    if extension == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise DocumentUploadError("Uploaded document content is invalid.")
    if extension == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                names = set(archive.namelist())
                expanded_size = sum(item.file_size for item in archive.infolist())
                if (
                    "[Content_Types].xml" not in names
                    or "word/document.xml" not in names
                    or expanded_size > 50 * 1024 * 1024
                    or len(names) > 10_000
                ):
                    raise DocumentUploadError("Uploaded document content is invalid.")
        except (OSError, zipfile.BadZipFile):
            raise DocumentUploadError("Uploaded document content is invalid.") from None
    if extension == ".txt":
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DocumentUploadError("TXT documents must use UTF-8 encoding.") from None
    return extension
