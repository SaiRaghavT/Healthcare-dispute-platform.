"""Protected A01 rejected-submission storage; no database or public retrieval."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import LocalProtectedArtifactStore


class RejectedSubmissionStore:
    def __init__(self, root, retention_days):
        self.root = Path(root)
        if not self.root.is_absolute() or any(part.casefold() in {"public", "static", "wwwroot"} for part in self.root.parts):
            raise ValueError("Quarantine requires an absolute private directory")
        if not 1 <= retention_days <= 365:
            raise ValueError("An explicit quarantine retention period between 1 and 365 days is required")
        if self.root.is_symlink():
            raise ValueError("Quarantine cannot use a symbolic link")
        self.retention_days = retention_days

    @classmethod
    def configured(cls):
        root = os.environ.get("PROVIDER_PREIDR_A01_QUARANTINE_ROOT")
        days = os.environ.get("PROVIDER_PREIDR_A01_QUARANTINE_RETENTION_DAYS")
        if not root or not days:
            raise ValueError("Protected quarantine is not configured")
        return cls(root, int(days))

    def store(self, body, *, provider_id, principal_id, source_system):
        if not isinstance(body, bytes) or not body or len(body) > 2 * 1024 * 1024:
            raise ValueError("Unsupported rejected-submission size")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        LocalProtectedArtifactStore._secure_directory(self.root)
        identifier = uuid4()
        target = self.root / f"{identifier}.quarantine"
        now = datetime.now(timezone.utc)
        record = {"quarantine_id": str(identifier), "provider_id": str(provider_id),
            "principal_id": str(principal_id), "source_system": source_system,
            "received_at": now.isoformat(), "expires_at": (now + timedelta(days=self.retention_days)).isoformat(),
            "reason_code": "INVALID_FHIR_SUBMISSION", "sha256": hashlib.sha256(body).hexdigest(),
            "body_base64": base64.b64encode(body).decode("ascii")}
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            # Restrict the empty file before any patient data is written.
            LocalProtectedArtifactStore._secure_file(target)
            stream.write(json.dumps(record, separators=(",", ":")).encode())
            stream.flush()
            os.fsync(stream.fileno())
        return identifier
