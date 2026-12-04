"""Encryption helpers for persisted workflow inputs and agent results."""

import os

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    key = os.getenv("WORKFLOW_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("Workflow encryption is not configured.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("Workflow encryption is not configured correctly.") from exc


def encrypt_workflow_value(value: bytes) -> bytes:
    return _fernet().encrypt(value)


def decrypt_workflow_value(value: bytes) -> bytes:
    try:
        return _fernet().decrypt(value)
    except InvalidToken as exc:
        raise RuntimeError("Persisted workflow data could not be decrypted.") from exc
