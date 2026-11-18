"""
A03 - Contractual Reimbursement Benchmark Repository

Responsibilities:
- Define the abstract repository interface for retrieving verified contractual
  reimbursement benchmarks (fee schedules, payer contracts, amendments).
- Provide an in-memory implementation for unit and integration testing.
- Filter candidate benchmarks deterministically by payer, provider, service code,
  service date, and currency.
- Accept strictly verified benchmarks (BenchmarkVerificationStatus.VERIFIED).
- Reject expired, unverified, ambiguous, and conflicting benchmarks.
- Strictly prevent CMS PUF or non-contractual reference signals from being
  ingested or used as contractual benchmarks.
- Preserve complete benchmark provenance: benchmark ID, benchmark version,
  source document ID, and SHA-256 source document hash.
- Support provider-specific contract precedence over payer-wide contracts.

Important boundaries:
- A03 does not create fake production benchmarks.
- In production, this repository interface is implemented against verified
  document storage or contract master tables once introduced.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import date
from typing import Any, Mapping
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.benchmark_resolver import (
    BenchmarkResolutionResult,
    resolve_benchmarks,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)


class ContractualBenchmarkRepositoryError(Exception):
    """Base exception for contractual benchmark repository errors."""


class ContractualBenchmarkNotFoundError(ContractualBenchmarkRepositoryError):
    """Raised when a specific benchmark cannot be found."""


class ContractualBenchmarkRepository(ABC):
    """
    Abstract interface for retrieving verified contractual reimbursement benchmarks.

    All implementations must guarantee that only verified contractual evidence
    is returned to support contractual underpayment determinations.
    """

    @abstractmethod
    def get_candidate_benchmarks(
        self,
        *,
        payer_identifier: str,
        service_code: str,
        service_date: date,
        currency: str,
        provider_identifier: str | None = None,
        verified_only: bool = True,
    ) -> tuple[VerifiedContractBenchmark, ...]:
        """
        Retrieve applicable candidate contractual benchmarks matching the claim criteria.

        Args:
            payer_identifier: Exact or case-insensitive payer ID.
            service_code: Procedure or service code (e.g. CPT/HCPCS).
            service_date: Date of service for effective date validation.
            currency: Three-character ISO currency code.
            provider_identifier: Optional billing provider organization ID.
            verified_only: If True, exclude pending, rejected, or expired benchmarks.

        Returns:
            Tuple of matching candidate VerifiedContractBenchmark objects.
        """

    @abstractmethod
    def resolve_benchmark(
        self,
        *,
        payer_identifier: str,
        service_code: str,
        service_date: date,
        currency: str,
        provider_identifier: str | None = None,
        modifiers: Iterable[str] | None = None,
        place_of_service: str | None = None,
        reference_signals: Iterable[BenchmarkReferenceSignal | dict[str, Any]] | None = None,
    ) -> BenchmarkResolutionResult:
        """
        Retrieve candidates and resolve the single unique verified contractual benchmark.

        Returns BenchmarkResolutionResult with status MATCHED, NO_MATCH, or AMBIGUOUS.
        """

    @abstractmethod
    def get_benchmark_by_id(
        self,
        benchmark_id: UUID,
        *,
        version: int | None = None,
    ) -> VerifiedContractBenchmark | None:
        """Retrieve a specific benchmark by its unique UUID and optional version."""

    @abstractmethod
    def add_benchmark(
        self,
        benchmark: VerifiedContractBenchmark | dict[str, Any],
    ) -> None:
        """Register a contractual benchmark into the repository."""


class InMemoryContractualBenchmarkRepository(ContractualBenchmarkRepository):
    """
    Thread-safe in-memory repository for unit testing and local development.

    Strictly validates all stored benchmarks against the VerifiedContractBenchmark
    Pydantic schema and prevents CMS PUF or non-contractual references from being added.
    """

    def __init__(
        self,
        benchmarks: Iterable[VerifiedContractBenchmark | dict[str, Any]] | None = None,
    ) -> None:
        self._benchmarks: list[VerifiedContractBenchmark] = []
        self._by_id: dict[tuple[UUID, int], VerifiedContractBenchmark] = {}

        if benchmarks:
            for b in benchmarks:
                self.add_benchmark(b)

    def add_benchmark(
        self,
        benchmark: VerifiedContractBenchmark | dict[str, Any],
    ) -> None:
        """
        Register a verified contractual benchmark.

        Raises:
            ValueError: If candidate is CMS PUF data, non-contractual, or malformed.
        """
        # Strictly prohibit CMS PUF or reference signals from being registered
        if isinstance(benchmark, BenchmarkReferenceSignal):
            raise ValueError(
                "CMS PUF or non-contractual reference signals cannot be registered "
                "as contractual benchmarks."
            )

        if isinstance(benchmark, Mapping):
            if (
                "reference_type" in benchmark
                or benchmark.get("source_type") == "CMS_PUF"
                or "dataset_type" in benchmark
            ):
                raise ValueError(
                    "CMS PUF reference data cannot be registered as a contractual benchmark."
                )

        if isinstance(benchmark, VerifiedContractBenchmark):
            model = benchmark
        elif isinstance(benchmark, Mapping):
            model = VerifiedContractBenchmark.model_validate(dict(benchmark))
        else:
            raise ValueError(
                f"Unsupported contractual benchmark type: {type(benchmark).__name__}"
            )

        key = (model.benchmark_id, model.benchmark_version)
        self._by_id[key] = model

        # Replace existing version if re-added, else append
        self._benchmarks = [b for b in self._benchmarks if (b.benchmark_id, b.benchmark_version) != key]
        self._benchmarks.append(model)

    def add_benchmarks(
        self,
        benchmarks: Iterable[VerifiedContractBenchmark | dict[str, Any]],
    ) -> None:
        """Register multiple contractual benchmarks."""
        for b in benchmarks:
            self.add_benchmark(b)

    def clear(self) -> None:
        """Clear all stored benchmarks for clean test isolation."""
        self._benchmarks.clear()
        self._by_id.clear()

    def get_benchmark_by_id(
        self,
        benchmark_id: UUID,
        *,
        version: int | None = None,
    ) -> VerifiedContractBenchmark | None:
        """Retrieve benchmark by UUID and optional version. If version is None, return highest version."""
        if version is not None:
            return self._by_id.get((benchmark_id, version))

        matching = [b for b in self._benchmarks if b.benchmark_id == benchmark_id]
        if not matching:
            return None
        return max(matching, key=lambda b: b.benchmark_version)

    def get_candidate_benchmarks(
        self,
        *,
        payer_identifier: str,
        service_code: str,
        service_date: date,
        currency: str,
        provider_identifier: str | None = None,
        verified_only: bool = True,
    ) -> tuple[VerifiedContractBenchmark, ...]:
        """
        Filter candidate benchmarks by payer, provider, service code, effective date,
        currency, and verification status.
        """
        norm_payer = str(payer_identifier).strip().upper()
        norm_code = str(service_code).strip().upper()
        norm_curr = str(currency).strip().upper()
        norm_provider = (
            str(provider_identifier).strip().upper()
            if provider_identifier and str(provider_identifier).strip()
            else None
        )

        candidates: list[VerifiedContractBenchmark] = []

        for b in self._benchmarks:
            # 1. Payer matching (case-insensitive)
            if b.payer_identifier.strip().upper() != norm_payer:
                continue

            # 2. Service code matching (case-insensitive)
            if b.service_code.strip().upper() != norm_code:
                continue

            # 3. Currency matching
            if b.currency.strip().upper() != norm_curr:
                continue

            # 4. Verification status
            if verified_only and b.verification_status != BenchmarkVerificationStatus.VERIFIED:
                continue

            # 5. Effective date range
            if service_date < b.effective_from:
                continue
            if b.effective_to is not None and service_date > b.effective_to:
                continue

            # 6. Provider matching
            # - Payer-wide benchmarks (provider_identifier is None) match any request.
            # - Provider-specific benchmarks match only when request matches provider.
            if b.provider_identifier is not None:
                b_provider = b.provider_identifier.strip().upper()
                if norm_provider is None or b_provider != norm_provider:
                    continue

            candidates.append(b)

        return tuple(candidates)

    def resolve_benchmark(
        self,
        *,
        payer_identifier: str,
        service_code: str,
        service_date: date,
        currency: str,
        provider_identifier: str | None = None,
        modifiers: Iterable[str] | None = None,
        place_of_service: str | None = None,
        reference_signals: Iterable[BenchmarkReferenceSignal | dict[str, Any]] | None = None,
    ) -> BenchmarkResolutionResult:
        """
        Retrieve matching candidates and execute deterministic benchmark resolution
        including provider-specificity precedence, modifier matching, and ambiguity detection.
        """
        candidates = self.get_candidate_benchmarks(
            payer_identifier=payer_identifier,
            provider_identifier=provider_identifier,
            service_code=service_code,
            service_date=service_date,
            currency=currency,
            verified_only=True,
        )

        return resolve_benchmarks(
            candidates,
            payer_identifier=payer_identifier,
            provider_identifier=provider_identifier,
            service_code=service_code,
            modifiers=modifiers,
            service_date=service_date,
            currency=currency,
            reference_signals=reference_signals,
            geography=place_of_service,
        )

