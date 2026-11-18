
"""
A03 - Underpayment Finding Builder

Responsibilities:
- Convert deterministic detection results into structured A03 findings.
- Preserve A02 analysis provenance.
- Preserve benchmark and service-line evidence references.
- Mark findings requiring insufficient evidence appropriately.
- Preserve financial amounts without recalculating them.

Important:
- This module does not perform underpayment calculations.
- This module does not resolve contractual benchmarks.
- This module does not use CMS PUF, peer averages, or historical
  payments as contractual evidence.
- Federal IDR eligibility belongs to A05.
"""

from __future__ import annotations

from decimal import Decimal
from dataclasses import asdict
import json
from uuid import UUID, uuid5

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
    DetectionStatus,
    LineDetectionResult,
    UnderpaymentDetectionResult,
)

from backend.app.modules.provider_preidr.schemas.underpayment import (
    EvidenceConfidence,
    UnderpaymentFinding,
    UnderpaymentFindingType,
)


# ---------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------

POTENTIAL_UNDERPAYMENT_EXPLANATION = (
    "A potential contractual underpayment was identified by comparing "
    "the verified service-line allowed amount against the verified "
    "contractual expected allowed amount. This finding requires human "
    "review and is not a final adjudication or legal conclusion."
)


def _stable_finding_id(result: UnderpaymentDetectionResult, line: LineDetectionResult) -> UUID:
    """Bind domain identity to source provenance and material detection evidence.

    Fresh random IDs made equivalent A03 runs create new assessment versions.
    Keep historical fingerprint validation intact and stabilize newly built IDs.
    """
    payload = {"analysis_version": result.analysis_version,
               "source_snapshot_hash": result.source_snapshot_hash, "line": asdict(line)}
    return uuid5(result.analysis_id, json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str))

INSUFFICIENT_EVIDENCE_EXPLANATION = (
    "The service line could not be reliably assessed because the required "
    "benchmark, payment evidence, or source validation was unavailable "
    "or failed validation. No underpayment conclusion was reached."
)


# ---------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------

