
"""
Resolve verified contractual benchmarks and non-contractual reference signals.

Responsibilities:
- Validate contractual benchmark candidates.
- Match benchmarks to payer, provider, service code, modifiers,
  service date, and currency.
- Accept only VERIFIED contractual benchmarks.
- Reject pending, rejected, expired, or inapplicable benchmarks.
- Prefer provider-specific contracts over payer-wide contracts.
- Detect ambiguous contractual matches instead of choosing arbitrarily.
- Resolve CMS PUF, peer average, and historical payment references
  separately from contractual benchmarks.

Important boundaries:
- Does not calculate underpayments.
- Does not modify benchmark records.
- Does not retrieve documents from storage.
- Does not independently verify source document hashes against files.
- Does not treat reference signals as contractual evidence.
- Does not assess Federal IDR eligibility.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import ValidationError

from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    BenchmarkSourceType,
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)


# ---------------------------------------------------------------------
# Result contract
# ---------------------------------------------------------------------

BenchmarkResolutionStatus = Literal[
    "MATCHED",
    "NO_MATCH",
    "AMBIGUOUS",
    "INVALID_INPUT",
]


@dataclass(frozen=True)
class BenchmarkResolutionResult:
    """
    Immutable result of benchmark resolution.

    benchmark:
        One applicable verified contractual benchmark.
        None when no unique benchmark is available.

    reference_signals:
        Applicable non-contractual reference signals.
        These must never be used as proof of contractual underpayment.

    limitations:
        Non-fatal warnings that downstream logic must preserve.

    errors:
        Invalid candidate or input details.
    """

    status: BenchmarkResolutionStatus

    benchmark: VerifiedContractBenchmark | None

    reference_signals: tuple[BenchmarkReferenceSignal, ...]

    rejected_benchmark_count: int

    rejected_reference_count: int

    limitations: tuple[str, ...]

    errors: tuple[str, ...]

    @property
    def has_verified_benchmark(self) -> bool:
        """Whether a unique verified contractual benchmark was resolved."""

        return (
            self.status == "MATCHED"
            and self.benchmark is not None
            and self.benchmark.verification_status
            == BenchmarkVerificationStatus.VERIFIED
        )

    @property
    def has_reference_signals(self) -> bool:
        """Whether contextual reference signals are available."""

        return bool(self.reference_signals)


# ---------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------


def _normalize_identifier(value: Any) -> str | None:
    """Normalize identifiers for safe, case-insensitive comparison."""

    if value is None:
        return None

    normalized = str(value).strip()

    return normalized.casefold() if normalized else None


def _normalize_service_code(value: Any) -> str | None:
    """Normalize service codes without removing meaningful characters."""

    if value is None:
        return None

    normalized = str(value).strip().upper()

    return normalized or None


def _normalize_currency(value: Any) -> str | None:
    """Normalize ISO-style currency codes."""

    if value is None:
        return None

    normalized = str(value).strip().upper()

    return normalized or None


def _normalize_modifiers(
    modifiers: Iterable[str] | None,
) -> tuple[str, ...]:
    """
    Normalize modifiers for exact matching.

    Supports general iterables (including generators, lists, tuples, and sets),
    while rejecting strings, bytes, mappings, and non-iterable inputs.
    Modifier order does not affect matching.
    Duplicate modifiers are removed.
    """

    if modifiers is None:
        return ()

    if isinstance(modifiers, (str, bytes, Mapping)):
        raise ValueError("Modifiers must be a collection of strings, not str, bytes, or mapping.")

    if not isinstance(modifiers, Iterable):
        raise ValueError("Modifiers must be an iterable collection of strings.")

    normalized: set[str] = set()
    for modifier in modifiers:
        if not isinstance(modifier, str) or not modifier.strip():
            raise ValueError("Every modifier must be a non-empty string.")
        normalized.add(modifier.strip().upper())

    return tuple(sorted(normalized))


def _is_valid_service_date(value: Any) -> bool:
    """Check that the supplied service date is a date, not a datetime."""

    return isinstance(value, date) and not hasattr(value, "hour")


# ---------------------------------------------------------------------
# Candidate parsing
# ---------------------------------------------------------------------


def _parse_contract_benchmark(
    candidate: Any,
) -> VerifiedContractBenchmark:
    """
    Validate a contractual benchmark candidate.

    Accepts:
    - VerifiedContractBenchmark
    - Dictionary compatible with VerifiedContractBenchmark
    """

    if isinstance(candidate, VerifiedContractBenchmark):
        return candidate

    if isinstance(candidate, dict):
        return VerifiedContractBenchmark.model_validate(candidate)

    raise TypeError(
        "Contract benchmark must be a dictionary or "
        "VerifiedContractBenchmark instance."
    )


def _parse_reference_signal(
    candidate: Any,
) -> BenchmarkReferenceSignal:
    """
    Validate a non-contractual reference signal candidate.

    Accepts:
    - BenchmarkReferenceSignal
    - Dictionary compatible with BenchmarkReferenceSignal
    """

    if isinstance(candidate, BenchmarkReferenceSignal):
        return candidate

    if isinstance(candidate, dict):
        return BenchmarkReferenceSignal.model_validate(candidate)

    raise TypeError(
        "Reference signal must be a dictionary or "
        "BenchmarkReferenceSignal instance."
    )


# ---------------------------------------------------------------------
# Contract benchmark matching
# ---------------------------------------------------------------------


def _benchmark_matches_request(
    benchmark: VerifiedContractBenchmark,
    *,
    payer_identifier: str,
    provider_identifier: str | None,
    service_code: str,
    modifiers: tuple[str, ...],
    service_date: date,
    currency: str,
) -> tuple[bool, str | None]:
    """
    Determine whether a contractual benchmark applies to a service.

    Returns:
        (True, None):
            Benchmark matches.

        (False, reason):
            Benchmark does not match.
    """

    # Only verified benchmarks can be used.
    # Excluded, pending, rejected, and expired records are not accepted.

    if (
        benchmark.verification_status
        != BenchmarkVerificationStatus.VERIFIED
    ):
        return False, "Benchmark is not VERIFIED."

    # Payer matching is mandatory.

    if (
        _normalize_identifier(benchmark.payer_identifier)
        != payer_identifier
    ):
        return False, "Payer identifier does not match."

    # Provider-specific benchmarks require an exact provider match.
    #
    # A benchmark without a provider identifier is treated as
    # payer-wide, subject to all other matching requirements.

    if benchmark.provider_identifier is not None:

        if provider_identifier is None:
            return False, (
                "Provider-specific benchmark cannot be used because "
                "the provider identifier is unavailable."
            )

        if (
            _normalize_identifier(benchmark.provider_identifier)
            != provider_identifier
        ):
            return False, "Provider identifier does not match."

    # Service code matching is mandatory.

    if (
        _normalize_service_code(benchmark.service_code)
        != service_code
    ):
        return False, "Service code does not match."

    # Modifiers must match exactly after normalization.

    benchmark_modifiers = _normalize_modifiers(
        benchmark.modifiers
    )

    if benchmark_modifiers != modifiers:
        return False, "Service modifiers do not match."

    # Service date must fall inside the inclusive effective period.

    if service_date < benchmark.effective_from:
        return False, "Service date precedes benchmark effective date."

    if (
        benchmark.effective_to is not None
        and service_date > benchmark.effective_to
    ):
        return False, "Service date follows benchmark expiration date."

    # Currency must match exactly.

    if (
        _normalize_currency(benchmark.currency)
        != currency
    ):
        return False, "Benchmark currency does not match."

    # Source type must be one of the supported contractual types.

    if benchmark.source_type not in {
        BenchmarkSourceType.PAYER_CONTRACT,
        BenchmarkSourceType.PROVIDER_CONTRACT,
        BenchmarkSourceType.CONTRACT_AMENDMENT,
        BenchmarkSourceType.OTHER_VERIFIED_CONTRACT,
    }:
        return False, "Benchmark source is not a supported contract type."

    return True, None


# ---------------------------------------------------------------------
# Reference signal matching
# ---------------------------------------------------------------------


def _reference_matches_request(
    signal: BenchmarkReferenceSignal,
    *,
    service_code: str,
    currency: str,
    service_date: date,
    geography: str | None,
) -> tuple[bool, str | None]:
    """
    Determine whether a non-contractual reference is relevant.

    Reference signals provide contextual comparisons only.

    They cannot establish contractual reimbursement obligations.
    """

    # The schema itself prevents reference signals from being marked
    # as authoritative contractual evidence.

    if signal.is_authoritative_contractual_evidence:
        return False, (
            "Reference signal incorrectly claims contractual authority."
        )

    # A reference without a service code is general contextual data.
    # A specified service code must match.

    reference_service_code = _normalize_service_code(
        signal.service_code
    )

    if (
        reference_service_code is not None
        and reference_service_code != service_code
    ):
        return False, "Reference service code does not match."

    # A specified currency must match.

    reference_currency = _normalize_currency(signal.currency)

    if (
        reference_currency is not None
        and reference_currency != currency
    ):
        return False, "Reference currency does not match."

    # If a reference specifies geography, it must match the requested
    # geography. If geography is unavailable, do not silently treat
    # geographically specific data as applicable.

    reference_geography = _normalize_identifier(signal.geography)

    if reference_geography is not None:

        if geography is None:
            return False, (
                "Geography-specific reference cannot be matched "
                "because request geography is unavailable."
            )

        if reference_geography != geography:
            return False, "Reference geography does not match."

    # Check the reference period when dates are provided.

    if (
        signal.reference_period_start is not None
        and service_date < signal.reference_period_start
    ):
        return False, "Service date precedes reference period."

    if (
        signal.reference_period_end is not None
        and service_date > signal.reference_period_end
    ):
        return False, "Service date follows reference period."

    return True, None


# ---------------------------------------------------------------------
# Public resolver
# ---------------------------------------------------------------------


def resolve_benchmarks(
    benchmarks: Iterable[
        VerifiedContractBenchmark | dict[str, Any]
    ],
    *,
    payer_identifier: str,
    provider_identifier: str | None,
    service_code: str,
    modifiers: Iterable[str] | None,
    service_date: date,
    currency: str,
    reference_signals: Iterable[
        BenchmarkReferenceSignal | dict[str, Any]
    ] | None = None,
    geography: str | None = None,
) -> BenchmarkResolutionResult:
    """
    Resolve one verified contractual benchmark and relevant references.

    Args:
        benchmarks:
            Candidate contractual benchmark records.

        payer_identifier:
            Payer identifier for the claim/service.

        provider_identifier:
            Provider identifier for the claim/service.
            Required when resolving provider-specific contracts.

        service_code:
            Service code being assessed.

        modifiers:
            Modifiers associated with the service line.

        service_date:
            Date on which the service was provided.

        currency:
            Currency of the A02 financial analysis.

        reference_signals:
            Optional CMS PUF, peer average, historical payment,
            or other non-contractual reference records.

        geography:
            Optional geography used to match geographically specific
            reference signals.

    Returns:
        BenchmarkResolutionResult.

    Resolution rules:
        1. Only VERIFIED contractual benchmarks are eligible.
        2. Payer must match.
        3. Provider-specific benchmarks require a provider match.
        4. Service code and modifiers must match.
        5. Service date must fall within the effective period.
        6. Currency must match.
        7. Provider-specific benchmarks take precedence over
           payer-wide benchmarks.
        8. Multiple equally specific applicable benchmarks produce
           AMBIGUOUS rather than an arbitrary selection.
        9. Reference signals are returned separately and never
           replace a contractual benchmark.

    Important:
        This function resolves supplied candidate records only.
        It does not query the database or retrieve source documents.
    """

    errors: list[str] = []
    limitations: list[str] = []

    matched_benchmarks: list[VerifiedContractBenchmark] = []
    matched_references: list[BenchmarkReferenceSignal] = []

    rejected_benchmark_count = 0
    rejected_reference_count = 0

    # -------------------------------------------------------------
    # Step 1: Validate request context.
    # -------------------------------------------------------------

    normalized_payer = _normalize_identifier(
        payer_identifier
    )

    normalized_provider = _normalize_identifier(
        provider_identifier
    )

    normalized_service_code = _normalize_service_code(
        service_code
    )

    normalized_currency = _normalize_currency(currency)

    if normalized_payer is None:
        errors.append("Payer identifier is required.")

    if normalized_service_code is None:
        errors.append("Service code is required.")

    if normalized_currency is None:
        errors.append("Currency is required.")

    if not _is_valid_service_date(service_date):
        errors.append(
            "Service date must be a datetime.date value, not a datetime."
        )

    try:
        normalized_modifiers = _normalize_modifiers(modifiers)

    except (TypeError, ValueError):
        normalized_modifiers = ()
        errors.append("Service modifiers are invalid.")

    normalized_geography = _normalize_identifier(geography)

    if errors:

        return BenchmarkResolutionResult(
            status="INVALID_INPUT",
            benchmark=None,
            reference_signals=(),
            rejected_benchmark_count=0,
            rejected_reference_count=0,
            limitations=(),
            errors=tuple(errors),
        )

    # Type narrowing after validation.
    assert normalized_payer is not None
    assert normalized_service_code is not None
    assert normalized_currency is not None

    # -------------------------------------------------------------
    # Step 2: Validate and filter contractual benchmarks.
    # -------------------------------------------------------------

    for candidate in benchmarks:

        try:
            benchmark = _parse_contract_benchmark(candidate)

        except (ValidationError, TypeError, ValueError) as exc:

            rejected_benchmark_count += 1

            errors.append(
                "A contractual benchmark candidate was rejected "
                f"because it is invalid: {exc}"
            )

            continue

        # Only VERIFIED records are eligible.
        #
        # Pending, rejected and expired records remain excluded.

        if (
            benchmark.verification_status
            != BenchmarkVerificationStatus.VERIFIED
        ):
            rejected_benchmark_count += 1
            continue

        matches, _reason = _benchmark_matches_request(
            benchmark,
            payer_identifier=normalized_payer,
            provider_identifier=normalized_provider,
            service_code=normalized_service_code,
            modifiers=normalized_modifiers,
            service_date=service_date,
            currency=normalized_currency,
        )

        if matches:
            matched_benchmarks.append(benchmark)

        else:
            rejected_benchmark_count += 1

    # -------------------------------------------------------------
    # Step 3: Resolve contractual benchmark specificity.
    # -------------------------------------------------------------

    selected_benchmark: VerifiedContractBenchmark | None = None

    if matched_benchmarks:

        provider_specific = [
            benchmark
            for benchmark in matched_benchmarks
            if benchmark.provider_identifier is not None
        ]

        payer_wide = [
            benchmark
            for benchmark in matched_benchmarks
            if benchmark.provider_identifier is None
        ]

        # Provider-specific benchmark takes precedence over
        # payer-wide benchmark.
        #
        # No arbitrary precedence is assumed between contract,
        # amendment, or other source types.

        preferred_candidates = (
            provider_specific
            if provider_specific
            else payer_wide
        )
        # Whole-line rates are comparable within the established provider
        # scope. Preserve the engine's diagnostic when none are comparable.
        comparable = [
            benchmark for benchmark in preferred_candidates
            if benchmark.expected_amount_basis.strip().upper() == "PER_SERVICE_LINE"
        ]
        preferred_candidates = comparable or preferred_candidates

        if len(preferred_candidates) == 1:

            selected_benchmark = preferred_candidates[0]

        else:

            benchmark_ids = sorted(
                {
                    (
                        str(benchmark.benchmark_id),
                        benchmark.benchmark_version,
                    )
                    for benchmark in preferred_candidates
                }
            )

            limitations.append(
                "Multiple equally applicable verified contractual "
                "benchmarks were found. Automatic selection was "
                "blocked because contract precedence is not defined."
            )

            errors.append(
                "Ambiguous contractual benchmark candidates: "
                + ", ".join(
                    f"{benchmark_id} (version {version})"
                    for benchmark_id, version in benchmark_ids
                )
            )

            # No benchmark is selected when equally specific
            # applicable candidates conflict or cannot be ordered.

            selected_benchmark = None

    else:

        limitations.append(
            "No verified contractual benchmark matched the supplied "
            "payer, provider, service code, modifiers, service date, "
            "and currency."
        )

    # -------------------------------------------------------------
    # Step 4: Validate and filter non-contractual reference signals.
    # -------------------------------------------------------------

    if reference_signals is not None:

        for candidate in reference_signals:

            try:
                signal = _parse_reference_signal(candidate)

            except (ValidationError, TypeError, ValueError) as exc:

                rejected_reference_count += 1

                errors.append(
                    "A reference signal candidate was rejected "
                    f"because it is invalid: {exc}"
                )

                continue

            # These reference types are contextual signals only.
            if signal.reference_type not in {
                BenchmarkReferenceType.CMS_PUF,
                BenchmarkReferenceType.PEER_AVERAGE,
                BenchmarkReferenceType.HISTORICAL_PAYMENT,
                BenchmarkReferenceType.OTHER_REFERENCE,
            }:
                rejected_reference_count += 1
                continue

            matches, _reason = _reference_matches_request(
                signal,
                service_code=normalized_service_code,
                currency=normalized_currency,
                service_date=service_date,
                geography=normalized_geography,
            )

            if matches:
                matched_references.append(signal)

            else:
                rejected_reference_count += 1

    # -------------------------------------------------------------
    # Step 5: Preserve reference-only limitations.
    # -------------------------------------------------------------

    if matched_references and selected_benchmark is None:

        limitations.append(
            "Reference signals are available, but they are not "
            "contractual reimbursement evidence and cannot independently "
            "establish underpayment."
        )

    if matched_references:

        limitations.append(
            "CMS PUF, peer average, historical payment, and other "
            "reference amounts must remain separate from verified "
            "contractual reimbursement benchmarks."
        )

    # -------------------------------------------------------------
    # Step 6: Determine final status.
    # -------------------------------------------------------------

    if matched_benchmarks and selected_benchmark is None:

        return BenchmarkResolutionResult(
            status="AMBIGUOUS",
            benchmark=None,
            reference_signals=tuple(matched_references),
            rejected_benchmark_count=rejected_benchmark_count,
            rejected_reference_count=rejected_reference_count,
            limitations=tuple(limitations),
            errors=tuple(errors),
        )

    if selected_benchmark is not None:

        return BenchmarkResolutionResult(
            status="MATCHED",
            benchmark=selected_benchmark,
            reference_signals=tuple(matched_references),
            rejected_benchmark_count=rejected_benchmark_count,
            rejected_reference_count=rejected_reference_count,
            limitations=tuple(limitations),
            errors=tuple(errors),
        )

    return BenchmarkResolutionResult(
        status="NO_MATCH",
        benchmark=None,
        reference_signals=tuple(matched_references),
        rejected_benchmark_count=rejected_benchmark_count,
        rejected_reference_count=rejected_reference_count,
        limitations=tuple(limitations),
        errors=tuple(errors),
    )
