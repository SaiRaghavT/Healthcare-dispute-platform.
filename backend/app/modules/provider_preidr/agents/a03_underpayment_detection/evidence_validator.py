
"""
Validate A02 analysis provenance and accepted remittance evidence for A03.

Responsibilities:
- Validate the persisted A02 analysis snapshot and its SHA-256 hash.
- Validate A02 execution and financial-data quality.
- Validate accepted remittance adjudications.
- Verify active adjudications against the complete adjudication collection.
- Reject inactive, unmatched, unaccepted, or invalid-lineage evidence.
- Distinguish incomplete evidence from contradictory evidence.

Important boundaries:
- Does not modify A02 records.
- Does not recalculate A02 financial amounts.
- Does not infer missing payment amounts.
- Does not treat excluded or inactive evidence as payment evidence.
- Does not calculate underpayments.
- Does not assess Federal IDR eligibility.
"""

from __future__ import annotations

import hashlib
import json

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal


EvidenceStatus = Literal[
    "REMITTANCE_VERIFIED",
    "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
    "NOT_RELIABLE_INCOMPLETE",
    "NOT_RELIABLE_CONFLICTING_EVIDENCE",
]


# ---------------------------------------------------------------------
# Result contract
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceValidationResult:
    """Immutable result of A02 evidence validation."""

    status: EvidenceStatus
    is_reliable: bool

    accepted_adjudications: tuple[dict[str, Any], ...]

    excluded_evidence_count: int

    limitations: tuple[str, ...]
    errors: tuple[str, ...]

    analysis_id: str | None = None
    analysis_version: int | None = None
    source_snapshot_hash: str | None = None

    @property
    def has_verified_remittance(self) -> bool:
        """Whether at least one accepted active remittance exists."""

        return (
            self.status == "REMITTANCE_VERIFIED"
            and bool(self.accepted_adjudications)
        )


# ---------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------


def _get(
    value: Any,
    key: str,
    default: Any = None,
) -> Any:
    """Read a field from a dictionary or an object."""

    if isinstance(value, dict):
        return value.get(key, default)

    return getattr(value, key, default)


def _as_dict(value: Any) -> dict[str, Any]:
    """
    Convert a supported A02 snapshot object into a dictionary.

    Supports:
    - Python dictionaries
    - Pydantic v2 models
    """

    if isinstance(value, dict):
        return value

    if hasattr(value, "model_dump"):
        result = value.model_dump(mode="python")

        if isinstance(result, dict):
            return result

    raise TypeError(
        "A02 analysis must be a dictionary or a Pydantic model."
    )


def _is_non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_decimal(value: Any) -> Decimal | None:
    """
    Convert a supported numeric value to Decimal.

    Floats and booleans are deliberately rejected to avoid
    introducing binary floating-point inaccuracies.
    """

    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, float):
        return None

    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None

    if not result.is_finite():
        return None

    return result


def _enum_value(value: Any) -> Any:
    """Return an enum's value when one is supplied."""

    return getattr(value, "value", value)


def _has_source_payment_data(analysis: Any) -> bool:
    """
    Check whether A02 contains an effective paid amount.

    This is source payment information, not proof of an
    independently accepted remittance.
    """

    paid_amount = _get(analysis, "effective_paid_amount")

    return _parse_decimal(paid_amount) is not None


def _canonical_json(value: Any) -> str:
    """
    Serialize JSON-compatible data deterministically.

    This helper is used only for comparing snapshot records.
    It does not replace A02's canonical snapshot generation.
    """

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------
# A02 snapshot integrity
# ---------------------------------------------------------------------