def _validate_detection_result(
    result: UnderpaymentDetectionResult,
) -> None:
    """Validate detection output and its A02 provenance."""

    if not isinstance(result, UnderpaymentDetectionResult):
        raise ValueError(
            "A valid UnderpaymentDetectionResult is required."
        )

    if result.federal_idr_eligibility_assessed is not False:
        raise ValueError(
            "A03 finding builder cannot process Federal IDR eligibility "
            "assessments. A05 owns this responsibility."
        )

    # Validate A02 analysis identity.
    try:
        UUID(str(result.analysis_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid A02 analysis ID.") from None

    if (
        isinstance(result.analysis_version, bool)
        or not isinstance(result.analysis_version, int)
        or result.analysis_version < 1
    ):
        raise ValueError("Invalid A02 analysis version.")

    # Validate the immutable source snapshot hash.
    if (
        not isinstance(result.source_snapshot_hash, str)
        or len(result.source_snapshot_hash) != 64
    ):
        raise ValueError("A02 source snapshot hash is invalid.")

    try:
        int(result.source_snapshot_hash, 16)
    except ValueError as exc:
        raise ValueError(
            "A02 source snapshot hash must be hexadecimal."
        ) from exc

    if not isinstance(result.line_results, tuple):
        raise ValueError(
            "Detection line_results must be a tuple."
        )

    # Validate every line result before accessing its attributes.
    for line in result.line_results:
        if not isinstance(line, LineDetectionResult):
            raise ValueError(
                "Detection line_results contains an invalid "
                "LineDetectionResult object."
            )

    line_numbers = [
        line.line_number
        for line in result.line_results
    ]

    if len(line_numbers) != len(set(line_numbers)):
        raise ValueError(
            "Detection result contains duplicate line numbers."
        )

    for line_number in line_numbers:
        if (
            isinstance(line_number, bool)
            or not isinstance(line_number, int)
            or line_number < 1
        ):
            raise ValueError(
                "Detection result contains an invalid line number."
            )

    count_fields = (
        ("lines_assessed", result.lines_assessed),
        (
            "lines_with_insufficient_evidence",
            result.lines_with_insufficient_evidence,
        ),
        (
            "lines_with_potential_underpayment",
            result.lines_with_potential_underpayment,
        ),
        (
            "lines_without_underpayment",
            result.lines_without_underpayment,
        ),
    )

    for field_name, value in count_fields:
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
        ):
            raise ValueError(
                f"Invalid {field_name} count."
            )

    expected_counts = {
        DetectionStatus.POTENTIAL_UNDERPAYMENT:
            result.lines_with_potential_underpayment,
        DetectionStatus.NO_UNDERPAYMENT_DETECTED:
            result.lines_without_underpayment,
        DetectionStatus.INSUFFICIENT_EVIDENCE:
            result.lines_with_insufficient_evidence,
    }

    for status, expected_count in expected_counts.items():
        actual_count = sum(
            1
            for line in result.line_results
            if line.status == status
        )

        if actual_count != expected_count:
            raise ValueError(
                f"Detection result count mismatch for {status.value}."
            )

    # Reject unsupported statuses rather than silently ignoring them.
    supported_statuses = set(expected_counts)

    for line in result.line_results:
        if line.status not in supported_statuses:
            raise ValueError(
                f"Unsupported detection status: {line.status}"
            )

    substantive_count = (
        result.lines_with_potential_underpayment
        + result.lines_without_underpayment
    )

    if result.lines_assessed != substantive_count:
        raise ValueError(
            "lines_assessed does not match the substantive line results."
        )

    if (
        result.lines_assessed
        + result.lines_with_insufficient_evidence
        != len(result.line_results)
    ):
        raise ValueError(
            "Detection result line counts are inconsistent."
        )


def _validate_financial_amount(
    value: Decimal | None,
    field_name: str,
    *,
    required: bool = False,
) -> None:
    """Validate an existing Decimal amount without recalculating it."""

    if value is None:
        if required:
            raise ValueError(
                f"{field_name} is required for this finding."
            )
        return

    if not isinstance(value, Decimal):
        raise ValueError(
            f"{field_name} must be a Decimal."
        )

    if not value.is_finite():
        raise ValueError(
            f"{field_name} must be finite."
        )

    if value < Decimal("0"):
        raise ValueError(
            f"{field_name} cannot be negative."
        )


def _build_evidence_references(
    evidence_id: str | None,
    adjudication_id: str | None,
) -> tuple[str, ...]:
    """Preserve available service-line evidence identifiers."""

    references = []

    if evidence_id:
        references.append(f"REMITTANCE_EVIDENCE:{evidence_id}")

    if adjudication_id:
        references.append(f"ADJUDICATION:{adjudication_id}")

    return tuple(references)
def _validate_required_identifier(
    value: str | None,
    field_name: str,
) -> None:
    """Require a non-empty string evidence identifier."""

    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"{field_name} must be a non-empty string; potential underpayment "
            "finding requires both evidence and adjudication references."
        )


# ---------------------------------------------------------------------
# Finding construction
# ---------------------------------------------------------------------

