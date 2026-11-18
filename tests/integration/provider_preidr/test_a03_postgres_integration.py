"""
PostgreSQL Integration Tests for Agent A03 - Underpayment Detection.

Covers seven core integration test groups against real PostgreSQL:
1. Contractual Benchmark Repository (DatabaseContractualBenchmarkRepository)
2. Database Constraints (Check constraints, FKs, Unique constraints, Cascades)
3. Underpayment Assessment Persistence (persist_underpayment_assessment)
4. Provenance and Integrity (A02 validation, snapshot hashes, finding checks)
5. Tenant Isolation and Authorization (resolve_analysis_owner, scoped reads)
6. Transactions and Savepoints (Nested savepoints, caller transaction preservation)
7. Concurrency and Advisory Locks (Deterministic pg_advisory_xact_lock verification)

Adheres strictly to the fail-closed isolation guard in tests/support/postgres_isolation.py.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import threading
from uuid import UUID, uuid4

from alembic import command as alembic_command
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    persist_claim_analysis,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
    get_analysis_by_id,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.a02_snapshot_repository import (
    get_a02_analysis_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_db_repository import (
    ContractualBenchmarkConflictError,
    DatabaseContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import (
    InMemoryContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import (
    UnderpaymentService,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_persistence import (
    TenantMismatchError,
    TenantResolutionError,
    UnderpaymentAnalysisNotFoundError,
    UnderpaymentPersistenceError,
    UnderpaymentProvenanceError,
    _acquire_analysis_advisory_lock,
    get_latest_assessment_for_analysis,
    get_underpayment_assessment_by_id,
    persist_underpayment_assessment,
)
from backend.app.modules.provider_preidr.models.analysis import ClaimAnalysis
from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
)
from backend.app.modules.provider_preidr.models.underpayment import (
    ContractualBenchmarkRecord,
    UnderpaymentAssessment,
    UnderpaymentFindingRecord,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    BenchmarkVerificationStatus,
    EvidenceConfidence,
    UnderpaymentAssessmentResponse,
    UnderpaymentAssessmentStatus,
    UnderpaymentFinding,
    UnderpaymentFindingType,
    VerifiedContractBenchmark,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_canonical_integration_service import (
    integrate_reviewed_remittance_to_canonical,
)
from tests.support.a03_db_bootstrap import bootstrap_a03_prerequisites
from tests.support.postgres_isolation import create_verified_test_engine
from tests.unit.provider_preidr.test_a02_persistence import (
    _alembic_cfg_for_connection,
    _run_phase1_and_phase2,
    _seed_isolated_canonical_claim,
)


# ============================================================================
# FIXTURES & ISOLATED ENGINE SETUP
# ============================================================================

@pytest.fixture(scope="module")
def isolated_pg_engine() -> Generator[Engine, None, None]:
    """
    Module-scoped engine connecting exclusively to an approved disposable test database.
    Bootstraps minimal prerequisite tables and migrates schema to head when in bootstrap mode,
    or reuses the reviewed existing-rollback schema safely.
    """
    from tests.support.postgres_isolation import test_schema_mode

    mode = test_schema_mode()
    suite = "a02_api" if mode == "existing-rollback" else "a03_postgres_integration"
    iso_engine = create_verified_test_engine(suite)

    try:
        if mode == "existing-rollback":
            yield iso_engine
            return

        with iso_engine.begin() as conn:
            bootstrap_a03_prerequisites(conn)

        with iso_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.upgrade(cfg, "20261114_0010")
            conn.commit()

        yield iso_engine
    finally:
        iso_engine.dispose()


@pytest.fixture
def isolated_savepoint_session(
    isolated_pg_engine: Engine,
) -> Generator[Session, None, None]:
    """
    Function-scoped session wrapped in an outer transaction with savepoints.
    Automatically rolls back upon test completion to guarantee complete isolation.
    """
    conn = isolated_pg_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()


# ============================================================================
# TEST HELPERS
# ============================================================================

def _seed_canonical_a02_analysis(
    session: Session,
    *,
    billed: Decimal = Decimal("500.00"),
    allowed: Decimal = Decimal("300.00"),
    paid: Decimal = Decimal("100.00"),
) -> tuple[ClaimAnalysis, UUID]:
    """Seed an authentic canonical claim and persist a real completed A02 ClaimAnalysis."""
    dispute_id, dispute_claim_id, line_item_id, adj_id = (
        _seed_isolated_canonical_claim(
            session, billed=billed, allowed=allowed, paid=paid
        )
    )

    org_id = session.execute(
        text("SELECT organization_id FROM public.dispute_case WHERE dispute_id = :did"),
        {"did": dispute_id},
    ).scalar_one()

    fin, cons, rem, seg, anom = _run_phase1_and_phase2(
        session,
        claim_id_str=str(dispute_claim_id),
        billed=billed,
        allowed=allowed,
        paid=paid,
    )

    a02_record = persist_claim_analysis(
        db=session,
        dispute_claim_id=dispute_claim_id,
        financial=fin,
        consistency=cons,
        remittance=rem,
        segmentation=seg,
        anomaly=anom,
    )
    return a02_record, org_id


def _create_sample_benchmark(
    *,
    benchmark_id: UUID | None = None,
    benchmark_version: int = 1,
    payer: str = "PAYER_TEST",
    service_code: str = "99213",
    status: BenchmarkVerificationStatus = BenchmarkVerificationStatus.VERIFIED,
    allowed_amount: Decimal = Decimal("250.00"),
    currency: str = "USD",
) -> VerifiedContractBenchmark:
    """Create a valid VerifiedContractBenchmark schema model."""
    return VerifiedContractBenchmark(
        benchmark_id=benchmark_id or uuid4(),
        benchmark_version=benchmark_version,
        source_type="PAYER_CONTRACT",
        verification_status=status,
        source_document_id=uuid4(),
        source_document_hash="a" * 64,
        payer_identifier=payer,
        provider_identifier=None,
        service_code=service_code,
        modifiers=(),
        effective_from=date(2025, 1, 1),
        effective_to=date(2026, 12, 31),
        currency=currency,
        expected_allowed_amount=allowed_amount,
        expected_amount_basis="Fee Schedule 2025 Section 4",
    )


def _create_assessment_response(
    a02: ClaimAnalysis,
    *,
    findings: tuple[UnderpaymentFinding, ...] | None = None,
    signals: tuple[BenchmarkReferenceSignal, ...] | None = None,
    limitations: tuple[str, ...] | None = None,
    summary: str = "Standard underpayment assessment",
) -> UnderpaymentAssessmentResponse:
    """Create a domain UnderpaymentAssessmentResponse matching the A02 analysis."""
    if findings is None:
        findings = (
            UnderpaymentFinding(
                finding_id=uuid4(),
                finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
                evidence_confidence=EvidenceConfidence.HIGH,
                analysis_id=a02.analysis_id,
                analysis_version=a02.analysis_version,
                source_snapshot_hash=a02.source_snapshot_hash,
                line_number=1,
                benchmark_id=uuid4(),
                benchmark_version=1,
                currency="USD",
                expected_allowed_amount=Decimal("250.00"),
                actual_allowed_amount=Decimal("150.00"),
                actual_paid_amount=Decimal("100.00"),
                potential_underpayment_amount=Decimal("100.00"),
                explanation="Contract allowed amount exceeds actual allowed amount",
                evidence_references=("BENCHMARK:2025",),
                requires_human_review=True,
            ),
        )

    return UnderpaymentAssessmentResponse(
        assessment_id=uuid4(),
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=a02.analysis_id,
        analysis_version=a02.analysis_version,
        source_snapshot_hash=a02.source_snapshot_hash,
        findings=findings,
        reference_signals=signals or (),
        summary=summary,
        limitations=limitations or (),
        assessed_at=datetime.now(timezone.utc),
        federal_idr_eligibility_assessed=False,
    )


# ============================================================================
# 1. CONTRACTUAL BENCHMARK REPOSITORY TESTS
# ============================================================================

class TestContractualBenchmarkRepository:
    """Verifies DatabaseContractualBenchmarkRepository against real PostgreSQL."""

    def test_insert_and_retrieve_benchmark(
        self, isolated_savepoint_session: Session
    ) -> None:
        repo = DatabaseContractualBenchmarkRepository(isolated_savepoint_session)
        bench = _create_sample_benchmark(allowed_amount=Decimal("350.00"))

        repo.add_benchmark(bench)

        retrieved = repo.get_benchmark_by_id(bench.benchmark_id, version=bench.benchmark_version)
        assert retrieved is not None
        assert retrieved.benchmark_id == bench.benchmark_id
        assert retrieved.benchmark_version == bench.benchmark_version
        assert retrieved.expected_allowed_amount == Decimal("350.00")
        assert retrieved.currency == "USD"
        assert retrieved.payer_identifier == "PAYER_TEST"

    def test_lookup_verified_benchmarks_only(
        self, isolated_savepoint_session: Session
    ) -> None:
        repo = DatabaseContractualBenchmarkRepository(isolated_savepoint_session)
        payer = f"PAYER_{uuid4().hex[:6]}"
        code = "99214"

        # Register one verified and three unverified benchmarks
        b_verified = _create_sample_benchmark(
            payer=payer, service_code=code, status=BenchmarkVerificationStatus.VERIFIED
        )
        b_pending = _create_sample_benchmark(
            payer=payer, service_code=code, status=BenchmarkVerificationStatus.PENDING_REVIEW
        )
        b_rejected = _create_sample_benchmark(
            payer=payer, service_code=code, status=BenchmarkVerificationStatus.REJECTED
        )
        b_expired = _create_sample_benchmark(
            payer=payer, service_code=code, status=BenchmarkVerificationStatus.EXPIRED
        )

        repo.add_benchmark(b_verified)
        repo.add_benchmark(b_pending)
        repo.add_benchmark(b_rejected)
        repo.add_benchmark(b_expired)

        # Resolution must only return the VERIFIED record
        result = repo.resolve_benchmark(
            payer_identifier=payer,
            service_code=code,
            service_date=date(2025, 6, 1),
            currency="USD",
        )
        assert result.benchmark is not None
        assert result.benchmark.benchmark_id == b_verified.benchmark_id
        assert result.benchmark.verification_status == BenchmarkVerificationStatus.VERIFIED

    def test_idempotent_duplicate_benchmark_registration(
        self, isolated_savepoint_session: Session
    ) -> None:
        repo = DatabaseContractualBenchmarkRepository(isolated_savepoint_session)
        bench = _create_sample_benchmark()

        repo.add_benchmark(bench)
        # Identical re-registration must be an idempotent no-op
        repo.add_benchmark(bench)

        records = isolated_savepoint_session.execute(
            select(ContractualBenchmarkRecord).where(
                ContractualBenchmarkRecord.benchmark_id == bench.benchmark_id
            )
        ).scalars().all()
        assert len(records) == 1

    def test_conflicting_benchmark_version_raises_conflict_error(
        self, isolated_savepoint_session: Session
    ) -> None:
        repo = DatabaseContractualBenchmarkRepository(isolated_savepoint_session)
        b_id = uuid4()
        b_v1 = _create_sample_benchmark(benchmark_id=b_id, benchmark_version=1, allowed_amount=Decimal("200.00"))
        repo.add_benchmark(b_v1)

        b_v1_conflict = _create_sample_benchmark(benchmark_id=b_id, benchmark_version=1, allowed_amount=Decimal("300.00"))
        with pytest.raises(ContractualBenchmarkConflictError, match="already exist with different content"):
            repo.add_benchmark(b_v1_conflict)

    def test_new_benchmark_version_registration_succeeds(
        self, isolated_savepoint_session: Session
    ) -> None:
        repo = DatabaseContractualBenchmarkRepository(isolated_savepoint_session)
        b_id = uuid4()
        b_v1 = _create_sample_benchmark(benchmark_id=b_id, benchmark_version=1, allowed_amount=Decimal("200.00"))
        b_v2 = _create_sample_benchmark(benchmark_id=b_id, benchmark_version=2, allowed_amount=Decimal("220.00"))

        repo.add_benchmark(b_v1)
        repo.add_benchmark(b_v2)

        retrieved_v1 = repo.get_benchmark_by_id(b_id, version=1)
        retrieved_v2 = repo.get_benchmark_by_id(b_id, version=2)
        assert retrieved_v1 is not None and retrieved_v1.expected_allowed_amount == Decimal("200.00")
        assert retrieved_v2 is not None and retrieved_v2.expected_allowed_amount == Decimal("220.00")

    def test_reference_signals_rejected_from_contractual_benchmark(
        self, isolated_savepoint_session: Session
    ) -> None:
        repo = DatabaseContractualBenchmarkRepository(isolated_savepoint_session)
        ref_signal = BenchmarkReferenceSignal(
            reference_id=uuid4(),
            reference_type=BenchmarkReferenceType.CMS_PUF,
            reference_amount=Decimal("150.00"),
            source_description="Physician_PUF_2024",
        )
        with pytest.raises(ValueError, match="CMS PUF or non-contractual reference signals cannot be registered"):
            repo.add_benchmark(ref_signal)


# ============================================================================
# 2. DATABASE CONSTRAINTS TESTS
# ============================================================================

class TestDatabaseConstraints:
    """Verifies PostgreSQL check constraints and foreign keys via direct DDL."""

    def test_chk_contractual_benchmark_version_positive(
        self, isolated_savepoint_session: Session
    ) -> None:
        bench = ContractualBenchmarkRecord(
            benchmark_id=uuid4(),
            benchmark_version=0,  # Invalid: version must be >= 1
            source_type="PAYER_CONTRACT",
            verification_status="VERIFIED",
            source_document_id=uuid4(),
            source_document_hash="a" * 64,
            payer_identifier="PAYER_X",
            service_code="99213",
            effective_from=date(2025, 1, 1),
            currency="USD",
            expected_allowed_amount=Decimal("100.00"),
            expected_amount_basis="Schedule",
        )
        isolated_savepoint_session.add(bench)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_contractual_benchmark_version_positive" in str(exc_info.value)

    def test_chk_contractual_benchmark_non_negative_amount(
        self, isolated_savepoint_session: Session
    ) -> None:
        bench = ContractualBenchmarkRecord(
            benchmark_id=uuid4(),
            benchmark_version=1,
            source_type="PAYER_CONTRACT",
            verification_status="VERIFIED",
            source_document_id=uuid4(),
            source_document_hash="a" * 64,
            payer_identifier="PAYER_X",
            service_code="99213",
            effective_from=date(2025, 1, 1),
            currency="USD",
            expected_allowed_amount=Decimal("-10.00"),  # Invalid
            expected_amount_basis="Schedule",
        )
        isolated_savepoint_session.add(bench)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_contractual_benchmark_non_negative_amount" in str(exc_info.value)

    def test_chk_contractual_benchmark_currency_syntax(
        self, isolated_savepoint_session: Session
    ) -> None:
        bench = ContractualBenchmarkRecord(
            benchmark_id=uuid4(),
            benchmark_version=1,
            source_type="PAYER_CONTRACT",
            verification_status="VERIFIED",
            source_document_id=uuid4(),
            source_document_hash="a" * 64,
            payer_identifier="PAYER_X",
            service_code="99213",
            effective_from=date(2025, 1, 1),
            currency="usd",  # Invalid: must be 3 uppercase ASCII letters
            expected_allowed_amount=Decimal("100.00"),
            expected_amount_basis="Schedule",
        )
        isolated_savepoint_session.add(bench)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_contractual_benchmark_currency" in str(exc_info.value)

    def test_chk_contractual_benchmark_effective_dates(
        self, isolated_savepoint_session: Session
    ) -> None:
        bench = ContractualBenchmarkRecord(
            benchmark_id=uuid4(),
            benchmark_version=1,
            source_type="PAYER_CONTRACT",
            verification_status="VERIFIED",
            source_document_id=uuid4(),
            source_document_hash="a" * 64,
            payer_identifier="PAYER_X",
            service_code="99213",
            effective_from=date(2026, 1, 1),
            effective_to=date(2025, 1, 1),  # Invalid: to < from
            currency="USD",
            expected_allowed_amount=Decimal("100.00"),
            expected_amount_basis="Schedule",
        )
        isolated_savepoint_session.add(bench)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_contractual_benchmark_effective_dates" in str(exc_info.value)

    def test_chk_underpayment_assessment_no_idr_eligibility(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)

        row = UnderpaymentAssessment(
            assessment_id=uuid4(),
            analysis_id=a02.analysis_id,
            provider_organization_id=org_id,
            assessment_version=1,
            is_latest=True,
            assessment_status="COMPLETED",
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency="USD",
            total_potential_underpayment=Decimal("50.00"),
            summary="Invalid assessment with IDR eligibility",
            federal_idr_eligibility_assessed=True,  # Invalid: must be FALSE
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(row)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_underpayment_assessment_no_idr_eligibility" in str(exc_info.value)

    def test_chk_underpayment_assessment_currency_integrity(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)

        row = UnderpaymentAssessment(
            assessment_id=uuid4(),
            analysis_id=a02.analysis_id,
            provider_organization_id=org_id,
            assessment_version=1,
            is_latest=True,
            assessment_status="COMPLETED",
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency=None,  # Invalid: non-null total requires non-null currency
            total_potential_underpayment=Decimal("50.00"),
            summary="Missing currency assessment",
            federal_idr_eligibility_assessed=False,
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(row)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_underpayment_assessment_currency_integrity" in str(exc_info.value)

    def test_chk_underpayment_assessment_analysis_fk_enforced(
        self, isolated_savepoint_session: Session
    ) -> None:
        non_existent_analysis_id = uuid4()
        row = UnderpaymentAssessment(
            assessment_id=uuid4(),
            analysis_id=non_existent_analysis_id,
            provider_organization_id=uuid4(),
            assessment_version=1,
            is_latest=True,
            assessment_status="COMPLETED",
            analysis_version=1,
            source_snapshot_hash="b" * 64,
            currency="USD",
            total_potential_underpayment=Decimal("0.00"),
            summary="Dangling foreign key assessment",
            federal_idr_eligibility_assessed=False,
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(row)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "fk_underpayment_assessment_analysis" in str(exc_info.value)

    def test_chk_underpayment_assessment_version_unique(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)

        row1 = UnderpaymentAssessment(
            assessment_id=uuid4(),
            analysis_id=a02.analysis_id,
            provider_organization_id=org_id,
            assessment_version=1,
            is_latest=True,
            assessment_status="COMPLETED",
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency="USD",
            total_potential_underpayment=Decimal("10.00"),
            summary="First version",
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(row1)
        isolated_savepoint_session.flush()

        row2 = UnderpaymentAssessment(
            assessment_id=uuid4(),
            analysis_id=a02.analysis_id,
            provider_organization_id=org_id,
            assessment_version=1,  # Duplicate version for same analysis_id
            is_latest=False,
            assessment_status="COMPLETED",
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency="USD",
            total_potential_underpayment=Decimal("10.00"),
            summary="Conflicting version",
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(row2)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "uq_underpayment_assessment_analysis_version" in str(exc_info.value)

    def test_chk_underpayment_finding_potential_underpayment_completeness(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        assessment_id = uuid4()
        assessment_row = UnderpaymentAssessment(
            assessment_id=assessment_id,
            analysis_id=a02.analysis_id,
            provider_organization_id=org_id,
            assessment_version=1,
            is_latest=True,
            assessment_status="COMPLETED",
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency="USD",
            total_potential_underpayment=Decimal("50.00"),
            summary="Parent assessment",
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(assessment_row)
        isolated_savepoint_session.flush()

        # Incomplete POTENTIAL_UNDERPAYMENT finding: missing benchmark_id and benchmark_version
        finding = UnderpaymentFindingRecord(
            finding_id=uuid4(),
            assessment_id=assessment_id,
            finding_type="POTENTIAL_UNDERPAYMENT",
            evidence_confidence="HIGH",
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            benchmark_id=None,  # Missing
            benchmark_version=None,  # Missing
            currency="USD",
            expected_allowed_amount=Decimal("200.00"),
            actual_allowed_amount=Decimal("150.00"),
            potential_underpayment_amount=Decimal("50.00"),
            explanation="Missing benchmark finding",
        )
        isolated_savepoint_session.add(finding)
        with pytest.raises(IntegrityError) as exc_info:
            isolated_savepoint_session.flush()
        assert "chk_underpayment_finding_potential_underpayment_completeness" in str(exc_info.value)

    def test_chk_underpayment_finding_assessment_fk_cascade(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        assessment_id = uuid4()
        assessment_row = UnderpaymentAssessment(
            assessment_id=assessment_id,
            analysis_id=a02.analysis_id,
            provider_organization_id=org_id,
            assessment_version=1,
            is_latest=True,
            assessment_status="COMPLETED",
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency="USD",
            total_potential_underpayment=Decimal("50.00"),
            summary="Parent assessment",
            assessed_at=datetime.now(timezone.utc),
        )
        isolated_savepoint_session.add(assessment_row)
        isolated_savepoint_session.flush()

        finding_id = uuid4()
        finding = UnderpaymentFindingRecord(
            finding_id=finding_id,
            assessment_id=assessment_id,
            finding_type="PAYMENT_VARIANCE",
            evidence_confidence="MEDIUM",
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            currency="USD",
            actual_allowed_amount=Decimal("150.00"),
            explanation="Variance finding",
        )
        isolated_savepoint_session.add(finding)
        isolated_savepoint_session.flush()

        # Delete assessment
        isolated_savepoint_session.delete(assessment_row)
        isolated_savepoint_session.flush()

        # Child finding must be automatically cascade-deleted
        child = isolated_savepoint_session.execute(
            select(UnderpaymentFindingRecord).where(
                UnderpaymentFindingRecord.finding_id == finding_id
            )
        ).scalar_one_or_none()
        assert child is None


# ============================================================================
# 3. UNDERPAYMENT ASSESSMENT PERSISTENCE TESTS
# ============================================================================

class TestUnderpaymentAssessmentPersistence:
    """Verifies persist_underpayment_assessment against live PostgreSQL."""

    def test_persist_complete_assessment_success(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)

        persisted, is_dup = persist_underpayment_assessment(
            isolated_savepoint_session,
            assessment_response=resp,
        )

        assert is_dup is False
        assert persisted.assessment_id == resp.assessment_id
        assert persisted.analysis_id == a02.analysis_id
        assert persisted.provider_organization_id == org_id
        assert persisted.assessment_version == 1
        assert persisted.is_latest is True
        assert persisted.assessment_status == "COMPLETED"
        assert persisted.total_potential_underpayment == Decimal("100.00")
        assert persisted.currency == "USD"
        assert len(persisted.findings) == 1

    def test_persisted_assessment_totals_and_findings_parity(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        b_id = uuid4()
        finding1 = UnderpaymentFinding(
            finding_id=uuid4(),
            finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
            evidence_confidence=EvidenceConfidence.HIGH,
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            line_number=1,
            benchmark_id=b_id,
            benchmark_version=1,
            currency="USD",
            expected_allowed_amount=Decimal("300.00"),
            actual_allowed_amount=Decimal("200.00"),
            actual_paid_amount=Decimal("150.00"),
            potential_underpayment_amount=Decimal("100.00"),
            explanation="Line 1 underpayment",
        )
        finding2 = UnderpaymentFinding(
            finding_id=uuid4(),
            finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
            evidence_confidence=EvidenceConfidence.MEDIUM,
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            line_number=1,
            currency="USD",
            actual_allowed_amount=Decimal("200.00"),
            actual_paid_amount=Decimal("150.00"),
            explanation="Line 1 variance note",
        )
        resp = _create_assessment_response(
            a02,
            findings=(finding1, finding2),
            limitations=("Contract review pending formal signature",),
        )

        persisted, _ = persist_underpayment_assessment(
            isolated_savepoint_session,
            assessment_response=resp,
        )

        assert persisted.total_potential_underpayment == Decimal("100.00")
        assert persisted.currency == "USD"
        assert persisted.finding_counts == {
            "POTENTIAL_UNDERPAYMENT": 1,
            "PAYMENT_VARIANCE": 1,
            "INSUFFICIENT_EVIDENCE": 0,
        }
        assert persisted.limitations == ["Contract review pending formal signature"]
        assert len(persisted.findings) == 2

    def test_idempotent_duplicate_persistence_no_writes(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)

        p1, is_dup1 = persist_underpayment_assessment(
            isolated_savepoint_session, assessment_response=resp
        )
        assert is_dup1 is False

        # Persist identical response again
        p2, is_dup2 = persist_underpayment_assessment(
            isolated_savepoint_session, assessment_response=resp
        )
        assert is_dup2 is True
        assert p2.assessment_id == p1.assessment_id
        assert p2.assessment_version == 1

        # Confirm exactly one record exists in database
        total_rows = isolated_savepoint_session.execute(
            select(UnderpaymentAssessment).where(
                UnderpaymentAssessment.analysis_id == a02.analysis_id
            )
        ).scalars().all()
        assert len(total_rows) == 1

    def test_material_change_increments_assessment_version(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp1 = _create_assessment_response(a02)
        p1, _ = persist_underpayment_assessment(
            isolated_savepoint_session, assessment_response=resp1
        )
        assert p1.assessment_version == 1
        assert p1.is_latest is True

        # Create version 2 with updated finding amounts
        finding_v2 = UnderpaymentFinding(
            finding_id=uuid4(),
            finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
            evidence_confidence=EvidenceConfidence.HIGH,
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            line_number=1,
            benchmark_id=uuid4(),
            benchmark_version=1,
            currency="USD",
            expected_allowed_amount=Decimal("350.00"),  # Changed from 250
            actual_allowed_amount=Decimal("150.00"),
            actual_paid_amount=Decimal("100.00"),
            potential_underpayment_amount=Decimal("200.00"),  # Changed from 100
            explanation="Re-evaluated with updated contractual benchmark",
        )
        resp2 = _create_assessment_response(a02, findings=(finding_v2,))

        p2, is_dup2 = persist_underpayment_assessment(
            isolated_savepoint_session, assessment_response=resp2
        )
        assert is_dup2 is False
        assert p2.assessment_version == 2
        assert p2.is_latest is True

        # Refresh p1 from session
        isolated_savepoint_session.refresh(p1)
        assert p1.is_latest is False
        assert p1.assessment_version == 1


# ============================================================================
# 4. PROVENANCE AND INTEGRITY TESTS
# ============================================================================

class TestProvenanceAndIntegrity:
    """Verifies strict provenance validation against A02 analysis records."""

    def test_uncompleted_a02_analysis_rejected(
        self, isolated_savepoint_session: Session
    ) -> None:
        dispute_id, dispute_claim_id, line_item_id, adj_id = (
            _seed_isolated_canonical_claim(isolated_savepoint_session)
        )
        failed_a02 = persist_claim_analysis(
            db=isolated_savepoint_session,
            dispute_claim_id=dispute_claim_id,
            analysis_status="FAILED",
        )

        resp = _create_assessment_response(failed_a02)
        with pytest.raises(UnderpaymentProvenanceError, match="status is 'FAILED'"):
            persist_underpayment_assessment(
                isolated_savepoint_session, assessment_response=resp
            )

    def test_mismatched_analysis_version_rejected(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)
        # Manually alter response analysis_version
        resp = resp.model_copy(update={"analysis_version": 99})

        with pytest.raises(UnderpaymentProvenanceError, match="analysis_version mismatch"):
            persist_underpayment_assessment(
                isolated_savepoint_session, assessment_response=resp
            )

    def test_mismatched_snapshot_hash_rejected(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)
        # Alter snapshot hash
        resp = resp.model_copy(update={"source_snapshot_hash": "f" * 64})

        with pytest.raises(UnderpaymentProvenanceError, match="source_snapshot_hash mismatch"):
            persist_underpayment_assessment(
                isolated_savepoint_session, assessment_response=resp
            )

    def test_finding_provenance_mismatch_rejected(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        bad_finding = UnderpaymentFinding(
            finding_id=uuid4(),
            finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
            evidence_confidence=EvidenceConfidence.MEDIUM,
            analysis_id=uuid4(),  # Mismatched analysis_id
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            line_number=1,
            currency="USD",
            actual_allowed_amount=Decimal("150.00"),
            explanation="Mismatched finding analysis id",
        )
        resp = UnderpaymentAssessmentResponse.model_construct(
            assessment_id=uuid4(),
            status=UnderpaymentAssessmentStatus.COMPLETED,
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            findings=(bad_finding,),
            reference_signals=(),
            summary="Mismatched finding analysis id",
            limitations=(),
            assessed_at=datetime.now(timezone.utc),
            federal_idr_eligibility_assessed=False,
        )

        with pytest.raises(UnderpaymentProvenanceError, match=r"analysis_id.*does not match"):
            persist_underpayment_assessment(
                isolated_savepoint_session, assessment_response=resp
            )

    def test_unsupported_decimal_precision_rejected(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        bad_finding = UnderpaymentFinding(
            finding_id=uuid4(),
            finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
            evidence_confidence=EvidenceConfidence.MEDIUM,
            analysis_id=a02.analysis_id,
            analysis_version=a02.analysis_version,
            source_snapshot_hash=a02.source_snapshot_hash,
            line_number=1,
            currency="USD",
            actual_allowed_amount=Decimal("150.005"),  # 3 decimal places (> 2)
            explanation="Fractional cents precision",
        )
        resp = _create_assessment_response(a02, findings=(bad_finding,))

        with pytest.raises(UnderpaymentProvenanceError, match="unsupported scale"):
            persist_underpayment_assessment(
                isolated_savepoint_session, assessment_response=resp
            )


# ============================================================================
# 5. TENANT ISOLATION AND AUTHORIZATION TESTS
# ============================================================================

class TestTenantIsolationAndAuthorization:
    """Verifies authoritative provider ownership and tenant-scoped retrieval."""

    def test_authoritative_provider_resolution_from_canonical_dispute(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, authoritative_org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)

        # Omit provider_organization_id: service must resolve authoritative owner automatically
        persisted, _ = persist_underpayment_assessment(
            isolated_savepoint_session,
            assessment_response=resp,
            provider_organization_id=None,
        )

        assert persisted.provider_organization_id == authoritative_org_id

    def test_matching_caller_organization_succeeds(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, authoritative_org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)

        persisted, _ = persist_underpayment_assessment(
            isolated_savepoint_session,
            assessment_response=resp,
            provider_organization_id=authoritative_org_id,
        )

        assert persisted.provider_organization_id == authoritative_org_id

    def test_mismatched_caller_organization_raises_tenant_mismatch(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, authoritative_org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)
        foreign_org_id = uuid4()

        with pytest.raises(TenantMismatchError, match="does not match authoritative A02 claim owner"):
            persist_underpayment_assessment(
                isolated_savepoint_session,
                assessment_response=resp,
                provider_organization_id=foreign_org_id,
            )

    def test_tenant_scoped_retrieval_by_id(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, authoritative_org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)
        persisted, _ = persist_underpayment_assessment(
            isolated_savepoint_session, assessment_response=resp
        )

        # Authorized tenant retrieves record successfully
        found = get_underpayment_assessment_by_id(
            isolated_savepoint_session,
            assessment_id=persisted.assessment_id,
            authorized_organization_id=authoritative_org_id,
        )
        assert found is not None
        assert found.assessment_id == persisted.assessment_id

        # Unauthorized tenant returns None
        foreign_org_id = uuid4()
        unauthorized = get_underpayment_assessment_by_id(
            isolated_savepoint_session,
            assessment_id=persisted.assessment_id,
            authorized_organization_id=foreign_org_id,
        )
        assert unauthorized is None

    def test_tenant_scoped_retrieval_latest(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, authoritative_org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)
        resp = _create_assessment_response(a02)
        persisted, _ = persist_underpayment_assessment(
            isolated_savepoint_session, assessment_response=resp
        )

        # Authorized tenant retrieves latest record
        latest = get_latest_assessment_for_analysis(
            isolated_savepoint_session,
            analysis_id=a02.analysis_id,
            authorized_organization_id=authoritative_org_id,
        )
        assert latest is not None
        assert latest.assessment_id == persisted.assessment_id

        # Unauthorized tenant returns None
        foreign_org_id = uuid4()
        unauthorized = get_latest_assessment_for_analysis(
            isolated_savepoint_session,
            analysis_id=a02.analysis_id,
            authorized_organization_id=foreign_org_id,
        )
        assert unauthorized is None


# ============================================================================
# 6. TRANSACTIONS AND SAVEPOINTS TESTS
# ============================================================================

class TestTransactionsAndSavepoints:
    """Verifies nested savepoint isolation and caller transaction ownership."""

    def test_savepoint_rollback_on_failure_preserves_outer_transaction(
        self, isolated_savepoint_session: Session
    ) -> None:
        a02, org_id = _seed_canonical_a02_analysis(isolated_savepoint_session)

        # Provoke UnderpaymentProvenanceError by providing an incompatible snapshot hash
        resp = _create_assessment_response(a02)
        resp = resp.model_copy(update={"source_snapshot_hash": "f" * 64})

        with pytest.raises(UnderpaymentProvenanceError, match=r"source_snapshot_hash mismatch"):
            persist_underpayment_assessment(
                isolated_savepoint_session, assessment_response=resp
            )

        # The caller's outer transaction must remain viable (not aborted)
        # We can still execute queries without InFailedSqlTransaction error
        viable_check = isolated_savepoint_session.execute(
            select(ClaimAnalysis).where(ClaimAnalysis.analysis_id == a02.analysis_id)
        ).scalar_one_or_none()
        assert viable_check is not None
        assert viable_check.analysis_id == a02.analysis_id

    def test_caller_transaction_rollback_cleans_up_assessment(
        self, isolated_pg_engine: Engine
    ) -> None:
        """Verify that rolling back caller outer transaction cleanly removes persisted assessment."""
        conn = isolated_pg_engine.connect()
        trans = conn.begin()
        session = Session(bind=conn)
        try:
            a02, org_id = _seed_canonical_a02_analysis(session)
            resp = _create_assessment_response(a02)
            persisted, _ = persist_underpayment_assessment(
                session, assessment_response=resp
            )
            assessment_id = persisted.assessment_id

            # Roll back caller outer transaction
            trans.rollback()

            # In a new connection/session, verify no records persisted
            with isolated_pg_engine.connect() as check_conn:
                check_session = Session(bind=check_conn)
                record = check_session.execute(
                    select(UnderpaymentAssessment).where(
                        UnderpaymentAssessment.assessment_id == assessment_id
                    )
                ).scalar_one_or_none()
                assert record is None
        finally:
            session.close()
            conn.close()


# ============================================================================
# 7. CONCURRENCY AND ADVISORY LOCKS TESTS
# ============================================================================

class TestConcurrencyAndAdvisoryLocks:
    """
    Verifies PostgreSQL transaction-scoped advisory locks using independent sessions
    and explicit database lock verification without sleep-based heuristics.
    """

    def test_analysis_advisory_lock_mutual_exclusion(
        self, isolated_pg_engine: Engine
    ) -> None:
        """
        Verify that pg_advisory_xact_lock acquired in session 1 blocks session 2,
        demonstrated via pg_try_advisory_xact_lock returning False.
        """
        analysis_id = uuid4()
        lock_bytes = hashlib.sha256(
            b"a03_underpayment_assessment:" + analysis_id.bytes
        ).digest()[:8]
        lock_key = int.from_bytes(lock_bytes, byteorder="big", signed=True)

        conn1 = isolated_pg_engine.connect()
        trans1 = conn1.begin()
        session1 = Session(bind=conn1)

        conn2 = isolated_pg_engine.connect()
        trans2 = conn2.begin()
        session2 = Session(bind=conn2)

        try:
            # Session 1 acquires the transaction-level advisory lock
            _acquire_analysis_advisory_lock(session1, analysis_id)

            # Session 2 attempts non-blocking try-lock on the identical key
            acquired_by_s2 = session2.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar_one()

            # Must return False because session 1 exclusively holds the lock
            assert acquired_by_s2 is False

            # Session 1 commits/releases transaction
            trans1.commit()

            # Now session 2 attempts try-lock again in a fresh transaction
            trans2.rollback()
            trans2 = conn2.begin()
            acquired_after_release = session2.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar_one()

            # Must return True now that session 1 released the lock
            assert acquired_after_release is True
        finally:
            session1.close()
            session2.close()
            trans1.rollback()
            trans2.rollback()
            conn1.close()
            conn2.close()

    def test_concurrent_different_analysis_ids_do_not_block(
        self, isolated_pg_engine: Engine
    ) -> None:
        """Verify that locks on distinct analysis_ids do not conflict."""
        analysis_id_1 = uuid4()
        analysis_id_2 = uuid4()

        lock_bytes_2 = hashlib.sha256(
            b"a03_underpayment_assessment:" + analysis_id_2.bytes
        ).digest()[:8]
        lock_key_2 = int.from_bytes(lock_bytes_2, byteorder="big", signed=True)

        conn1 = isolated_pg_engine.connect()
        trans1 = conn1.begin()
        session1 = Session(bind=conn1)

        conn2 = isolated_pg_engine.connect()
        trans2 = conn2.begin()
        session2 = Session(bind=conn2)

        try:
            # Session 1 locks analysis 1
            _acquire_analysis_advisory_lock(session1, analysis_id_1)

            # Session 2 tries to lock analysis 2
            acquired_by_s2 = session2.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key_2},
            ).scalar_one()

            # Distinct analysis IDs must NOT block
            assert acquired_by_s2 is True
        finally:
            session1.close()
            session2.close()
            trans1.rollback()
            trans2.rollback()
            conn1.close()
            conn2.close()

    def test_concurrent_duplicate_persistence_resolves_idempotently(
        self, isolated_pg_engine: Engine
    ) -> None:
        """
        Verify that two sequential/concurrent transactions attempting to persist the
        identical assessment resolve cleanly without unique constraint violations.
        """
        # Step 1: Pre-seed canonical A02 analysis in a committed transaction
        setup_conn = isolated_pg_engine.connect()
        setup_trans = setup_conn.begin()
        setup_session = Session(bind=setup_conn)
        try:
            a02, org_id = _seed_canonical_a02_analysis(setup_session)
            resp = _create_assessment_response(a02)
            setup_trans.commit()
        finally:
            setup_session.close()
            setup_conn.close()

        # Step 2: Concurrent persistence attempts from two independent sessions
        results = [None, None]
        errors = [None, None]

        def _worker(worker_idx: int) -> None:
            conn = isolated_pg_engine.connect()
            trans = conn.begin()
            sess = Session(bind=conn)
            try:
                res = persist_underpayment_assessment(sess, assessment_response=resp)
                trans.commit()
                results[worker_idx] = res
            except Exception as exc:
                trans.rollback()
                errors[worker_idx] = exc
            finally:
                sess.close()
                conn.close()

        t1 = threading.Thread(target=_worker, args=(0,))
        t2 = threading.Thread(target=_worker, args=(1,))

        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert errors[0] is None, f"Worker 0 failed: {errors[0]}"
        assert errors[1] is None, f"Worker 1 failed: {errors[1]}"

        # Exactly one worker created the row, and the other worker detected it idempotently
        is_dup_flags = sorted([results[0][1], results[1][1]])
        assert is_dup_flags == [False, True]


def test_postgres_service_b6_to_persisted_a02_and_explicit_a03(
    isolated_savepoint_session: Session,
) -> None:
    """Exercise artifact, reviewed associations, B6 evidence, A02 and A03 in PostgreSQL."""
    session = isolated_savepoint_session
    raw_bytes = (
        "ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260101*1200*^*00501*000000001*0*T*:~"
        "GS*HP*SENDER*RECEIVER*20260101*1200*1*X*005010X221A1~"
        "ST*835*0001*005010X221A1~"
        "BPR*I*100.00*C*CHK************20260101~"
        "TRN*1*B6-TEST-1*1999999999~"
        "N1*PR*Synthetic Integration Payer*XV*SYNTH-PAYER-1~"
        "N1*PE*Synthetic Integration Provider*XX*SYNTH-NPI-1~"
        "CLP*TEST-CLAIM-1*1*150.00*100.00*20.00*CI*PAY-CLM-1~"
        "SVC*HC:99213*150.00*100.00~"
        "DTM*472*20260115~"
        "AMT*B6*125.50~"
        "SE*10*0001~GE*1*1~IEA*1*000000001~"
    ).encode("ascii")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    artifact_id = uuid4()
    session.add(
        RemittanceArtifactRecord(
            artifact_id=artifact_id,
            storage_key=f"integration/{artifact_id}.x12",
            content_sha256=digest,
            access_policy_id="provider-tenant-isolated",
            retention_policy_id="remittance-7y",
            uploaded_by_client_id="a02-b6-integration-test",
            created_at=datetime.now(timezone.utc),
        )
    )

    payer_org_id = uuid4()
    session.execute(
        text(
            "INSERT INTO public.organization "
            "(organization_id, organization_name, organization_type) "
            "VALUES (:oid, 'Synthetic Integration Payer', 'PAYER')"
        ),
        {"oid": payer_org_id},
    )
    _, claim_id, line_id, _ = _seed_isolated_canonical_claim(
        session,
        billed=Decimal("150.00"),
        allowed=Decimal("125.50"),
        paid=Decimal("100.00"),
    )
    provider_org_id = session.execute(
        text(
            "SELECT d.organization_id FROM public.dispute_claim c "
            "JOIN public.dispute_case d ON d.dispute_id = c.dispute_id "
            "WHERE c.dispute_claim_id = :claim_id"
        ),
        {"claim_id": claim_id},
    ).scalar_one()
    session.execute(
        text(
            "UPDATE public.dispute_case SET opposing_organization_id = :payer "
            "WHERE dispute_id = (SELECT dispute_id FROM public.dispute_claim "
            "WHERE dispute_claim_id = :claim_id)"
        ),
        {"payer": payer_org_id, "claim_id": claim_id},
    )
    session.execute(
        text(
            "UPDATE public.dispute_claim SET payer_claim_identifier = 'PAY-CLM-1' "
            "WHERE dispute_claim_id = :claim_id"
        ),
        {"claim_id": claim_id},
    )
    session.execute(
        text(
            "UPDATE public.dispute_line_item SET service_date = :service_date "
            "WHERE line_item_id = :line_id"
        ),
        {"service_date": date(2026, 1, 15), "line_id": line_id},
    )

    # The reviewer decisions are persisted audit events, scoped to this tenant.
    associations = (
        ("PAYER", str(payer_org_id), "SYNTH-PAYER-1", "XV", None, None),
        ("PROVIDER", str(provider_org_id), "SYNTH-NPI-1", "XX", None, None),
        ("CLP", str(claim_id), None, None, "0001:CLP:8", None),
        ("SVC", str(line_id), None, None, "0001:CLP:8:SVC:1", 1),
    )
    # Segment ordinals are source-derived; CLP is ordinal 8 in this artifact.
    for association_type, target_id, raw_id, qualifier, occurrence_id, service_ordinal in associations:
        proposal_id = uuid4()
        details = {
            "decision_id": str(uuid4()),
            "proposal_id": str(proposal_id),
            "artifact_id": str(artifact_id),
            "association_type": association_type,
            "decision": "APPROVED",
            "target_id": target_id,
            "target_type": "CANONICAL" if association_type == "CLP" else None,
            "tenant_provider_organization_id": str(provider_org_id),
            "provider_organization_id": str(provider_org_id),
            "reviewer_email": "integration-reviewer@example.invalid",
            "raw_identifier": raw_id,
            "raw_identifier_qualifier": qualifier,
            "occurrence_id": occurrence_id,
            "service_ordinal": service_ordinal,
            "decided_at": datetime.now(timezone.utc).isoformat(),
            "canonical_evidence_created": False,
            "semantic_verification_status": "UNVERIFIED",
        }
        session.add(
            AppAuthAuditEvent(
                event_id=uuid4(),
                organization_id=provider_org_id,
                resource_id=proposal_id,
                outcome="SUCCESS",
                event_type="REMITTANCE_ASSOCIATION_DECIDED",
                occurred_at=datetime.now(timezone.utc),
                details=details,
            )
        )
    session.flush()

    integrated = integrate_reviewed_remittance_to_canonical(
        session,
        artifact_id=artifact_id,
        provider_organization_id=provider_org_id,
        authenticated_client_id="a02-b6-integration-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=raw_bytes,
    )
    assert integrated.status == "INTEGRATED"

    adjudication = session.scalars(
        select(RemittanceAdjudicationRecord).where(
            RemittanceAdjudicationRecord.batch_id == integrated.batch_id
        )
    ).one()
    line_evidence = adjudication.evidence_payload["service_lines"][0][
        "payer_reported_allowed_amount"
    ]
    assert Decimal(line_evidence["amount"]) == Decimal("125.50")
    assert line_evidence["raw_value"] == "125.50"
    assert line_evidence["source_ref"]["segment_id"] == "AMT"
    assert line_evidence["source_ref"]["scope"] == "SERVICE_LINE"
    assert line_evidence["source_ref"]["segment_ordinal"] == 11
    assert line_evidence["source_ref"]["transaction_control_number"] == "0001"
    assert line_evidence["source_ref"]["raw_value"] == "125.50"

    # Persist a completed A02 analysis after canonical remittance integration.
    financial, consistency, remittance, segmentation, anomaly = _run_phase1_and_phase2(
        session,
        claim_id_str=str(claim_id),
        billed=Decimal("150.00"),
        allowed=Decimal("125.50"),
        paid=Decimal("100.00"),
    )
    a02 = persist_claim_analysis(
        db=session,
        dispute_claim_id=claim_id,
        financial=financial,
        consistency=consistency,
        remittance=remittance,
        segmentation=segmentation,
        anomaly=anomaly,
    )
    persisted_a02 = get_analysis_by_id(session, a02.analysis_id)
    assert persisted_a02 is not None
    exact_snapshot = get_a02_analysis_snapshot(session, analysis_id=a02.analysis_id)
    assert exact_snapshot is not None
    assert exact_snapshot.analysis_id == a02.analysis_id
    assert exact_snapshot.analysis_version == a02.analysis_version
    assert exact_snapshot.source_snapshot_hash == a02.source_snapshot_hash
    active = exact_snapshot.source_snapshot["accepted_remittance"]["active_adjudications"]
    persisted_line_allowed = active[0]["adjudication"]["evidence"]["service_lines"][0][
        "payer_reported_allowed_amount"
    ]
    assert persisted_line_allowed["amount"] == "125.50"
    assert persisted_line_allowed["source_ref"]["segment_id"] == "AMT"

    # Explicit A03 invocation reads the persisted analysis by ID and never recalculates A02.
    response = UnderpaymentService(
        benchmark_repository=InMemoryContractualBenchmarkRepository()
    ).assess_by_analysis_id(
        session,
        analysis_id=a02.analysis_id,
        include_puf_references=False,
    )
    assert response.analysis_id == a02.analysis_id
    assert response.analysis_version == a02.analysis_version
    assert response.source_snapshot_hash == a02.source_snapshot_hash
    assessment, _ = persist_underpayment_assessment(
        session,
        assessment_response=response,
        provider_organization_id=provider_org_id,
    )
    retrieved_assessment = get_underpayment_assessment_by_id(
        session,
        assessment_id=assessment.assessment_id,
        authorized_organization_id=provider_org_id,
    )
    assert retrieved_assessment is not None
    assert retrieved_assessment.analysis_id == a02.analysis_id
    assert retrieved_assessment.analysis_version == a02.analysis_version
    assert retrieved_assessment.source_snapshot_hash == a02.source_snapshot_hash