def _validate_snapshot_integrity(
    analysis: Any,
) -> list[str]:
    """
    Validate A02 snapshot provenance.

    Checks:
    - Analysis ID exists.
    - Analysis version exists.
    - Source snapshot exists.
    - Canonical source snapshot exists.
    - SHA-256 hash matches.
    - Canonical JSON represents the stored snapshot.
    - Snapshot schema version is supported.
    """

    errors: list[str] = []

    analysis_id = _get(analysis, "analysis_id")
    analysis_version = _get(analysis, "analysis_version")

    snapshot = _get(analysis, "source_snapshot")
    canonical = _get(analysis, "source_snapshot_canonical")
    expected_hash = _get(analysis, "source_snapshot_hash")

    if analysis_id is None:
        errors.append("A02 analysis ID is missing.")

    if analysis_version is None:
        errors.append("A02 analysis version is missing.")

    if not isinstance(snapshot, dict):
        errors.append(
            "A02 source_snapshot is missing or is not a dictionary."
        )
        return errors

    if not isinstance(canonical, str) or not canonical:
        errors.append(
            "A02 canonical source snapshot is missing."
        )
        return errors

    if (
        not isinstance(expected_hash, str)
        or len(expected_hash) != 64
    ):
        errors.append(
            "A02 source snapshot SHA-256 hash is missing or invalid."
        )
        return errors

    try:
        actual_hash = hashlib.sha256(
            canonical.encode("utf-8")
        ).hexdigest()
    except (TypeError, ValueError):
        errors.append(
            "A02 canonical source snapshot could not be hashed."
        )
        return errors

    if actual_hash.lower() != expected_hash.lower():
        errors.append(
            "A02 source snapshot hash does not match its canonical content."
        )

    try:
        canonical_payload = json.loads(canonical)

    except (json.JSONDecodeError, TypeError):
        errors.append(
            "A02 canonical source snapshot is not valid JSON."
        )
        return errors

    if not isinstance(canonical_payload, dict):
        errors.append(
            "A02 canonical source snapshot must contain a JSON object."
        )
        return errors

    if canonical_payload != snapshot:
        errors.append(
            "A02 source_snapshot differs from its canonical JSON content."
        )

    if snapshot.get("snapshot_schema_version") != "1.0":
        errors.append(
            "Unsupported or missing A02 snapshot schema version."
        )

    return errors


# ---------------------------------------------------------------------
# A02 financial analysis quality
# ---------------------------------------------------------------------


def _validate_analysis_quality(
    analysis: Any,
) -> tuple[list[str], list[str]]:
    """
    Validate A02 execution and financial-data quality.

    Returns:
        errors:
            Conditions that prevent reliable evidence assessment.

        limitations:
            Non-fatal conditions that downstream logic must preserve.
    """

    errors: list[str] = []
    limitations: list[str] = []

    analysis_status = _enum_value(
        _get(analysis, "analysis_status")
    )

    if analysis_status != "COMPLETED":
        errors.append(
            "A02 analysis is not COMPLETED "
            f"(status={analysis_status!r})."
        )

    if _get(analysis, "currency_consistent") is not True:
        errors.append(
            "A02 currency consistency is false or unavailable."
        )

    completeness = _enum_value(
        _get(analysis, "data_completeness")
    )

    if completeness != "COMPLETE":
        errors.append(
            "A02 financial data is not complete "
            f"(status={completeness!r})."
        )

    consistency = _enum_value(
        _get(analysis, "consistency_status")
    )

    if consistency in {
        "MATERIAL_DISCREPANCY",
        "CURRENCY_MISMATCH",
        "DATA_INCOMPLETE",
    }:
        errors.append(
            "A02 financial consistency is not reliable "
            f"(status={consistency})."
        )

    elif consistency == "ROUNDING_VARIANCE":
        limitations.append(
            "A02 reported a rounding variance. Preserve this limitation "
            "when interpreting the financial analysis."
        )

    elif consistency is None:
        limitations.append(
            "A02 consistency status is unavailable."
        )

    currency = _get(analysis, "currency")

    if not _is_non_empty_string(currency):
        errors.append(
            "A02 analysis does not contain a valid currency."
        )

    paid_amount = _get(
        analysis,
        "effective_paid_amount",
    )

    if paid_amount is None:
        limitations.append(
            "A02 does not contain an effective paid amount."
        )

    elif _parse_decimal(paid_amount) is None:
        errors.append(
            "A02 effective paid amount is not a valid finite decimal."
        )

    return errors, limitations


# ---------------------------------------------------------------------
# Individual accepted adjudication validation
# ---------------------------------------------------------------------


