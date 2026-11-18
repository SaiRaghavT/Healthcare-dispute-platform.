
"""
A03 - Underpayment Detection Engine

Responsibilities:
- Perform deterministic Decimal-based calculations.
- Require a unique verified contractual benchmark from the benchmark resolver.
- Require validated A02 remittance evidence.
- Require service-line evidence linked to a validated adjudication.
- Check benchmark applicability against service-line context.
- Report missing or unassessed claim lines.
- Preserve A02 analysis provenance.

Important:
The evidence validator verifies transaction-level remittance evidence.
It does not independently verify service-line allowed amounts.

A trusted upstream adapter must extract and normalize the service-line
allowed amount from the underlying accepted adjudication evidence before
creating VerifiedServiceLinePaymentEvidence.

Never populate service-line amounts from claim-level A02 totals or
transaction-level payment amounts.

This version supports only expected_amount_basis="PER_SERVICE_LINE".
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Iterable, Optional
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    canonicalize_snapshot,
)

from .evidence_validator import EvidenceValidationResult
from .benchmark_resolver import BenchmarkResolutionResult


# ---------------------------------------------------------------------
# Statuses
# ---------------------------------------------------------------------


class DetectionStatus(str, Enum):
    POTENTIAL_UNDERPAYMENT = "POTENTIAL_UNDERPAYMENT"
    NO_UNDERPAYMENT_DETECTED = "NO_UNDERPAYMENT_DETECTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    PARTIAL_ASSESSMENT = "PARTIAL_ASSESSMENT"


# ---------------------------------------------------------------------
# Normalized service-line evidence
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class VerifiedServiceLinePaymentEvidence:
    """
    Normalized service-line payment evidence.

    Only a trusted upstream adapter should construct this object.

    The adapter must:
    1. Receive the accepted adjudication from EvidenceValidationResult.
    2. Extract the corresponding service-line evidence from its raw
       adjudication evidence payload.
    3. Confirm the service line belongs to the same adjudication.
    4. Extract the actual allowed amount from the correct monetary field.
    5. Preserve the source adjudication ID.

    The engine cross-checks the adjudication ID against the validated
    EvidenceValidationResult.

    This dataclass is an application-level contract, not a security
    boundary against arbitrary code constructing objects.
    """

    evidence_id: str
    adjudication_id: str

    line_number: int
    service_code: str
    currency: str

    actual_allowed_amount: Decimal
    actual_paid_amount: Optional[Decimal] = None

    service_date: Optional[date] = None
    modifiers: tuple[str, ...] = ()

    payer_identifier: Optional[str] = None
    provider_identifier: Optional[str] = None

    # These values must originate from the trusted evidence adapter.
    acceptance_status: str = "ACCEPTED"
    active_for_payment: bool = True
    correction_lineage_status: str = "VALIDATED"

    is_service_line_level: bool = True


# ---------------------------------------------------------------------
# Detection input
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class LineDetectionInput:
    """
    Inputs required to assess one A02 service line.

    benchmark_resolution must be the result returned by
    benchmark_resolver.resolve_benchmarks().

    The service-line context is repeated here so the engine can
    independently verify that the resolved benchmark applies.
    """

    line_number: int

    service_code: str
    payer_identifier: str
    service_date: date

    benchmark_resolution: BenchmarkResolutionResult

    payment_evidence: VerifiedServiceLinePaymentEvidence

    provider_identifier: Optional[str] = None
    modifiers: tuple[str, ...] = ()


# ---------------------------------------------------------------------
# Output contracts
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class LineDetectionResult:
    line_number: int
    status: DetectionStatus

    currency: Optional[str] = None

    expected_allowed_amount: Optional[Decimal] = None
    actual_allowed_amount: Optional[Decimal] = None
    actual_paid_amount: Optional[Decimal] = None

    potential_underpayment_amount: Optional[Decimal] = None

    benchmark_id: Optional[UUID] = None
    benchmark_version: Optional[int] = None

    evidence_id: Optional[str] = None
    adjudication_id: Optional[str] = None

    explanation: str = ""
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnderpaymentDetectionResult:
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str

    status: DetectionStatus
    line_results: tuple[LineDetectionResult, ...]

    total_potential_underpayment: Decimal
    currency: Optional[str]

    lines_assessed: int
    lines_with_potential_underpayment: int
    lines_without_underpayment: int
    lines_with_insufficient_evidence: int

    limitations: tuple[str, ...] = field(default_factory=tuple)

    federal_idr_eligibility_assessed: bool = False


# ---------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------


def _get_value(
    obj: Any,
    field_name: str,
    default: Any = None,
) -> Any:
    """Read a value from a dictionary, Pydantic model, or object."""

    if isinstance(obj, dict):
        return obj.get(field_name, default)

    return getattr(obj, field_name, default)


def _normalize_text(value: Any) -> Optional[str]:
    if value is None:
        return None

    if isinstance(value, Enum):
        value = value.value

    normalized = str(value).strip().upper()

    return normalized or None


def _normalize_identifier(value: Any) -> Optional[str]:
    if value is None:
        return None

    normalized = str(value).strip()

    return normalized.casefold() if normalized else None


def _is_date_only(value: Any) -> bool:
    """Return True for a date value, excluding datetime subclasses."""

    return isinstance(value, date) and not isinstance(value, datetime)


def _normalize_modifiers(value: Any) -> tuple[str, ...]:
    """
    Normalize service-line modifiers into a deduplicated, sorted tuple.

    Rejects non-collection inputs (including str, bytes, Mapping), non-string
    elements, and blank or whitespace-only modifier strings.
    """
    if value is None:
        return ()

    if isinstance(value, (str, bytes, Mapping)):
        raise ValueError("Modifiers must be a collection of strings, not a string, bytes, or mapping.")

    if not isinstance(value, Collection):
        raise ValueError("Modifiers must be a collection of strings.")

    normalized: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Every modifier must be a non-empty string.")
        normalized.add(item.strip().upper())

    return tuple(sorted(normalized))


def _to_decimal(value: Any, field_name: str) -> Decimal:
    """
    Convert supported financial values to Decimal.

    Float and boolean inputs are rejected.
    """

    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(
            f"{field_name} must be Decimal, integer, or decimal string. "
            "Float values are not accepted."
        )

    if isinstance(value, Decimal):
        result = value

    elif isinstance(value, (int, str)):
        try:
            result = Decimal(value)
        except (InvalidOperation, ValueError):
            raise ValueError(f"{field_name} is not a valid decimal.")

    else:
        raise ValueError(
            f"{field_name} has an unsupported numeric type."
        )

    if not result.is_finite():
        raise ValueError(f"{field_name} must be finite.")

    return result


# ---------------------------------------------------------------------
# A02 snapshot validation
# ---------------------------------------------------------------------


def _validate_analysis_snapshot(snapshot: Any) -> tuple:
    """
    Validate minimum A02 provenance and line information.

    A02AnalysisSnapshot is the expected schema object, but a compatible
    dictionary is also supported.
    """

    analysis_id = _get_value(snapshot, "analysis_id")
    analysis_version = _get_value(snapshot, "analysis_version")
    analysis_status = _get_value(snapshot, "analysis_status")
    snapshot_hash = _get_value(snapshot, "source_snapshot_hash")
    currency = _get_value(snapshot, "currency")

    if not analysis_id:
        raise ValueError("A02 analysis_id is missing.")

    try:
        analysis_id = UUID(str(analysis_id))
    except (ValueError, TypeError):
        raise ValueError("A02 analysis_id is not a valid UUID.")

    if (
        isinstance(analysis_version, bool)
        or not isinstance(analysis_version, int)
        or analysis_version < 1
    ):
        raise ValueError("A02 analysis_version is invalid.")

    if _normalize_text(analysis_status) != "COMPLETED":
        raise ValueError("A02 analysis must have COMPLETED status.")

    if (
        not isinstance(snapshot_hash, str)
        or len(snapshot_hash) != 64
    ):
        raise ValueError("A02 source_snapshot_hash is invalid.")

    try:
        int(snapshot_hash, 16)
    except ValueError:
        raise ValueError("A02 source_snapshot_hash is not hexadecimal.")

    if not currency:
        raise ValueError("A02 analysis currency is missing.")

    lines = _get_value(snapshot, "lines", [])

    if not isinstance(lines, (list, tuple)):
        raise ValueError("A02 lines must be a list or tuple.")

    line_numbers = set()

    for line in lines:
        line_number = _get_value(line, "line_number")

        if (
            isinstance(line_number, bool)
            or not isinstance(line_number, int)
            or line_number < 1
        ):
            raise ValueError("A02 contains an invalid line number.")

        if line_number in line_numbers:
            raise ValueError(
                f"A02 contains duplicate line number {line_number}."
            )

        line_numbers.add(line_number)

        line_analysis_id = _get_value(line, "analysis_id")

        if (
            line_analysis_id
            and str(line_analysis_id) != str(analysis_id)
        ):
            raise ValueError(
                f"Line {line_number} belongs to a different A02 analysis."
            )

    # Bind each analyzed line to the immutable A02 source snapshot.
    source_snapshot = _get_value(snapshot, "source_snapshot")
    if not isinstance(source_snapshot, dict):
        raise ValueError("A02 source_snapshot is missing or invalid.")

    canonical_snapshot = _get_value(snapshot, "source_snapshot_canonical")
    if not isinstance(canonical_snapshot, str) or not canonical_snapshot:
        raise ValueError("A02 canonical source snapshot is missing or invalid.")

    try:
        normalized_snapshot, expected_canonical, calculated_hash = (
            canonicalize_snapshot(source_snapshot)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "A02 source snapshot cannot be canonicalized."
        ) from exc

    if normalized_snapshot != source_snapshot:
        raise ValueError(
            "A02 source_snapshot is not in its canonical normalized form."
        )

    if canonical_snapshot != expected_canonical:
        raise ValueError(
            "A02 canonical source snapshot does not represent source_snapshot."
        )

    if calculated_hash.lower() != snapshot_hash.lower():
        raise ValueError(
            "A02 source_snapshot_hash does not match its canonical content."
        )

    source_lines = source_snapshot.get("lines")
    if not isinstance(source_lines, list):
        raise ValueError("A02 source_snapshot lines are missing or invalid.")

    source_line_by_number = {}
    for source_line in source_lines:
        if not isinstance(source_line, dict):
            raise ValueError("An A02 source line is not a dictionary.")

        source_line_number = source_line.get("line_number")
        if (
            isinstance(source_line_number, bool)
            or not isinstance(source_line_number, int)
            or source_line_number < 1
        ):
            raise ValueError("A02 source snapshot contains an invalid line number.")

        if source_line_number in source_line_by_number:
            raise ValueError(
                f"A02 source snapshot contains duplicate line number {source_line_number}."
            )

        source_line_by_number[source_line_number] = source_line

    if set(source_line_by_number) != line_numbers:
        raise ValueError(
            "A02 analyzed lines do not exactly match the lines in its source snapshot."
        )

    claim = source_snapshot.get("claim")
    if not isinstance(claim, dict):
        raise ValueError("A02 source snapshot claim context is missing or invalid.")

    source_type = _normalize_text(source_snapshot.get("source_type"))
    if source_type in {"STAGED_INTAKE", "CANONICAL_CLAIM"}:
        source_payer_identifier = claim.get("payer_organization_id")
    elif source_type == "CANONICAL_DISPUTE":
        source_payer_identifier = claim.get("opposing_organization_id")
    else:
        raise ValueError("A02 source snapshot has an unsupported source_type.")

    if not source_payer_identifier:
        raise ValueError(
            "A02 source snapshot does not contain a payer organization identifier."
        )

    return (
        analysis_id,
        analysis_version,
        snapshot_hash.lower(),
        _normalize_text(currency),
        line_numbers,
        source_line_by_number,
        str(source_payer_identifier),
    )


def _validate_line_input_against_source_snapshot(
    line_input: LineDetectionInput,
    *,
    source_line: dict[str, Any],
    source_payer_identifier: str,
    analysis_currency: str,
) -> None:
    """
    Ensure caller-supplied service context belongs to this exact A02 line.

    A02 retains service_code and service_date per source line, and payer
    organization at claim level. It does not retain provider identifiers
    or service-line modifiers, so those matching modes are rejected.
    """
    source_service_code = _normalize_text(source_line.get("service_code"))
    if not source_service_code:
        raise ValueError(
            f"A02 source line {line_input.line_number} has no service code."
        )

    if _normalize_text(line_input.service_code) != source_service_code:
        raise ValueError(
            f"Line {line_input.line_number} service code does not match "
            "the immutable A02 source snapshot."
        )

    source_service_date = source_line.get("service_date")
    if isinstance(source_service_date, str):
        try:
            source_service_date = date.fromisoformat(source_service_date)
        except ValueError:
            raise ValueError(
                f"A02 source line {line_input.line_number} has an invalid service date."
            )

    if not _is_date_only(source_service_date):
        raise ValueError(
            f"A02 source line {line_input.line_number} does not contain "
            "a valid service date."
        )

    if not _is_date_only(line_input.service_date):
        raise ValueError("Detection service_date must be a date, not datetime.")

    if line_input.service_date != source_service_date:
        raise ValueError(
            f"Line {line_input.line_number} service date does not match "
            "the immutable A02 source snapshot."
        )

    if (
        _normalize_identifier(line_input.payer_identifier)
        != _normalize_identifier(source_payer_identifier)
    ):
        raise ValueError(
            f"Line {line_input.line_number} payer identifier does not match "
            "the payer recorded in the A02 source snapshot."
        )

    # A02 source snapshots do not preserve provider identifiers or
    # service-line modifiers. Provider-specific and modifier-specific
    # assessments cannot be verified against the source snapshot.
    if line_input.provider_identifier is not None:
        raise ValueError(
            "A02 source snapshot does not retain provider identifiers; "
            "provider-specific assessment is not supported for this snapshot."
        )

    if _normalize_modifiers(line_input.modifiers):
        raise ValueError(
            "A02 source snapshot does not retain service-line modifiers; "
            "modifier-specific assessment is not supported for this snapshot."
        )

    source_line_currency = _normalize_text(source_line.get("currency"))
    if source_line_currency is None:
        raise ValueError(
            f"A02 source line {line_input.line_number} has no currency."
        )

    if source_line_currency != _normalize_text(analysis_currency):
        raise ValueError(
            f"Line {line_input.line_number} currency conflicts with A02 analysis currency."
        )


# ---------------------------------------------------------------------
# Validated evidence checks
# ---------------------------------------------------------------------


def _get_validated_adjudication_ids(
    evidence_validation: EvidenceValidationResult,
    *,
    analysis_id: UUID,
    analysis_version: int,
    source_snapshot_hash: str,
) -> set[str]:
    """
    Extract adjudication IDs from the evidence validator's accepted list.

    REMITTANCE_VERIFIED only establishes transaction-level validation.
    Service-line validation is still required separately.
    """

    if not isinstance(
        evidence_validation,
        EvidenceValidationResult,
    ):
        raise ValueError(
            "A valid EvidenceValidationResult is required."
        )

    if (
        evidence_validation.status != "REMITTANCE_VERIFIED"
        or evidence_validation.is_reliable is not True
    ):
        raise ValueError(
            "A02 remittance evidence has not passed validation."
        )

    try:
        evidence_analysis_id = UUID(str(evidence_validation.analysis_id))
    except (ValueError, TypeError):
        evidence_analysis_id = None

    if (
        evidence_analysis_id != analysis_id
        or evidence_validation.analysis_version != analysis_version
        or _normalize_text(evidence_validation.source_snapshot_hash)
        != _normalize_text(source_snapshot_hash)
    ):
        raise ValueError(
            "Evidence validation provenance does not match the supplied "
            "A02 analysis ID, version, and source snapshot hash."
        )

    accepted_ids = set()

    for item in evidence_validation.accepted_adjudications:

        if not isinstance(item, dict):
            raise ValueError(
                "Accepted adjudication has an invalid structure."
            )

        adjudication = item.get("adjudication")

        if not isinstance(adjudication, dict):
            raise ValueError(
                "Accepted adjudication details are missing."
            )

        adjudication_id = adjudication.get("adjudication_id")

        if not adjudication_id:
            raise ValueError(
                "Validated adjudication ID is missing."
            )

        if adjudication.get("active_for_payment") is not True:
            raise ValueError(
                "An accepted adjudication is not active for payment."
            )

        matching = item.get("matching", {})

        if not isinstance(matching, dict):
            raise ValueError(
                "Adjudication matching information is invalid."
            )

        if _normalize_text(matching.get("status")) != "MATCHED":
            raise ValueError(
                "Adjudication does not have MATCHED status."
            )

        if _normalize_text(
            matching.get("acceptance_status")
        ) != "ACCEPTED":
            raise ValueError(
                "Adjudication does not have ACCEPTED status."
            )

        lineage = adjudication.get("lineage_validation", {})

        if not isinstance(lineage, dict):
            raise ValueError(
                "Adjudication correction lineage is missing."
            )

        if _normalize_text(lineage.get("status")) != "VALIDATED":
            raise ValueError(
                "Adjudication correction lineage is not validated."
            )

        accepted_ids.add(str(adjudication_id))

    if not accepted_ids:
        raise ValueError(
            "No accepted active adjudications are available."
        )

    return accepted_ids


# ---------------------------------------------------------------------
# Benchmark validation
# ---------------------------------------------------------------------


def _validate_benchmark_resolution(
    resolution: BenchmarkResolutionResult,
    *,
    service_code: str,
    payer_identifier: str,
    provider_identifier: Optional[str],
    service_date: date,
    modifiers: tuple[str, ...],
    currency: str,
) -> tuple:
    """
    Validate the benchmark resolver result and independently recheck
    the selected benchmark against the supplied line context.
    """

    if not isinstance(resolution, BenchmarkResolutionResult):
        raise ValueError(
            "A BenchmarkResolutionResult is required."
        )

    if not resolution.has_verified_benchmark:
        raise ValueError(
            "No unique verified contractual benchmark was resolved."
        )

    benchmark = resolution.benchmark

    if benchmark is None:
        raise ValueError("Resolved benchmark is missing.")

    source_type = _normalize_text(
        _get_value(benchmark, "source_type")
    )

    allowed_sources = {
        "PAYER_CONTRACT",
        "PROVIDER_CONTRACT",
        "CONTRACT_AMENDMENT",
        "OTHER_VERIFIED_CONTRACT",
    }

    if source_type not in allowed_sources:
        raise ValueError(
            "Benchmark is not from an approved contractual source."
        )

    if _normalize_text(
        _get_value(benchmark, "verification_status")
    ) != "VERIFIED":
        raise ValueError("Benchmark is not verified.")

    benchmark_service_code = _normalize_text(
        _get_value(benchmark, "service_code")
    )

    if benchmark_service_code != _normalize_text(service_code):
        raise ValueError(
            "Benchmark service code does not match the service line."
        )

    benchmark_payer = _normalize_identifier(
        _get_value(benchmark, "payer_identifier")
    )

    if benchmark_payer != _normalize_identifier(payer_identifier):
        raise ValueError(
            "Benchmark payer does not match the service line."
        )

    benchmark_provider = _normalize_identifier(
        _get_value(benchmark, "provider_identifier")
    )

    if benchmark_provider is not None:
        raise ValueError(
            "Provider-specific benchmarks cannot be assessed because provider "
            "identity is not preserved in the A02 source snapshot."
        )

    if _normalize_identifier(provider_identifier) is not None:
        raise ValueError(
            "Caller-supplied provider identifiers cannot be verified against "
            "the A02 source snapshot."
        )

    benchmark_modifiers = _normalize_modifiers(
        _get_value(benchmark, "modifiers", ())
    )

    if benchmark_modifiers != _normalize_modifiers(modifiers):
        raise ValueError(
            "Benchmark modifiers do not match the service line."
        )

    effective_from = _get_value(benchmark, "effective_from")
    effective_to = _get_value(benchmark, "effective_to")

    if not _is_date_only(effective_from):
        raise ValueError("Benchmark effective_from must be a date, not datetime.")

    if service_date < effective_from:
        raise ValueError(
            "Benchmark was not effective on the service date."
        )

    if effective_to is not None:
        if not _is_date_only(effective_to):
            raise ValueError("Benchmark effective_to must be a date, not datetime.")

        if service_date > effective_to:
            raise ValueError(
                "Benchmark expired before the service date."
            )

    benchmark_currency = _normalize_text(
        _get_value(benchmark, "currency")
    )

    if benchmark_currency != currency:
        raise ValueError(
            "Benchmark currency does not match A02 currency."
        )

    benchmark_id = _get_value(benchmark, "benchmark_id")

    try:
        benchmark_id = UUID(str(benchmark_id))
    except (ValueError, TypeError):
        raise ValueError("Benchmark ID is invalid.")

    benchmark_version = _get_value(
        benchmark,
        "benchmark_version",
    )

    if (
        isinstance(benchmark_version, bool)
        or not isinstance(benchmark_version, int)
        or benchmark_version < 1
    ):
        raise ValueError("Benchmark version is invalid.")

    expected_amount_basis = _normalize_text(
        _get_value(benchmark, "expected_amount_basis")
    )

    # This engine compares one benchmark amount with one complete service-line
    # allowed amount. Unit-based, percentage-based, per-day, and claim-level
    # benchmarks require additional quantity/rate logic and are not supported
    # by this version. Reject them instead of silently comparing unlike bases.
    if expected_amount_basis != "PER_SERVICE_LINE":
        raise ValueError(
            "Unsupported expected_amount_basis. A03 currently supports only "
            "PER_SERVICE_LINE benchmarks."
        )

    expected_amount = _to_decimal(
        _get_value(benchmark, "expected_allowed_amount"),
        "expected_allowed_amount",
    )

    if expected_amount < Decimal("0"):
        raise ValueError(
            "Expected allowed amount cannot be negative."
        )

    return (
        benchmark_id,
        benchmark_version,
        expected_amount,
    )


# ---------------------------------------------------------------------
# Service-line payment evidence validation
# ---------------------------------------------------------------------


def _validate_payment_evidence(
    evidence: VerifiedServiceLinePaymentEvidence,
    *,
    expected_line_number: int,
    expected_service_code: str,
    expected_currency: str,
    expected_payer_identifier: str,
    expected_provider_identifier: Optional[str],
    expected_service_date: date,
    expected_modifiers: tuple[str, ...],
    accepted_adjudication_ids: set[str],
) -> tuple:
    """
    Validate normalized service-line evidence and link it to an
    adjudication already accepted by evidence_validator.py.
    """

    if not isinstance(
        evidence,
        VerifiedServiceLinePaymentEvidence,
    ):
        raise ValueError(
            "VerifiedServiceLinePaymentEvidence is required."
        )

    if evidence.line_number != expected_line_number:
        raise ValueError(
            "Payment evidence line number does not match."
        )

    if evidence.is_service_line_level is not True:
        raise ValueError(
            "Evidence is not service-line-level evidence."
        )

    if not evidence.evidence_id:
        raise ValueError("Evidence ID is missing.")

    if not evidence.adjudication_id:
        raise ValueError("Adjudication ID is missing.")

    if str(evidence.adjudication_id) not in accepted_adjudication_ids:
        raise ValueError(
            "Service-line evidence is not linked to an adjudication "
            "accepted by the A02 evidence validator."
        )

    if _normalize_text(
        evidence.acceptance_status
    ) != "ACCEPTED":
        raise ValueError("Remittance evidence is not accepted.")

    if evidence.active_for_payment is not True:
        raise ValueError(
            "Remittance adjudication is not active for payment."
        )

    if _normalize_text(
        evidence.correction_lineage_status
    ) != "VALIDATED":
        raise ValueError(
            "Correction lineage is not validated."
        )

    if _normalize_text(
        evidence.service_code
    ) != _normalize_text(expected_service_code):
        raise ValueError(
            "Payment evidence service code does not match."
        )

    if _normalize_text(
        evidence.currency
    ) != expected_currency:
        raise ValueError(
            "Payment evidence currency does not match A02."
        )

    # Bind the service-line payment evidence to the exact service context.
    # Missing context is rejected rather than silently treated as a match.
    if not evidence.payer_identifier:
        raise ValueError("Payment evidence payer identifier is missing.")

    if _normalize_identifier(evidence.payer_identifier) != (
        _normalize_identifier(expected_payer_identifier)
    ):
        raise ValueError(
            "Payment evidence payer does not match the service line."
        )

    evidence_provider = _normalize_identifier(
        evidence.provider_identifier
    )
    expected_provider = _normalize_identifier(
        expected_provider_identifier
    )
    if expected_provider is not None or evidence_provider is not None:
        if expected_provider is not None and expected_provider == evidence_provider:
            raise ValueError(
                "Payment evidence provider cannot be verified from the A02 source snapshot; "
                "matching caller-supplied provider identifiers is not treated as proof."
            )
        raise ValueError(
            "Payment evidence provider does not match the service line; "
            "provider identity is not preserved in the A02 source snapshot."
        )

    if not _is_date_only(evidence.service_date):
        raise ValueError(
            "Payment evidence service_date must be a date, not datetime."
        )

    if evidence.service_date != expected_service_date:
        raise ValueError(
            "Payment evidence service date does not match the service line."
        )

    if _normalize_modifiers(evidence.modifiers) != _normalize_modifiers(expected_modifiers):
        raise ValueError(
            "Payment evidence modifiers do not match the service line."
        )

    actual_allowed = _to_decimal(
        evidence.actual_allowed_amount,
        "actual_allowed_amount",
    )

    if actual_allowed < Decimal("0"):
        raise ValueError(
            "Actual allowed amount cannot be negative."
        )

    actual_paid = None

    if evidence.actual_paid_amount is not None:
        actual_paid = _to_decimal(
            evidence.actual_paid_amount,
            "actual_paid_amount",
        )

        if actual_paid < Decimal("0"):
            raise ValueError(
                "Actual paid amount cannot be negative."
            )

    return actual_allowed, actual_paid


# ---------------------------------------------------------------------
# Detection engine
# ---------------------------------------------------------------------


class UnderpaymentDetectionEngine:
    """
    Deterministic A03 calculation engine.

    Does not:
    - Parse raw 835 files.
    - Decide whether evidence should be accepted.
    - Resolve contractual benchmarks.
    - Calculate A02 financial totals.
    - Determine Federal IDR eligibility.
    - Use an LLM for financial calculations.
    """

    def __init__(
        self,
        *,
        minimum_underpayment_amount: Decimal = Decimal("0.00"),
    ) -> None:

        self.minimum_underpayment_amount = _to_decimal(
            minimum_underpayment_amount,
            "minimum_underpayment_amount",
        )

        if self.minimum_underpayment_amount < Decimal("0"):
            raise ValueError(
                "Minimum underpayment amount cannot be negative."
            )

    # -----------------------------------------------------------------
    # Single-line detection
    # -----------------------------------------------------------------

    def detect_line(
        self,
        *,
        line_input: LineDetectionInput,
        analysis_currency: str,
        accepted_adjudication_ids: set[str],
    ) -> LineDetectionResult:
        """Assess one service line."""

        line_number = line_input.line_number

        try:
            if not _is_date_only(line_input.service_date):
                raise ValueError(
                    "Service date must be a date, not datetime."
                )

            if not line_input.service_code:
                raise ValueError("Service code is missing.")

            if not line_input.payer_identifier:
                raise ValueError("Payer identifier is missing.")

            if line_input.provider_identifier is not None:
                raise ValueError(
                    "A02 source snapshot does not retain provider identifiers; "
                    "provider-specific assessment is not supported for this snapshot."
                )

            normalized_modifiers = _normalize_modifiers(
                line_input.modifiers
            )

            if normalized_modifiers:
                raise ValueError(
                    "A02 source snapshot does not retain service-line modifiers; "
                    "modifier-specific assessment is not supported for this snapshot."
                )

            benchmark_id, benchmark_version, expected_allowed = (
                _validate_benchmark_resolution(
                    line_input.benchmark_resolution,
                    service_code=line_input.service_code,
                    payer_identifier=line_input.payer_identifier,
                    provider_identifier=line_input.provider_identifier,
                    service_date=line_input.service_date,
                    modifiers=normalized_modifiers,
                    currency=analysis_currency,
                )
            )

            actual_allowed, actual_paid = _validate_payment_evidence(
                line_input.payment_evidence,
                expected_line_number=line_number,
                expected_service_code=line_input.service_code,
                expected_currency=analysis_currency,
                expected_payer_identifier=line_input.payer_identifier,
                expected_provider_identifier=line_input.provider_identifier,
                expected_service_date=line_input.service_date,
                expected_modifiers=normalized_modifiers,
                accepted_adjudication_ids=accepted_adjudication_ids,
            )

            difference = expected_allowed - actual_allowed

            if difference <= self.minimum_underpayment_amount:
                return LineDetectionResult(
                    line_number=line_number,
                    status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
                    currency=analysis_currency,
                    expected_allowed_amount=expected_allowed,
                    actual_allowed_amount=actual_allowed,
                    actual_paid_amount=actual_paid,
                    potential_underpayment_amount=Decimal("0"),
                    benchmark_id=benchmark_id,
                    benchmark_version=benchmark_version,
                    evidence_id=line_input.payment_evidence.evidence_id,
                    adjudication_id=(
                        line_input.payment_evidence.adjudication_id
                    ),
                    explanation=(
                        "The verified actual allowed amount does not fall "
                        "below the contractual expected allowed amount by "
                        "more than the configured threshold."
                    ),
                )

            return LineDetectionResult(
                line_number=line_number,
                status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
                currency=analysis_currency,
                expected_allowed_amount=expected_allowed,
                actual_allowed_amount=actual_allowed,
                actual_paid_amount=actual_paid,
                potential_underpayment_amount=difference,
                benchmark_id=benchmark_id,
                benchmark_version=benchmark_version,
                evidence_id=line_input.payment_evidence.evidence_id,
                adjudication_id=(
                    line_input.payment_evidence.adjudication_id
                ),
                explanation=(
                    "The verified actual allowed amount is lower than "
                    "the verified contractual expected allowed amount. "
                    "The difference is flagged for human review."
                ),
                limitations=(
                    "This is a potential underpayment, not a final "
                    "adjudication or legal conclusion.",
                ),
            )

        except (ValueError, TypeError, InvalidOperation) as exc:
            return LineDetectionResult(
                line_number=line_number,
                status=DetectionStatus.INSUFFICIENT_EVIDENCE,
                explanation=str(exc),
                limitations=(
                    "No underpayment amount was calculated because "
                    "required benchmark or payment evidence failed "
                    "validation.",
                ),
            )

    # -----------------------------------------------------------------
    # Claim-level detection
    # -----------------------------------------------------------------

    def detect(
        self,
        *,
        analysis_snapshot: Any,
        evidence_validation: EvidenceValidationResult,
        line_inputs: Iterable[LineDetectionInput],
    ) -> UnderpaymentDetectionResult:
        """
        Assess every A02 service line.

        Missing line inputs are explicitly recorded as insufficient
        evidence. The engine never silently ignores an unassessed line.
        """

        (
            analysis_id,
            analysis_version,
            snapshot_hash,
            analysis_currency,
            a02_line_numbers,
            source_line_by_number,
            source_payer_identifier,
        ) = _validate_analysis_snapshot(analysis_snapshot)

        accepted_adjudication_ids = _get_validated_adjudication_ids(
            evidence_validation,
            analysis_id=analysis_id,
            analysis_version=analysis_version,
            source_snapshot_hash=snapshot_hash,
        )

        inputs = list(line_inputs)

        input_by_line: dict[int, LineDetectionInput] = {}
        line_input_errors: dict[int, str] = {}

        for item in inputs:

            if not isinstance(item, LineDetectionInput):
                raise ValueError(
                    "Every input must be a LineDetectionInput."
                )

            if (
                isinstance(item.line_number, bool)
                or not isinstance(item.line_number, int)
                or item.line_number < 1
            ):
                raise ValueError("Invalid detection line number.")

            if item.line_number not in a02_line_numbers:
                raise ValueError(
                    f"Line {item.line_number} does not exist in A02."
                )

            if (
                item.line_number in input_by_line
                or item.line_number in line_input_errors
            ):
                raise ValueError(
                    f"Duplicate detection input for line "
                    f"{item.line_number}."
                )

            try:
                _validate_line_input_against_source_snapshot(
                    item,
                    source_line=source_line_by_number[item.line_number],
                    source_payer_identifier=source_payer_identifier,
                    analysis_currency=analysis_currency,
                )
            except (ValueError, TypeError) as exc:
                line_input_errors[item.line_number] = str(exc)
                continue

            input_by_line[item.line_number] = item

        results = []

        # Assess every A02 line, including lines with input errors or without supplied evidence.
        for line_number in sorted(a02_line_numbers):

            if line_number in line_input_errors:
                results.append(
                    LineDetectionResult(
                        line_number=line_number,
                        status=DetectionStatus.INSUFFICIENT_EVIDENCE,
                        explanation=line_input_errors[line_number],
                        limitations=(
                            "Service-line input failed validation against "
                            "the immutable A02 source snapshot.",
                        ),
                    )
                )
                continue

            item = input_by_line.get(line_number)

            if item is None:
                results.append(
                    LineDetectionResult(
                        line_number=line_number,
                        status=DetectionStatus.INSUFFICIENT_EVIDENCE,
                        explanation=(
                            "No benchmark and verified service-line "
                            "payment evidence were supplied for this "
                            "A02 line."
                        ),
                        limitations=(
                            "This service line was not assessed.",
                        ),
                    )
                )

                continue

            results.append(
                self.detect_line(
                    line_input=item,
                    analysis_currency=analysis_currency,
                    accepted_adjudication_ids=(
                        accepted_adjudication_ids
                    ),
                )
            )

        underpayment_results = [
            result
            for result in results
            if result.status
            == DetectionStatus.POTENTIAL_UNDERPAYMENT
        ]

        no_underpayment_results = [
            result
            for result in results
            if result.status
            == DetectionStatus.NO_UNDERPAYMENT_DETECTED
        ]

        insufficient_results = [
            result
            for result in results
            if result.status
            == DetectionStatus.INSUFFICIENT_EVIDENCE
        ]

        total_underpayment = sum(
            (
                result.potential_underpayment_amount or Decimal("0")
                for result in underpayment_results
            ),
            Decimal("0"),
        )

        # Determine overall completeness.
        if insufficient_results and (
            underpayment_results or no_underpayment_results
        ):
            overall_status = DetectionStatus.PARTIAL_ASSESSMENT

        elif insufficient_results:
            overall_status = DetectionStatus.INSUFFICIENT_EVIDENCE

        elif underpayment_results:
            overall_status = DetectionStatus.POTENTIAL_UNDERPAYMENT

        else:
            overall_status = DetectionStatus.NO_UNDERPAYMENT_DETECTED

        limitations = list(evidence_validation.limitations)

        limitations.append(
            "A02 source snapshots do not preserve provider identifiers or "
            "service-line modifiers. Provider-specific and modifier-specific "
            "benchmark applicability cannot be established from this source."
        )

        if underpayment_results:
            limitations.append(
                "Potential underpayment amounts require human review."
            )

        if insufficient_results:
            limitations.append(
                "One or more A02 service lines could not be assessed."
            )

        limitations.append(
            "A03 does not determine Federal IDR eligibility. "
            "A05 owns Federal IDR eligibility assessment."
        )

        limitations.append(
            "Service-line amount extraction must be performed by a "
            "trusted adapter using the underlying accepted remittance "
            "evidence. Transaction-level validation alone is insufficient."
        )

        return UnderpaymentDetectionResult(
            analysis_id=analysis_id,
            analysis_version=analysis_version,
            source_snapshot_hash=snapshot_hash,
            status=overall_status,
            line_results=tuple(results),
            total_potential_underpayment=total_underpayment,
            currency=analysis_currency,
            # A line is assessed only when it passed the required evidence
            # and benchmark checks and received a substantive result. Lines
            # marked INSUFFICIENT_EVIDENCE are counted separately.
            lines_assessed=(
                len(underpayment_results) + len(no_underpayment_results)
            ),
            lines_with_potential_underpayment=len(underpayment_results),
            lines_without_underpayment=len(no_underpayment_results),
            lines_with_insufficient_evidence=len(insufficient_results),
            limitations=tuple(limitations),
            federal_idr_eligibility_assessed=False,
        )
