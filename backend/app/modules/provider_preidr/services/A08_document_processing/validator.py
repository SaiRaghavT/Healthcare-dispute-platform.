
from pathlib import Path


class DocumentValidator:
    """
    Validates uploaded documents before they enter the system.
    """

    MAX_FILE_SIZE = 25 * 1024 * 1024

    ALLOWED_TYPES = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }

    def validate_extension(self, filename: str) -> None:
        extension = Path(filename).suffix.lower()

        if extension not in self.ALLOWED_TYPES:
            raise ValueError(f"Unsupported file extension: {extension}")

    def validate_size(self, file_size: int) -> None:
        if file_size <= 0:
            raise ValueError("File cannot be empty.")

        if file_size > self.MAX_FILE_SIZE:
            raise ValueError("File exceeds the 25 MB limit.")

    def validate_signature(self, file_bytes: bytes, extension: str) -> None:
        signatures = {
            ".pdf": lambda data: data.startswith(b"%PDF-"),
            ".png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
            ".jpg": lambda data: data.startswith(b"\xff\xd8\xff"),
            ".jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
        }

        if extension in signatures:
            if not signatures[extension](file_bytes):
                raise ValueError("File content does not match its extension.")

    def validate(
        self,
        filename: str,
        file_size: int,
        file_bytes: bytes,
    ) -> dict:

        self.validate_extension(filename)
        self.validate_size(file_size)

        extension = Path(filename).suffix.lower()

        self.validate_signature(file_bytes, extension)

        return {
            "filename": filename,
            "extension": extension,
            "file_size": file_size,
            "mime_type": self.ALLOWED_TYPES[extension],
            "valid": True,
        }
