"""Deterministic identifiers used by the remittance evidence contract."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID, uuid5


_RECONCILIATION_NAMESPACE = UUID("fb72c555-f2be-53cf-a2db-3a67a7446e58")


def evidence_identity(
    *,
    source_file_sha256: str,
    transaction_control_number: str,
    segment_ordinal: int,
    loop_id: str | None,
    scope: str,
    segment_id: str,
    element_position: int | None,
    component_position: int | None,
    repetition_position: int | None,
    parser_version: str,
    ruleset_version: str,
) -> str:
    """Return a stable, versioned identity without using PHI or database IDs."""
    material = {
        "identity_version": "evidence-id-v1",
        "source_file_sha256": source_file_sha256.lower(),
        "transaction_control_number": transaction_control_number,
        "segment_ordinal": segment_ordinal,
        "loop_id": loop_id,
        "scope": scope,
        "segment_id": segment_id,
        "element_position": element_position,
        "component_position": component_position,
        "repetition_position": repetition_position,
        "parser_version": parser_version,
        "ruleset_version": ruleset_version,
    }
    canonical = json.dumps(
        material,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return "evidence-id-v1:" + hashlib.sha256(canonical).hexdigest()


def file_idempotency_key(sender_id: str, source_file_sha256: str) -> str:
    """Build a sender-scoped key; policy must supply the approved sender ID."""
    if not sender_id.strip():
        raise ValueError("sender_id cannot be blank")
    digest = source_file_sha256.lower()
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("source_file_sha256 must be a 64-character SHA-256 hex digest")
    return f"file-delivery-v1:{sender_id}:{digest}"


def transaction_reconciliation_identity(
    *, transaction_id: UUID, ruleset_version: str, evidence: dict
) -> tuple[UUID, str]:
    """Return deterministic evidence digest and reconciliation ID."""
    canonical = json.dumps(
        {"ruleset_version": ruleset_version, "evidence": evidence},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    identity = uuid5(
        _RECONCILIATION_NAMESPACE,
        f"transaction-reconciliation-v1:{transaction_id}:{ruleset_version}:{digest}",
    )
    return identity, digest
