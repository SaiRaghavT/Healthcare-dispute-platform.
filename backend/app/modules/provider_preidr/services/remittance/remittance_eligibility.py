"""Central acceptance policy for remittance evidence."""

from __future__ import annotations

import hashlib
import json


# No warning code is currently established as harmless by the verified mapping
# registry. Keep this empty until a warning has an explicit policy review.
WARNING_APPROVAL_ALLOWLIST: frozenset[str] = frozenset()


def validation_fingerprint(contract_payload: dict) -> str:
    validation = contract_payload.get("validation", {})
    encoded = json.dumps(validation, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def batch_eligibility(contract_payload: dict, approval: dict | None = None) -> tuple[bool, str]:
    """Return whether evidence may be treated as accepted payer evidence."""
    ingestion = contract_payload.get("ingestion", {})
    validation = contract_payload.get("validation", {})
    disposition = ingestion.get("disposition")
    status = validation.get("status")
    if disposition != "ACCEPTED":
        return False, f"INGESTION_{disposition or 'UNKNOWN'}"
    issues = validation.get("issues", [])
    if any(item.get("severity") == "ERROR" for item in issues):
        return False, "VALIDATION_ERROR_PRESENT"
    if status == "VALID":
        if any(item.get("severity") == "WARNING" for item in issues):
            return False, "WARNING_STATUS_MISMATCH"
        return True, "ELIGIBLE"
    if status == "VALID_WITH_WARNINGS":
        codes = {
            str(item.get("code") or "").strip().upper()
            for item in issues
            if item.get("severity") == "WARNING"
        }
        if not codes or not codes.issubset(WARNING_APPROVAL_ALLOWLIST):
            return False, "WARNING_NOT_APPROVED_BY_POLICY"
        if not approval or approval.get("decision") != "APPROVE":
            return False, "AWAITING_REVIEWER_APPROVAL"
        # The current API authenticates service clients only. Until a trusted
        # human reviewer principal exists, no persisted approval is authoritative.
        if approval.get("principal_type") != "HUMAN_REVIEWER":
            return False, "HUMAN_REVIEWER_AUTH_UNAVAILABLE"
        if not approval.get("authenticated_client_id"):
            return False, "REVIEWER_IDENTITY_MISSING"
        if approval.get("validation_fingerprint") != validation_fingerprint(contract_payload):
            return False, "REVIEW_SNAPSHOT_MISMATCH"
        return True, "ELIGIBLE"
    if status == "PARTIAL":
        return False, "PARTIAL_EVIDENCE"
    if status == "INVALID":
        return False, "INVALID_EVIDENCE"
    return False, "UNKNOWN_VALIDATION_STATUS"


def target_identity(target: dict | None) -> tuple[str, str] | None:
    """Normalize a target to an exact typed identity; never compare UUID alone."""
    if not isinstance(target, dict):
        return None
    source_type = target.get("source_type")
    key_by_type = {"STAGED": "claim_intake_id", "CANONICAL": "dispute_claim_id", "CANONICAL_CLAIM": "canonical_claim_id"}
    key = key_by_type.get(source_type)
    value = target.get(key) if key else None
    if value is None:
        return None
    return source_type, str(value)


def active_lineage_is_valid(chain: dict, adjudication_id: str, lineage: dict) -> bool:
    return (
        chain.get("status") == "VALIDATED"
        and str(adjudication_id) in {str(value) for value in chain.get("active_leaves", [])}
        and lineage.get("chain_state") == "ACTIVE"
    )


def evidence_acceptance_status(
    contract_payload: dict,
    *,
    match_status: str | None,
    target: dict | None,
    lineage_chain: dict,
    adjudication_id: str,
    lineage: dict,
    approval: dict | None = None,
) -> tuple[str, str | None]:
    """Evaluate accepted evidence from batch, current match, target and lineage."""
    eligible, reason = batch_eligibility(contract_payload, approval)
    if not eligible:
        return "EXCLUDED", reason
    if not match_status:
        return "RETAINED", "MATCH_NOT_EVALUATED"
    if match_status != "MATCHED":
        return ("NEEDS_REVIEW" if match_status in {"NEEDS_REVIEW", "AMBIGUOUS", "DUPLICATE_REVIEW"} else "EXCLUDED"), match_status
    if target_identity(target) is None:
        return "EXCLUDED", "MATCH_TARGET_INVALID"
    if not active_lineage_is_valid(lineage_chain, adjudication_id, lineage):
        return "EXCLUDED", "CORRECTION_LINEAGE_NOT_ACTIVE"
    return "ACCEPTED", None