def _validate_active_adjudication(
    item: Any,
) -> tuple[bool, list[str]]:
    """
    Validate one adjudication before treating it as payment evidence.

    A02 must already have matched and accepted the evidence.

    A03 independently verifies:
    - Matching status.
    - Acceptance status.
    - Active payment status.
    - Correction lineage.
    - Required identifiers.
    - Transaction payment amount.

    A transaction-level payment amount is not automatically proof
    of a particular service-line payment. Later A03 logic must use
    appropriate line-level evidence before making line-level findings.
    """

    errors: list[str] = []

    if not isinstance(item, dict):
        return False, [
            "Adjudication entry is not a dictionary."
        ]

    adjudication = item.get("adjudication")
    matching = item.get("matching")
    transaction = item.get("transaction")
    batch = item.get("batch")

    if not isinstance(adjudication, dict):
        errors.append("Adjudication details are missing.")

    if not isinstance(matching, dict):
        errors.append("Matching details are missing.")

    if not isinstance(transaction, dict):
        errors.append("Transaction details are missing.")

    if not isinstance(batch, dict):
        errors.append("Remittance batch details are missing.")

    if errors:
        return False, errors

    # Matching and acceptance checks.

    if matching.get("status") != "MATCHED":
        errors.append(
            "Adjudication does not have MATCHED status."
        )

    if matching.get("acceptance_status") != "ACCEPTED":
        errors.append(
            "Adjudication has not been accepted by A02."
        )

    if adjudication.get("active_for_payment") is not True:
        errors.append(
            "Adjudication is not marked active_for_payment."
        )

    # Correction lineage checks.

    lineage = adjudication.get("lineage_validation")

    if not isinstance(lineage, dict):
        errors.append(
            "Correction lineage validation is missing."
        )

    elif lineage.get("status") != "VALIDATED":
        errors.append(
            "Correction lineage has not been validated."
        )

    # Required identifiers.

    if not _is_non_empty_string(
        adjudication.get("adjudication_id")
    ):
        errors.append(
            "Adjudication identifier is missing or invalid."
        )

    if not _is_non_empty_string(
        batch.get("batch_id")
    ):
        errors.append(
            "Remittance batch identifier is missing or invalid."
        )

    if not _is_non_empty_string(
        transaction.get("transaction_id")
    ):
        errors.append(
            "Remittance transaction identifier is missing or invalid."
        )

    if not matching.get("accepted_target"):
        errors.append(
            "Accepted claim target is missing."
        )

    # Transaction-level payment validation.
    #
    # Do not treat a generic evidence dictionary as proof that
    # a usable payment amount exists.

    payment_amount = transaction.get("payment_amount")

    if payment_amount is None:
        errors.append(
            "Accepted remittance transaction payment amount is missing."
        )

    elif _parse_decimal(payment_amount) is None:
        errors.append(
            "Accepted remittance transaction payment amount "
            "is not a valid finite decimal."
        )

    return not errors, errors


# ---------------------------------------------------------------------
# Accepted remittance snapshot validation
# ---------------------------------------------------------------------


