
import os
from pathlib import Path
from uuid import uuid4


class LocalDocumentStorage:
    """Stores uploaded documents outside the frontend's public directory."""

    def __init__(self, storage_root: Path | str | None = None):
        if storage_root is not None:
            self.storage_root = Path(storage_root).resolve()
        else:
            project_root = Path(__file__).resolve().parents[6]
            self.storage_root = Path(
                os.getenv(
                    "DOCUMENT_STORAGE_PATH",
                    str(project_root / "storage" / "documents"),
                )
            ).resolve()

        self.storage_root.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, storage_key: str) -> Path:
        """Resolve storage key safely and prevent path traversal."""
        if not storage_key or not isinstance(storage_key, str) or not storage_key.strip():
            raise ValueError("Invalid storage key.")
        key_str = storage_key.strip()
        if "/" in key_str or "\\" in key_str or ".." in key_str:
            raise ValueError("Invalid storage key: directory traversal or path separators not allowed.")
        clean_name = Path(key_str).name
        if not clean_name or clean_name in {".", ".."}:
            raise ValueError("Invalid storage key.")
        file_path = (self.storage_root / clean_name).resolve()
        if self.storage_root not in file_path.parents and file_path != self.storage_root:
            raise ValueError("Invalid storage key.")
        return file_path

    def save(self, file_bytes: bytes, extension: str) -> str:
        """Save a file using a generated unique name. Returns its storage key."""
        clean_ext = extension.strip().lower()
        if not clean_ext.startswith("."):
            clean_ext = f".{clean_ext}"
        document_id = str(uuid4())
        storage_key = f"{document_id}{clean_ext}"

        file_path = self._resolve_safe_path(storage_key)
        file_path.write_bytes(file_bytes)

        return storage_key

    def delete(self, storage_key: str) -> bool:
        """Delete a stored file if it exists. Returns True if deleted, False otherwise."""
        try:
            file_path = self._resolve_safe_path(storage_key)
            if file_path.exists():
                file_path.unlink()
                return True
            return False
        except ValueError:
            return False

    def exists(self, storage_key: str) -> bool:
        """Check if a stored document exists on disk."""
        try:
            file_path = self._resolve_safe_path(storage_key)
            return file_path.is_file()
        except ValueError:
            return False

    def read(self, storage_key: str) -> bytes:
        """Read a stored document and return its original bytes."""
        file_path = self._resolve_safe_path(storage_key)

        if not file_path.is_file():
            raise FileNotFoundError("Stored document not found.")

        return file_path.read_bytes()