def _build_potential_underpayment_finding(
    result: UnderpaymentDetectionResult,
    line,
) -> UnderpaymentFinding:
    """Build a finding from a validated potential-underpayment result."""

    _validate_financial_amount(
        line.expected_allowed_amount,
        "expected_allowed_amount",
        required=True,
    )

    _validate_financial_amount(
        line.actual_allowed_amount,
        "actual_allowed_amount",
        required=True,
    )

    _validate_financial_amount(
        line.actual_paid_amount,
        "actual_paid_amount",
    )

    _validate_financial_amount(
        line.potential_underpayment_amount,
        "potential_underpayment_amount",
        required=True,
    )

    if line.potential_underpayment_amount <= Decimal("0"):
        raise ValueError(
            "Potential underpayment amount must be greater than zero."
        )

    if line.benchmark_id is None:
        raise ValueError(
            "Potential underpayment finding requires a benchmark ID."
        )

    if (
        isinstance(line.benchmark_version, bool)
        or not isinstance(line.benchmark_version, int)
        or line.benchmark_version < 1
    ):
        raise ValueError(
            "Potential underpayment finding requires a valid benchmark version."
        )

    if not line.currency:
        raise ValueError(
            "Potential underpayment finding requires a currency."
        )

    if result.currency != line.currency:
        raise ValueError(
            "Finding currency does not match detection result currency."
        )

    _validate_required_identifier(
        line.evidence_id,
        "evidence_id",
    )

    _validate_required_identifier(
        line.adjudication_id,
        "adjudication_id",
    )

    references = _build_evidence_references(
        evidence_id=line.evidence_id,
        adjudication_id=line.adjudication_id,
    )

    return UnderpaymentFinding(
        finding_id=_stable_finding_id(result, line),
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=result.analysis_id,
        analysis_version=result.analysis_version,
        source_snapshot_hash=result.source_snapshot_hash,
        line_number=line.line_number,
        benchmark_id=line.benchmark_id,
        benchmark_version=line.benchmark_version,
        currency=line.currency,
        expected_allowed_amount=line.expected_allowed_amount,
        actual_allowed_amount=line.actual_allowed_amount,
        actual_paid_amount=line.actual_paid_amount,
        potential_underpayment_amount=line.potential_underpayment_amount,
        explanation=(
            f"{POTENTIAL_UNDERPAYMENT_EXPLANATION} "
            f"Detection details: {line.explanation}"
        ),
        evidence_references=references,
        requires_human_review=True,
    )


def _build_insufficient_evidence_finding(
    result: UnderpaymentDetectionResult,
    line,
) -> UnderpaymentFinding:
    """Build a finding for a line that could not be assessed."""

    references = _build_evidence_references(
        evidence_id=line.evidence_id,
        adjudication_id=line.adjudication_id,
    )

    if not isinstance(line.explanation, str):
        raise ValueError(
            "Insufficient-evidence explanation must be a string."
        )

    details = line.explanation.strip()

    explanation = INSUFFICIENT_EVIDENCE_EXPLANATION

    if details:
        explanation = f"{explanation} Reason: {details}"

    return UnderpaymentFinding(
        finding_id=_stable_finding_id(result, line),
        finding_type=UnderpaymentFindingType.INSUFFICIENT_EVIDENCE,
        evidence_confidence=EvidenceConfidence.INSUFFICIENT,
        analysis_id=result.analysis_id,
        analysis_version=result.analysis_version,
        source_snapshot_hash=result.source_snapshot_hash,
        line_number=line.line_number,
        currency=line.currency,
        explanation=explanation,
        evidence_references=references,
        requires_human_review=True,
    )


# ---------------------------------------------------------------------
# Public builder
# ---------------------------------------------------------------------

def build_findings(
    detection_result: UnderpaymentDetectionResult,
) -> tuple[UnderpaymentFinding, ...]:
    """
    Convert deterministic A03 detection results into structured findings.

    Mapping:
    - POTENTIAL_UNDERPAYMENT -> POTENTIAL_UNDERPAYMENT finding
    - INSUFFICIENT_EVIDENCE -> INSUFFICIENT_EVIDENCE finding
    - NO_UNDERPAYMENT_DETECTED -> No finding

    Financial amounts are copied from detection results.
    No calculations or benchmark resolution occur here.
    """

    _validate_detection_result(detection_result)

    findings: list[UnderpaymentFinding] = []

    for line in detection_result.line_results:

        if line.status == DetectionStatus.POTENTIAL_UNDERPAYMENT:
            finding = _build_potential_underpayment_finding(
                detection_result,
                line,
            )

            findings.append(finding)

        elif line.status == DetectionStatus.INSUFFICIENT_EVIDENCE:
            finding = _build_insufficient_evidence_finding(
                detection_result,
                line,
            )

            findings.append(finding)

        elif line.status == DetectionStatus.NO_UNDERPAYMENT_DETECTED:
            # No finding is created for a successfully assessed line
            # where no potential underpayment was detected.
            continue

        else:
            raise ValueError(
                f"Unsupported detection status: {line.status}"
            )

    return tuple(findings)