def _validate_remittance_snapshot(
    source_snapshot: dict[str, Any],
) -> tuple[
    list[dict[str, Any]],
    int,
    list[str],
    list[str],
    list[str],
]:
    """
    Validate the accepted_remittance section created by A02.

    Returns:
        accepted:
            Independently validated active adjudications.

        excluded_count:
            Number of excluded evidence entries.

        errors:
            Structural or evidence-validation errors.

        conflicts:
            Errors indicating contradictory snapshot records.

        limitations:
            Non-fatal evidence limitations.
    """

    accepted: list[dict[str, Any]] = []

    errors: list[str] = []
    conflicts: list[str] = []
    limitations: list[str] = []

    remittance = source_snapshot.get("accepted_remittance")

    if not isinstance(remittance, dict):
        return (
            accepted,
            0,
            [
                "A02 accepted_remittance section is missing or invalid."
            ],
            conflicts,
            limitations,
        )

    if remittance.get("version") != 1:
        errors.append(
            "Unsupported accepted_remittance snapshot version."
        )

    adjudications = remittance.get("adjudications", [])
    active_adjudications = remittance.get(
        "active_adjudications",
        [],
    )
    excluded_evidence = remittance.get(
        "excluded_evidence",
        [],
    )

    if not isinstance(adjudications, list):
        errors.append(
            "Accepted remittance adjudications must be a list."
        )
        adjudications = []

    if not isinstance(active_adjudications, list):
        errors.append(
            "Active remittance adjudications must be a list."
        )
        active_adjudications = []

    if not isinstance(excluded_evidence, list):
        errors.append(
            "Excluded remittance evidence must be a list."
        )
        excluded_evidence = []

    # -------------------------------------------------------------
    # Build the original adjudication lookup.
    # -------------------------------------------------------------

    original_by_id: dict[str, dict[str, Any]] = {}

    for item in adjudications:

        if not isinstance(item, dict):
            errors.append(
                "An adjudication entry is not a dictionary."
            )
            continue

        adjudication = item.get("adjudication")

        if not isinstance(adjudication, dict):
            errors.append(
                "An adjudication entry has missing or invalid details."
            )
            continue

        adjudication_id = adjudication.get("adjudication_id")

        if not _is_non_empty_string(adjudication_id):
            errors.append(
                "An adjudication entry has a missing or invalid ID."
            )
            continue

        if adjudication_id in original_by_id:
            conflicts.append(
                f"Duplicate adjudication ID found: {adjudication_id}."
            )
            continue

        original_by_id[adjudication_id] = item

    # -------------------------------------------------------------
    # Validate active adjudication entries.
    # -------------------------------------------------------------

    active_by_id: dict[str, dict[str, Any]] = {}

    for item in active_adjudications:

        if not isinstance(item, dict):
            errors.append(
                "An active adjudication entry is not a dictionary."
            )
            continue

        adjudication = item.get("adjudication")

        if not isinstance(adjudication, dict):
            errors.append(
                "An active adjudication has missing or invalid details."
            )
            continue

        adjudication_id = adjudication.get("adjudication_id")

        if not _is_non_empty_string(adjudication_id):
            errors.append(
                "An active adjudication has a missing or invalid ID."
            )
            continue

        if adjudication_id in active_by_id:
            conflicts.append(
                f"Duplicate active adjudication ID found: "
                f"{adjudication_id}."
            )
            continue

        active_by_id[adjudication_id] = item

        original_item = original_by_id.get(adjudication_id)

        if original_item is None:
            conflicts.append(
                f"Active adjudication {adjudication_id} "
                "is missing from the complete A02 adjudication collection."
            )
            continue

        # Verify that the active entry is exactly the same snapshot
        # record as the corresponding original entry.
        #
        # Checking only the ID is insufficient because other fields
        # could otherwise differ.

        try:
            active_json = _canonical_json(item)
            original_json = _canonical_json(original_item)

        except (TypeError, ValueError):
            errors.append(
                f"Adjudication {adjudication_id} "
                "could not be compared with its original record."
            )
            continue

        if active_json != original_json:
            conflicts.append(
                f"Active adjudication {adjudication_id} "
                "does not exactly match its original A02 record."
            )
            continue

        is_valid, item_errors = _validate_active_adjudication(item)

        if is_valid:
            accepted.append(item)

        else:
            errors.extend(
                f"Adjudication {adjudication_id}: {message}"
                for message in item_errors
            )

    # -------------------------------------------------------------
    # Verify the reverse relationship.
    #
    # Any record marked active_for_payment in the complete list
    # must also be present in active_adjudications.
    # -------------------------------------------------------------

    for adjudication_id, item in original_by_id.items():

        adjudication = item.get("adjudication", {})

        if adjudication.get("active_for_payment") is True:

            active_item = active_by_id.get(adjudication_id)

            if active_item is None:
                conflicts.append(
                    f"Adjudication {adjudication_id} is marked "
                    "active_for_payment but is absent from "
                    "active_adjudications."
                )

    # -------------------------------------------------------------
    # Excluded evidence.
    #
    # Excluded records are retained for audit purposes.
    # They must never be included in accepted payment evidence.
    # -------------------------------------------------------------

    if excluded_evidence:

        limitations.append(
            f"A02 retained {len(excluded_evidence)} excluded "
            "evidence record(s). They are not included as "
            "active payment evidence."
        )

    return (
        accepted,
        len(excluded_evidence),
        errors,
        conflicts,
        limitations,
    )


# ---------------------------------------------------------------------
# Main public validator
# ---------------------------------------------------------------------


