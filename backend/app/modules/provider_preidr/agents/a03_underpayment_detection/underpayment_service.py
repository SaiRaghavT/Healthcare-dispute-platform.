"""
A03 - Underpayment Detection Service

Responsibilities:
- Coordinate the complete A03 underpayment detection service flow.
- Retrieve the exact persisted A02 analysis snapshot via a02_snapshot_repository.
- Verify snapshot provenance: analysis ID, analysis version, canonical JSON integrity,
  and SHA-256 snapshot hash.
- Retrieve and resolve applicable verified contractual benchmarks via
  ContractualBenchmarkRepository.
- Retrieve optional contextual CMS PUF reference signals via PUFReferenceAdapter.
- Execute deterministic underpayment assessment via UnderpaymentOrchestrator.
- Return structured, immutable UnderpaymentAssessmentResponse.

Strict Architectural Boundaries:
- A03 must never recalculate A02 financial values.
- A03 must never trigger or execute A02 analysis automatically.
- A03 requires explicit caller invocation with an analysis ID.
- Never accept caller-supplied benchmark objects as trusted evidence;
  contractual benchmarks must come from the trusted repository.
- Production execution requires an explicitly configured ContractualBenchmarkRepository;
  silent fallback to an empty in-memory repository in production is prohibited.
- Provider identity is not preserved in the A02 source snapshot; contractual
  benchmarks are evaluated on a payer-wide basis (provider_identifier=None).
- Only VERIFIED contractual benchmarks can support contractual underpayments.
- CMS PUF data is contextual reference evidence only and is never promoted.
- Preserves exact A02 analysis ID, version, and snapshot hash.
- Federal IDR eligibility belongs strictly to Agent A05.
- Completely independent of FastAPI and LangGraph.
- Does not perform database writes or migrations.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    canonicalize_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.a02_snapshot_repository import (
    A02AnalysisSnapshotRetrievalError,
    get_a02_analysis_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.a03_puf_reference_adapter import (
    PUFReferenceAdapter,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import (
    ContractualBenchmarkRepository,
    InMemoryContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_orchestrator import (
    UnderpaymentOrchestrationError,
    UnderpaymentOrchestrator,
    _get_payer_identifier,
    _parse_service_date,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    A02AnalysisSnapshot,
    BenchmarkReferenceSignal,
    UnderpaymentAssessmentResponse,
    VerifiedContractBenchmark,
)


class UnderpaymentServiceError(Exception):
    """Base exception for A03 Underpayment Service errors."""


class UnderpaymentAnalysisNotFoundError(UnderpaymentServiceError):
    """Raised when the requested A02 analysis cannot be found."""


class UnderpaymentSnapshotInvalidError(UnderpaymentServiceError):
    """Raised when the A02 analysis snapshot fails validation or integrity checks."""


_KNOWN_DEV_TEST_ENVIRONMENTS = frozenset({"development", "dev", "test", "testing", "local"})
_KNOWN_PRODUCTION_VALUES = frozenset({"production", "prod", "staging", "stage"})


def is_production_environment() -> bool:
    """
    Determine if the current runtime environment is production or staging.

    Inspects APP_ENV as the primary environment variable, as well as common
    deployment variables (ENVIRONMENT, ENV, STAGE).
    Fails closed if any environment variable indicates production/staging.
    """
    for var_name in ("APP_ENV", "ENVIRONMENT", "ENV", "STAGE"):
        val = os.getenv(var_name, "").strip().lower()
        if val in _KNOWN_PRODUCTION_VALUES:
            return True
    return False


def _validate_environment_for_default_repository() -> None:
    """
    Ensure production or incorrectly configured environments cannot silently fall back
    to InMemoryContractualBenchmarkRepository.

    Fails closed:
    - If any variable indicates production/staging.
    - If environment configuration is unrecognized or missing (outside of pytest test runners).
    """
    for var_name in ("APP_ENV", "ENVIRONMENT", "ENV", "STAGE"):
        val = os.getenv(var_name, "").strip().lower()
        if val in _KNOWN_PRODUCTION_VALUES:
            raise UnderpaymentServiceError(
                "Production execution requires an explicitly configured ContractualBenchmarkRepository "
                f"(detected via {var_name}='{val}'). Silent fallback to an empty in-memory "
                "repository is prohibited."
            )

    # Check for known development/testing environment
    for var_name in ("APP_ENV", "ENVIRONMENT", "ENV", "STAGE"):
        val = os.getenv(var_name, "").strip().lower()
        if val in _KNOWN_DEV_TEST_ENVIRONMENTS:
            return

    # Check if running under active test runner (pytest)
    if "PYTEST_CURRENT_TEST" in os.environ:
        app_env = os.getenv("APP_ENV", "").strip().lower()
        if app_env and app_env not in _KNOWN_DEV_TEST_ENVIRONMENTS:
            raise UnderpaymentServiceError(
                f"Environment configuration '{app_env}' is unrecognized. Fail-closed: "
                "an explicitly configured ContractualBenchmarkRepository is required."
            )
        return

    # Fail closed on missing or unrecognized environment configuration
    raw_env = os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or os.getenv("ENV") or "<missing>"
    raise UnderpaymentServiceError(
        f"Environment configuration is missing or unrecognized ('{raw_env}'). "
        "Fail-closed: explicit ContractualBenchmarkRepository configuration is required."
    )


class UnderpaymentService:
    """
    Core service coordinating Agent A03 Underpayment Detection.

    Independent of web transport (FastAPI) and graph orchestrators (LangGraph).
    Read-only with respect to A02 records and claims data.
    """

    def __init__(
        self,
        *,
        benchmark_repository: ContractualBenchmarkRepository | None = None,
        puf_adapter: PUFReferenceAdapter | None = None,
        orchestrator: UnderpaymentOrchestrator | None = None,
    ) -> None:
        if benchmark_repository is None:
            _validate_environment_for_default_repository()
            self.benchmark_repository: ContractualBenchmarkRepository = (
                InMemoryContractualBenchmarkRepository()
            )
        else:
            self.benchmark_repository = benchmark_repository

        self.puf_adapter = puf_adapter or PUFReferenceAdapter()
        self.orchestrator = orchestrator or UnderpaymentOrchestrator()

    def assess_by_analysis_id(
        self,
        db: Session,
        *,
        analysis_id: UUID,
        analysis_kind: str = "LEGACY",
        include_puf_references: bool = True,
        benchmark_repository: ContractualBenchmarkRepository | None = None,
    ) -> UnderpaymentAssessmentResponse:
        """
        Explicitly execute A03 against a persisted A02 analysis ID.

        Args:
            db: Active SQLAlchemy database session for read-only retrieval.
            analysis_id: Exact UUID of the persisted ClaimAnalysis record.
            include_puf_references: Whether to retrieve contextual CMS PUF signals.
            benchmark_repository: Optional repository override.

        Returns:
            UnderpaymentAssessmentResponse with complete findings and provenance.

        Raises:
            UnderpaymentAnalysisNotFoundError: If analysis_id does not exist.
            UnderpaymentSnapshotInvalidError: If the snapshot is incomplete or invalid.
            UnderpaymentServiceError: On other orchestration errors.
        """
        if not isinstance(analysis_id, UUID):
            raise UnderpaymentServiceError("analysis_id must be a UUID.")

        try:
            if analysis_kind == "CANONICAL_CLAIM":
                from backend.app.modules.provider_preidr.services.A03_underpayment_detection.independent_analysis_snapshot import get_independent_snapshot
                try:
                    snapshot = get_independent_snapshot(db, analysis_id)
                except (ValueError, KeyError, TypeError) as exc:
                    raise A02AnalysisSnapshotRetrievalError("Independent snapshot is incomplete or invalid") from exc
            elif analysis_kind == "LEGACY":
                snapshot = get_a02_analysis_snapshot(db, analysis_id=analysis_id)
            else:
                raise A02AnalysisSnapshotRetrievalError("Unknown analysis storage kind")
        except A02AnalysisSnapshotRetrievalError as exc:
            raise UnderpaymentSnapshotInvalidError(
                f"Persisted A02 analysis '{analysis_id}' is invalid: {exc}"
            ) from exc
        except Exception as exc:
            raise UnderpaymentServiceError(
                f"Failed to retrieve A02 snapshot for analysis '{analysis_id}': {exc}"
            ) from exc

        if snapshot is None:
            raise UnderpaymentAnalysisNotFoundError(
                f"A02 analysis snapshot '{analysis_id}' was not found."
            )

        return self._assess_persisted_snapshot(
            snapshot,
            db=db,
            include_puf_references=include_puf_references,
            benchmark_repository=benchmark_repository,
            reference_signals=None,
            is_authoritative=True,
        )

    def assess_snapshot(
        self,
        analysis_snapshot: A02AnalysisSnapshot | dict[str, Any],
        *,
        db: Session | None = None,
        include_puf_references: bool = True,
        benchmark_repository: ContractualBenchmarkRepository | None = None,
        reference_signals: Iterable[BenchmarkReferenceSignal | dict[str, Any]] | None = None,
    ) -> UnderpaymentAssessmentResponse:
        """
        Assess an A02 analysis snapshot directly for offline unit testing and development.

        Security & Trust Boundary:
        - In production, caller-supplied snapshots are strictly prohibited. Production
          assessments must be invoked via assess_by_analysis_id() with an active database session.
        - Callers cannot pass authorization or authority bypass flags to this method.
        - In non-production test mode, this method marks the response limitations with
          a NON_AUTHORITATIVE_SNAPSHOT notice to clearly define the trust boundary.
        """
        if is_production_environment():
            raise UnderpaymentSnapshotInvalidError(
                "Caller-supplied snapshots cannot be accepted as authoritative production assessments. "
                "Production assessments must use exact persisted A02 analyses via assess_by_analysis_id() "
                "with an active database session."
            )

        return self._assess_persisted_snapshot(
            analysis_snapshot,
            db=db,
            include_puf_references=include_puf_references,
            benchmark_repository=benchmark_repository,
            reference_signals=reference_signals,
            is_authoritative=False,
        )

    def _assess_persisted_snapshot(
        self,
        analysis_snapshot: A02AnalysisSnapshot | dict[str, Any],
        *,
        db: Session | None = None,
        include_puf_references: bool = True,
        benchmark_repository: ContractualBenchmarkRepository | None = None,
        reference_signals: Iterable[BenchmarkReferenceSignal | dict[str, Any]] | None = None,
        is_authoritative: bool = False,
    ) -> UnderpaymentAssessmentResponse:
        """
        Internal execution engine for evaluating an A02 snapshot.

        Enforces:
        - Analysis status is COMPLETED.
        - Canonical snapshot normalization and SHA-256 hash integrity.
        - Analysis ID and version preservation.
        - Read-only: does not recalculate A02 financials or mutate database records.
        """
        # 1. Validate snapshot type and parse model
        if isinstance(analysis_snapshot, A02AnalysisSnapshot):
            snapshot = analysis_snapshot
        elif isinstance(analysis_snapshot, dict):
            try:
                snapshot = A02AnalysisSnapshot.model_validate(analysis_snapshot)
            except Exception as exc:
                raise UnderpaymentSnapshotInvalidError(
                    f"A02 analysis snapshot structure is invalid: {exc}"
                ) from exc
        else:
            raise UnderpaymentSnapshotInvalidError(
                "analysis_snapshot must be an A02AnalysisSnapshot or dictionary."
            )

        if snapshot.analysis_status != "COMPLETED":
            raise UnderpaymentSnapshotInvalidError(
                f"A02 analysis '{snapshot.analysis_id}' has status '{snapshot.analysis_status}'. "
                "A03 underpayment assessment requires a COMPLETED analysis."
            )

        # 2. Snapshot Integrity: Enforce canonical snapshot and SHA-256 integrity validation fail-fast
        source_snapshot = snapshot.source_snapshot
        if not isinstance(source_snapshot, dict):
            raise UnderpaymentSnapshotInvalidError("A02 source snapshot is missing or invalid.")

        try:
            normalized_snapshot, expected_canonical, calculated_hash = canonicalize_snapshot(
                source_snapshot
            )
        except Exception as exc:
            raise UnderpaymentSnapshotInvalidError(
                f"A02 source snapshot cannot be canonicalized: {exc}"
            ) from exc

        if normalized_snapshot != source_snapshot:
            raise UnderpaymentSnapshotInvalidError(
                "A02 source_snapshot is not in canonical normalized form."
            )

        if snapshot.source_snapshot_canonical != expected_canonical:
            raise UnderpaymentSnapshotInvalidError(
                "A02 source_snapshot_canonical does not match canonical source_snapshot."
            )

        if calculated_hash.lower() != snapshot.source_snapshot_hash.lower():
            raise UnderpaymentSnapshotInvalidError(
                f"A02 source_snapshot_hash mismatch: expected '{calculated_hash}', "
                f"got '{snapshot.source_snapshot_hash}'."
            )

        active_repo = (
    benchmark_repository
    if benchmark_repository is not None
    else self.benchmark_repository
)
        if active_repo is None:
            raise UnderpaymentServiceError("No contractual benchmark repository is configured.")

        try:
            payer_identifier = _get_payer_identifier(source_snapshot)
        except UnderpaymentOrchestrationError as exc:
            raise UnderpaymentSnapshotInvalidError(
                f"Cannot extract payer identifier from A02 snapshot: {exc}"
            ) from exc

        # 3. Extract service lines and collect candidate contractual benchmarks
        # Note: A02 source snapshots do not preserve provider identifiers or contract
        # lineage. Contractual benchmarks are retrieved on a payer-wide basis (provider_identifier=None)
        # to ensure provider provenance is never fabricated or guessed.
        source_lines = source_snapshot.get("lines")
        if not isinstance(source_lines, list) or not source_lines:
            raise UnderpaymentSnapshotInvalidError(
                "A02 source snapshot does not contain valid service lines."
            )

        claim_currency = snapshot.currency or "USD"
        candidate_benchmarks_by_key: dict[tuple[UUID, int], VerifiedContractBenchmark] = {}
        unique_service_codes: set[str] = set()

        for line in source_lines:
            if not isinstance(line, dict):
                continue

            raw_code = line.get("service_code")
            if not raw_code or not str(raw_code).strip():
                continue
            service_code = str(raw_code).strip()
            unique_service_codes.add(service_code)

            raw_date = line.get("service_date")
            try:
                service_date = _parse_service_date(raw_date)
            except UnderpaymentOrchestrationError:
                continue

            line_currency = str(line.get("currency") or claim_currency).strip().upper()

            line_candidates = active_repo.get_candidate_benchmarks(
                payer_identifier=payer_identifier,
                service_code=service_code,
                service_date=service_date,
                currency=line_currency,
                provider_identifier=None,  # Payer-wide; provider context not in A02 snapshot
                verified_only=True,
            )

            for b in line_candidates:
                candidate_benchmarks_by_key[(b.benchmark_id, b.benchmark_version)] = b

        # 4. Retrieve optional non-contractual PUF reference signals
        resolved_reference_signals: list[BenchmarkReferenceSignal] = []
        if reference_signals is not None:
            for ref in reference_signals:
                if isinstance(ref, BenchmarkReferenceSignal):
                    resolved_reference_signals.append(ref)
                elif isinstance(ref, dict):
                    try:
                        resolved_reference_signals.append(
                            BenchmarkReferenceSignal.model_validate(ref)
                        )
                    except Exception:
                        pass

        puf_diagnostics: list[str] = []
        if include_puf_references and db is not None:
            for code in sorted(unique_service_codes):
                try:
                    puf_signals = self.puf_adapter.get_reference_signals(
                        db,
                        service_code=code,
                        place_of_service=None,
                    )
                    resolved_reference_signals.extend(puf_signals)
                except Exception as exc:
                    # Do not swallow silently: preserve diagnostic warning in limitations
                    # while ensuring deterministic contractual assessment is never aborted.
                    puf_diagnostics.append(
                        f"Non-contractual CMS PUF reference retrieval for service code '{code}' "
                        f"was unavailable ({exc}); contextual signals were omitted."
                    )

        # 5. Invoke the deterministic A03 orchestrator
        try:
            response = self.orchestrator.assess(
                analysis_snapshot=snapshot,
                contractual_benchmarks=candidate_benchmarks_by_key.values(),
                reference_signals=resolved_reference_signals,
            )
        except UnderpaymentOrchestrationError as exc:
            raise UnderpaymentServiceError(f"A03 orchestration failed: {exc}") from exc
        except Exception as exc:
            raise UnderpaymentServiceError(
                f"Unexpected error during A03 assessment: {exc}"
            ) from exc

        # Attach unverified snapshot or PUF diagnostics to response limitations if any occurred
        extra_limitations: list[str] = []
        if not is_authoritative:
            extra_limitations.append(
                "NON_AUTHORITATIVE_SNAPSHOT: Evaluated caller-supplied snapshot in non-production "
                "test mode without database provenance verification."
            )
        if puf_diagnostics:
            extra_limitations.extend(puf_diagnostics)

        if extra_limitations:
            updated_limitations = tuple(
                dict.fromkeys(response.limitations + tuple(extra_limitations))
            )
            return response.model_copy(update={"limitations": updated_limitations})

        return response


def assess_claim_underpayment(
    db: Session,
    *,
    analysis_id: UUID,
    include_puf_references: bool = True,
    benchmark_repository: ContractualBenchmarkRepository | None = None,
    puf_adapter: PUFReferenceAdapter | None = None,
    orchestrator: UnderpaymentOrchestrator | None = None,
) -> UnderpaymentAssessmentResponse:
    """
    Functional entry point for explicitly invoking Agent A03 by analysis ID.

    This function does not run automatically after A02.
    """
    service = UnderpaymentService(
        benchmark_repository=benchmark_repository,
        puf_adapter=puf_adapter,
        orchestrator=orchestrator,
    )
    return service.assess_by_analysis_id(
        db,
        analysis_id=analysis_id,
        include_puf_references=include_puf_references,
    )
