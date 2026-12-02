
import io
from pathlib import Path
import re
import zipfile


class DocumentValidator:
    """Validates uploaded documents before they enter the system."""

    MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB

    ALLOWED_TYPES = {
        ".pdf": "application/pdf",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }

    def validate_filename(self, filename: str) -> str:
        """Enforce filename safety and prevent path traversal."""
        if not filename or not isinstance(filename, str) or not filename.strip():
            raise ValueError("Filename cannot be empty.")
        clean = filename.strip()
        if "\x00" in clean:
            raise ValueError("Filename contains invalid null characters.")
        if ".." in clean or "/" in clean or "\\" in clean:
            clean = Path(clean).name
        if not clean or clean in {".", ".."}:
            raise ValueError("Invalid filename.")
        return clean

    def validate_extension(self, filename: str) -> str:
        clean = self.validate_filename(filename)
        extension = Path(clean).suffix.lower()

        if extension not in self.ALLOWED_TYPES:
            raise ValueError(f"Unsupported file extension: {extension}")
        return extension

    def validate_size(self, file_size: int) -> None:
        if file_size <= 0:
            raise ValueError("File cannot be empty.")

        if file_size > self.MAX_FILE_SIZE:
            raise ValueError("File exceeds the 25 MB limit.")

    def _validate_openxml(self, file_bytes: bytes, required_entry: str) -> None:
        """Validate ZIP container and internal OpenXML structure for DOCX/XLSX."""
        if not file_bytes.startswith(b"PK\x03\x04"):
            raise ValueError("File content does not match its extension.")
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
                names = zf.namelist()
                if "[Content_Types].xml" not in names:
                    raise ValueError("File content does not match its extension.")
                if not any(name.startswith(required_entry) for name in names):
                    raise ValueError("File content does not match its extension.")
        except (zipfile.BadZipFile, zipfile.LargeZipFile):
            raise ValueError("Corrupt or invalid Office document.")

    def validate_signature(self, file_bytes: bytes, extension: str) -> None:
        signatures = {
            ".pdf": lambda data: data.startswith(b"%PDF-"),
            ".doc": lambda data: data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
            ".png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
            ".jpg": lambda data: data.startswith(b"\xff\xd8\xff"),
            ".jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
            ".docx": lambda data: self._validate_openxml(data, "word/"),
            ".xlsx": lambda data: self._validate_openxml(data, "xl/"),
        }

        if extension in signatures:
            checker = signatures[extension]
            if extension in {".docx", ".xlsx"}:
                checker(file_bytes)
            elif not checker(file_bytes):
                raise ValueError("File content does not match its extension.")

    def validate(
        self,
        filename: str,
        file_size: int,
        file_bytes: bytes,
    ) -> dict:
        clean_filename = self.validate_filename(filename)
        extension = self.validate_extension(clean_filename)
        self.validate_size(file_size)
        self.validate_signature(file_bytes, extension)

        return {
            "filename": clean_filename,
            "extension": extension,
            "file_size": file_size,
            "mime_type": self.ALLOWED_TYPES[extension],
            "valid": True,
        }
