
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.benchmark_resolver import (
    BenchmarkResolutionResult,
    resolve_benchmarks,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import (
    ContractualBenchmarkRepository,
    ContractualBenchmarkRepositoryError,
)
from backend.app.modules.provider_preidr.models.underpayment import (
    ContractualBenchmarkRecord,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)


class ContractualBenchmarkConflictError(
    ContractualBenchmarkRepositoryError
):
    """Raised when an immutable benchmark version conflicts with stored data."""


class DatabaseContractualBenchmarkRepository(
    ContractualBenchmarkRepository
):
    """
    PostgreSQL-backed contractual benchmark repository.

    Responsibilities:
    - Retrieve contractual benchmarks from the database.
    - Return only verified benchmarks for authoritative resolution.
    - Preserve benchmark and source-document provenance.
    - Enforce immutable benchmark ID/version combinations.
    - Delegate deterministic matching and precedence to resolve_benchmarks.

    Transaction ownership remains with the caller.

    This repository never commits or rolls back the caller's outer
    transaction.
    """

    def __init__(self, db: Session) -> None:
        if db is None:
            raise ValueError("A database session is required")

        self.db = db

    # ------------------------------------------------------------------
    # Normalization and validation
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_identifier(value: str) -> str:
        return str(value).strip().upper()

    @staticmethod
    def _enum_value(value: Any) -> str:
        """Return the string value of an enum or an existing string."""
        return str(value.value if hasattr(value, "value") else value)

    @classmethod
    def _reject_reference_signal(cls, benchmark: Any) -> None:
        """Prevent reference datasets from entering the contractual table."""

        if isinstance(benchmark, BenchmarkReferenceSignal):
            raise ValueError(
                "CMS PUF or non-contractual reference signals cannot "
                "be registered as contractual benchmarks."
            )

        if isinstance(benchmark, Mapping):
            source_type = str(
                benchmark.get("source_type", "")
            ).strip().upper()

            if (
                "reference_type" in benchmark
                or "dataset_type" in benchmark
                or source_type == "CMS_PUF"
            ):
                raise ValueError(
                    "CMS PUF and non-contractual reference data "
                    "cannot be registered as contractual benchmarks."
                )

    @classmethod
    def _validate_benchmark(
        cls,
        benchmark: VerifiedContractBenchmark | Mapping[str, Any],
    ) -> VerifiedContractBenchmark:
        cls._reject_reference_signal(benchmark)

        if isinstance(benchmark, VerifiedContractBenchmark):
            model = benchmark
        elif isinstance(benchmark, Mapping):
            model = VerifiedContractBenchmark.model_validate(
                dict(benchmark)
            )
        else:
            raise ValueError(
                "Unsupported contractual benchmark type: "
                f"{type(benchmark).__name__}"
            )

        return model

    # ------------------------------------------------------------------
    # ORM / Pydantic mapping
    # ------------------------------------------------------------------

    @classmethod
    def _to_schema(
        cls,
        record: ContractualBenchmarkRecord,
    ) -> VerifiedContractBenchmark:
        return VerifiedContractBenchmark.model_validate(
            {
                "benchmark_id": record.benchmark_id,
                "benchmark_version": record.benchmark_version,
                "source_type": record.source_type,
                "verification_status": record.verification_status,
                "source_document_id": record.source_document_id,
                "source_document_hash": record.source_document_hash,
                "payer_identifier": record.payer_identifier,
                "provider_identifier": record.provider_identifier,
                "service_code": record.service_code,
                "modifiers": tuple(record.modifiers or []),
                "effective_from": record.effective_from,
                "effective_to": record.effective_to,
                "currency": record.currency,
                "expected_allowed_amount": record.expected_allowed_amount,
                "expected_amount_basis": record.expected_amount_basis,
            }
        )

    @classmethod
    def _record_values(
        cls,
        benchmark: VerifiedContractBenchmark,
    ) -> dict[str, Any]:
        return {
            "benchmark_id": benchmark.benchmark_id,
            "benchmark_version": benchmark.benchmark_version,
            "source_type": cls._enum_value(benchmark.source_type),
            "verification_status": cls._enum_value(
                benchmark.verification_status
            ),
            "source_document_id": benchmark.source_document_id,
            "source_document_hash": benchmark.source_document_hash,
            "payer_identifier": benchmark.payer_identifier,
            "provider_identifier": benchmark.provider_identifier,
            "service_code": benchmark.service_code,
            "modifiers": list(benchmark.modifiers),
            "effective_from": benchmark.effective_from,
            "effective_to": benchmark.effective_to,
            "currency": benchmark.currency,
            "expected_allowed_amount": benchmark.expected_allowed_amount,
            "expected_amount_basis": benchmark.expected_amount_basis,
        }

    # ------------------------------------------------------------------
    # Internal database retrieval
    # ------------------------------------------------------------------

    def _get_record(
        self,
        benchmark_id: UUID,
        version: int | None = None,
    ) -> ContractualBenchmarkRecord | None:
        stmt = select(ContractualBenchmarkRecord).where(
            ContractualBenchmarkRecord.benchmark_id == benchmark_id
        )

        if version is not None:
            stmt = stmt.where(
                ContractualBenchmarkRecord.benchmark_version == version
            )
        else:
            stmt = (
                stmt.order_by(
                    ContractualBenchmarkRecord.benchmark_version.desc()
                )
                .limit(1)
            )

        return self.db.execute(stmt).scalar_one_or_none()

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def add_benchmark(
        self,
        benchmark: VerifiedContractBenchmark | dict[str, Any],
    ) -> None:
        """
        Register a benchmark version.

        Existing versions are immutable:
        - Identical content: idempotent no-op.
        - Different content under the same ID/version: conflict.
        - A new version under the same benchmark ID: permitted.

        The caller owns the outer transaction.
        """

        model = self._validate_benchmark(benchmark)
        values = self._record_values(model)

        existing = self._get_record(
            model.benchmark_id,
            model.benchmark_version,
        )

        if existing is not None:
            if self._to_schema(existing) == model:
                return

            raise ContractualBenchmarkConflictError(
                "This benchmark ID and version already exist "
                "with different content."
            )

        record = ContractualBenchmarkRecord(**values)

        # A savepoint prevents an insert conflict from invalidating
        # the caller's outer transaction.
        try:
            with self.db.begin_nested():
                self.db.add(record)
                self.db.flush()

        except IntegrityError as exc:
            # A concurrent transaction may have inserted the same
            # composite primary key after our initial lookup.
            existing = self._get_record(
                model.benchmark_id,
                model.benchmark_version,
            )

            if existing is not None and self._to_schema(existing) == model:
                return

            raise ContractualBenchmarkConflictError(
                "A conflicting benchmark ID/version was registered "
                "concurrently."
            ) from exc

    # ------------------------------------------------------------------
    # Retrieve by ID
    # ------------------------------------------------------------------

    def get_benchmark_by_id(
        self,
        benchmark_id: UUID,
        *,
        version: int | None = None,
    ) -> VerifiedContractBenchmark | None:
        """
        Retrieve a benchmark by ID and optional version.

        When version is omitted, the highest stored version is returned.
        This method exposes the stored verification status; callers must
        check that status before treating the record as authoritative.
        """

        record = self._get_record(
            benchmark_id=benchmark_id,
            version=version,
        )

        if record is None:
            return None

        return self._to_schema(record)

    # ------------------------------------------------------------------
    # Candidate retrieval
    # ------------------------------------------------------------------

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
        Retrieve benchmarks matching payer, service, date and currency.

        Provider-specific benchmarks are included only when the supplied
        provider identifier matches exactly after normalization.

        Payer-wide benchmarks can match any provider.
        """

        norm_payer = self._normalize_identifier(payer_identifier)
        norm_code = self._normalize_identifier(service_code)
        norm_currency = self._normalize_identifier(currency)

        stmt = select(ContractualBenchmarkRecord).where(
            func.upper(
                func.trim(ContractualBenchmarkRecord.payer_identifier)
            ) == norm_payer,
            func.upper(
                func.trim(ContractualBenchmarkRecord.service_code)
            ) == norm_code,
            ContractualBenchmarkRecord.currency == norm_currency,
            ContractualBenchmarkRecord.effective_from <= service_date,
            (
                ContractualBenchmarkRecord.effective_to.is_(None)
                | (
                    ContractualBenchmarkRecord.effective_to
                    >= service_date
                )
            ),
        )

        if verified_only:
            stmt = stmt.where(
                ContractualBenchmarkRecord.verification_status
                == BenchmarkVerificationStatus.VERIFIED.value
            )

        records = self.db.execute(stmt).scalars().all()

        norm_provider = (
            self._normalize_identifier(provider_identifier)
            if provider_identifier
            and provider_identifier.strip()
            else None
        )

        candidates: list[VerifiedContractBenchmark] = []

        for record in records:
            if verified_only and (
                record.verification_status
                != BenchmarkVerificationStatus.VERIFIED.value
            ):
                continue

            # Provider-specific contracts must match the requested provider.
            if record.provider_identifier is not None:
                if norm_provider is None:
                    continue

                if (
                    self._normalize_identifier(record.provider_identifier)
                    != norm_provider
                ):
                    continue

            candidates.append(self._to_schema(record))

        # Stable ordering makes retrieval deterministic.
        candidates.sort(
            key=lambda item: (
                item.provider_identifier is None,
                item.benchmark_id.hex,
                item.benchmark_version,
            )
        )

        return tuple(candidates)

    # ------------------------------------------------------------------
    # Deterministic resolution
    # ------------------------------------------------------------------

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
        reference_signals: Iterable[
            BenchmarkReferenceSignal | dict[str, Any]
        ] | None = None,
    ) -> BenchmarkResolutionResult:
        """
        Resolve a unique verified contractual benchmark.

        Candidate retrieval is restricted to verified records.
        Modifier matching, provider-specific precedence and ambiguity
        detection are delegated to the deterministic resolver.
        """

        candidates = self.get_candidate_benchmarks(
            payer_identifier=payer_identifier,
            service_code=service_code,
            service_date=service_date,
            currency=currency,
            provider_identifier=provider_identifier,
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
