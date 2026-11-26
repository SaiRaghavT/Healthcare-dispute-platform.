
import os
from pathlib import Path
from uuid import uuid4


class LocalDocumentStorage:
    """
    Stores uploaded documents outside the frontend's public directory.
    """

    def __init__(self):
        project_root = Path(__file__).resolve().parents[6]

        self.storage_root = Path(
            os.getenv(
                "DOCUMENT_STORAGE_PATH",
                str(project_root / "storage" / "documents")
            )
        )

        self.storage_root.mkdir(parents=True, exist_ok=True)

    def save(self, file_bytes: bytes, extension: str) -> str:
        """
        Save a file using a generated unique name.
        Returns its storage key.
        """

        document_id = str(uuid4())
        storage_key = f"{document_id}{extension}"

        file_path = self.storage_root / storage_key

        file_path.write_bytes(file_bytes)

        return storage_key

    def delete(self, storage_key: str) -> None:
        """
        Delete a stored file if it exists.
        """

        file_path = (self.storage_root / storage_key).resolve()

        if self.storage_root.resolve() not in file_path.parents:
            raise ValueError("Invalid storage key.")

        if file_path.exists():
            file_path.unlink()
            
    def read(self, storage_key: str) -> bytes:
        """
        Read a stored document and return its original bytes.
        """

        file_path = (self.storage_root / storage_key).resolve()

        if self.storage_root.resolve() not in file_path.parents:
            raise ValueError("Invalid storage key.")

        if not file_path.exists():
            raise FileNotFoundError("Stored document not found.")

        return file_path.read_bytes()
