"""Private local storage for raw X12 artifacts (no encryption-at-rest claim)."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import uuid
import csv
from functools import lru_cache
from collections.abc import Callable
from pathlib import Path

from backend.app.modules.provider_preidr.schemas.remittance import ProtectedArtifactRef

_ARTIFACT_NAMESPACE = uuid.UUID("7a5bbd29-3e12-5d23-9242-7d8a8c23af41")
_ALLOWED_EXTENSIONS = {".x12", ".edi", ".835"}
_ALLOWED_MEDIA_TYPES = {"application/edi-x12", "application/octet-stream", "text/plain"}
_STORAGE_KEY = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}\.x12$")


class ArtifactAuthorizationError(PermissionError):
    pass


class LocalProtectedArtifactStore:
    def __init__(
        self,
        root: Path,
        *,
        max_file_bytes: int = 10 * 1024 * 1024,
        access_policy_id: str = "restricted-backend-only",
        retention_policy_id: str = "remittance-retention-v1",
        authorizer: Callable[[str, uuid.UUID], bool] | None = None,
    ) -> None:
        root = Path(root).expanduser()
        if not root.is_absolute():
            raise ValueError("Artifact root must be an absolute path.")
        if any(part.casefold() in {"public", "static", "wwwroot"} for part in root.parts):
            raise ValueError("Artifact root cannot be inside a public/static directory.")
        if max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be positive.")
        if root.exists() and root.is_symlink():
            raise ValueError("Artifact root cannot be a symbolic link.")
        self.root = root.resolve()
        self.max_file_bytes = max_file_bytes
        self.access_policy_id = access_policy_id
        self.retention_policy_id = retention_policy_id
        self.authorizer = authorizer

    @classmethod
    def from_environment(cls, *, authorizer=None) -> "LocalProtectedArtifactStore":
        configured_root = os.getenv("REMITTANCE_ARTIFACT_ROOT", "").strip()
        if not configured_root:
            raise RuntimeError("REMITTANCE_ARTIFACT_ROOT must be explicitly configured.")
        return cls(
            Path(configured_root),
            max_file_bytes=int(os.getenv("REMITTANCE_MAX_FILE_BYTES", str(10 * 1024 * 1024))),
            access_policy_id=os.getenv("REMITTANCE_ARTIFACT_ACCESS_POLICY", "restricted-backend-only"),
            retention_policy_id=os.getenv("REMITTANCE_ARTIFACT_RETENTION_POLICY", "remittance-retention-v1"),
            authorizer=authorizer,
        )

    def store(self, content: bytes, *, filename: str, content_type: str | None = None) -> ProtectedArtifactRef:
        extension = Path(filename).suffix.casefold()
        if (
            extension not in _ALLOWED_EXTENSIONS
            or Path(filename).name != filename
            or "/" in filename
            or "\\" in filename
        ):
            raise ValueError("Only basename X12/EDI filenames with .x12, .edi or .835 extensions are accepted.")
        if content_type and content_type.split(";", 1)[0].strip().lower() not in _ALLOWED_MEDIA_TYPES:
            raise ValueError("Unsupported X12 artifact media type.")
        if not isinstance(content, bytes) or not content:
            raise ValueError("Artifact content must be non-empty bytes.")
        if len(content) > self.max_file_bytes:
            raise ValueError("Artifact exceeds configured maximum size.")
        probe = content[3:] if content.startswith(b"\xef\xbb\xbf") else content
        if not probe.startswith(b"ISA") or b"\x00" in content:
            raise ValueError("Artifact does not have a supported X12 byte signature.")

        digest = hashlib.sha256(content).hexdigest()
        artifact_id = uuid.uuid5(_ARTIFACT_NAMESPACE, digest)
        key = f"{digest[:2]}/{digest}.x12"
        target = self._resolve_key(key)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._secure_directory(self.root)
        self._secure_directory(target.parent)
        try:
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IRUSR | stat.S_IWUSR)
        except FileExistsError:
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise RuntimeError("Artifact key collision detected.")
        else:
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
            except Exception:
                try:
                    target.unlink(missing_ok=True)
                finally:
                    raise
        self._secure_file(target)
        return ProtectedArtifactRef(
            artifact_id=artifact_id,
            storage_key=key,
            content_sha256=digest,
            access_policy_id=self.access_policy_id,
            retention_policy_id=self.retention_policy_id,
        )

    def read(self, artifact: ProtectedArtifactRef, *, actor_id: str) -> bytes:
        if not actor_id or self.authorizer is None or not self.authorizer(actor_id, artifact.artifact_id):
            raise ArtifactAuthorizationError("Actor is not authorized to read this artifact.")
        path = self._resolve_key(artifact.storage_key)
        if not path.is_file():
            raise FileNotFoundError("Protected artifact was not found.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != artifact.content_sha256:
            raise RuntimeError("Stored artifact integrity check failed.")
        return content

    def exists(self, artifact: ProtectedArtifactRef) -> bool:
        path = self._resolve_key(artifact.storage_key)
        if not path.is_file():
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == artifact.content_sha256

    def _resolve_key(self, key: str) -> Path:
        if not _STORAGE_KEY.fullmatch(key):
            raise ValueError("Invalid protected artifact storage key.")
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Artifact storage key escapes the configured root.")
        return path

    @staticmethod
    def _secure_directory(path: Path) -> None:
        if path.is_symlink():
            raise ValueError("Artifact storage directories cannot be symbolic links.")
        if os.name == "nt":
            _set_windows_acl(path, directory=True)
            return
        path.chmod(0o700)

    @staticmethod
    def _secure_file(path: Path) -> None:
        if os.name == "nt":
            _set_windows_acl(path, directory=False)
            return
        path.chmod(0o600)


@lru_cache(maxsize=1)
def _windows_current_user_sid() -> str:
    output = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    fields = next(csv.reader([output.strip()]))
    sid = fields[-1].strip()
    if not sid.startswith("S-"):
        raise RuntimeError("Could not determine Windows service account SID for artifact ACL.")
    return sid


def _set_windows_acl(path: Path, *, directory: bool) -> None:
    sid = _windows_current_user_sid()
    permission = f"*{sid}:(OI)(CI)F" if directory else f"*{sid}:F"
    subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", permission],
        check=True,
        capture_output=True,
        text=True,
    )