def validate_a02_evidence(
    analysis: Any,
) -> EvidenceValidationResult:
    """
    Validate A02 analysis provenance and accepted remittance evidence.

    Args:
        analysis:
            Persisted A02 ClaimAnalysis represented as an
            A02AnalysisSnapshot Pydantic object or a compatible
            dictionary.

    Returns:
        EvidenceValidationResult:
            Reliability status, validated active adjudications,
            limitations and validation errors.

    Status meanings:

        REMITTANCE_VERIFIED:
            At least one active, matched, accepted adjudication
            has valid correction lineage and a valid transaction
            payment amount.

        SOURCE_ONLY_NOT_REMITTANCE_VERIFIED:
            A02 contains a usable effective paid amount, but no
            active accepted remittance adjudication is available.

        NOT_RELIABLE_INCOMPLETE:
            Required evidence or analysis information is missing,
            malformed, or incomplete.

        NOT_RELIABLE_CONFLICTING_EVIDENCE:
            The snapshot contains contradictory adjudication records,
            duplicate IDs, or inconsistent active-record representations.

    Important:
        REMITTANCE_VERIFIED means the transaction-level remittance
        evidence passed these checks. It does not establish that a
        particular service line was underpaid.

        A03 detection logic must separately verify that the required
        service-line payment and benchmark evidence are available.
    """

    analysis_dict = _as_dict(analysis)

    analysis_id_value = analysis_dict.get("analysis_id")
    analysis_version_value = analysis_dict.get("analysis_version")
    snapshot_hash_value = analysis_dict.get("source_snapshot_hash")
    provenance = {
        "analysis_id": str(analysis_id_value) if analysis_id_value is not None else None,
        "analysis_version": analysis_version_value if isinstance(analysis_version_value, int) and not isinstance(analysis_version_value, bool) else None,
        "source_snapshot_hash": snapshot_hash_value.lower() if isinstance(snapshot_hash_value, str) else None,
    }

    errors: list[str] = []
    conflicts: list[str] = []
    limitations: list[str] = []

    # -------------------------------------------------------------
    # Step 1: Validate A02 snapshot integrity.
    # -------------------------------------------------------------

    integrity_errors = _validate_snapshot_integrity(
        analysis_dict
    )

    errors.extend(integrity_errors)

    # -------------------------------------------------------------
    # Step 2: Validate A02 financial analysis quality.
    # -------------------------------------------------------------

    quality_errors, quality_limitations = (
        _validate_analysis_quality(analysis_dict)
    )

    errors.extend(quality_errors)
    limitations.extend(quality_limitations)

    source_snapshot = analysis_dict.get("source_snapshot")

    if not isinstance(source_snapshot, dict):

        return EvidenceValidationResult(
            **provenance,
            status="NOT_RELIABLE_INCOMPLETE",
            is_reliable=False,
            accepted_adjudications=(),
            excluded_evidence_count=0,
            limitations=tuple(limitations),
            errors=tuple(errors),
        )

    # -------------------------------------------------------------
    # Step 3: Validate accepted remittance evidence.
    # -------------------------------------------------------------

    (
        accepted,
        excluded_count,
        remittance_errors,
        remittance_conflicts,
        remittance_limitations,
    ) = _validate_remittance_snapshot(source_snapshot)

    errors.extend(remittance_errors)
    conflicts.extend(remittance_conflicts)
    limitations.extend(remittance_limitations)

    # -------------------------------------------------------------
    # Step 4: Resolve the final evidence status.
    # -------------------------------------------------------------

    # Contradictory evidence takes precedence over other errors.
    if conflicts:

        return EvidenceValidationResult(
            **provenance,
            status="NOT_RELIABLE_CONFLICTING_EVIDENCE",
            is_reliable=False,
            accepted_adjudications=(),
            excluded_evidence_count=excluded_count,
            limitations=tuple(limitations),
            errors=tuple(errors + conflicts),
        )

    # Missing or invalid information prevents reliable assessment.
    if errors:

        return EvidenceValidationResult(
            **provenance,
            status="NOT_RELIABLE_INCOMPLETE",
            is_reliable=False,
            accepted_adjudications=(),
            excluded_evidence_count=excluded_count,
            limitations=tuple(limitations),
            errors=tuple(errors),
        )

    # At least one valid accepted active adjudication exists.
    if accepted:

        return EvidenceValidationResult(
            **provenance,
            status="REMITTANCE_VERIFIED",
            is_reliable=True,
            accepted_adjudications=tuple(accepted),
            excluded_evidence_count=excluded_count,
            limitations=tuple(limitations),
            errors=(),
        )

    # -------------------------------------------------------------
    # Step 5: Source-only payment evidence.
    # -------------------------------------------------------------

    if _has_source_payment_data(analysis_dict):

        limitations.append(
            "A02 contains source payment information, but no active, "
            "accepted remittance adjudication was available. This "
            "information is not independently verified remittance "
            "evidence."
        )

        return EvidenceValidationResult(
            **provenance,
            status="SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
            is_reliable=True,
            accepted_adjudications=(),
            excluded_evidence_count=excluded_count,
            limitations=tuple(limitations),
            errors=(),
        )

    # -------------------------------------------------------------
    # Step 6: No usable payment evidence.
    # -------------------------------------------------------------

    return EvidenceValidationResult(
        **provenance,
        status="NOT_RELIABLE_INCOMPLETE",
        is_reliable=False,
        accepted_adjudications=(),
        excluded_evidence_count=excluded_count,
        limitations=tuple(limitations),
        errors=(
            "No accepted remittance evidence or usable A02 paid amount "
            "is available.",
        ),
    )
