"""
Unit tests for A03 Underpayment Service.

Verifies:
- Successful end-to-end service orchestration without recalculating A02 financials.
- Missing A02 analysis handling (UnderpaymentAnalysisNotFoundError).
- Invalid/non-completed A02 snapshot handling (UnderpaymentSnapshotInvalidError).
- Missing contractual benchmarks leading cleanly to INSUFFICIENT_DATA status.
- Ambiguous contractual benchmarks handled safely without arbitrary selection.
- PUF-only contextual reference integration without promoting to contractual underpayment.
- Exact source binding and provenance preservation.
- Non-assessment of Federal IDR eligibility (belonging strictly to A05).
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4
import pytest

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    build_staged_source_snapshot,
    canonicalize_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import (
    InMemoryContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import (
    UnderpaymentAnalysisNotFoundError,
    UnderpaymentService,
    UnderpaymentServiceError,
    UnderpaymentSnapshotInvalidError,
    assess_claim_underpayment,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    A02AnalysisSnapshot,
    A02LineAnalysisSnapshot,
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    BenchmarkSourceType,
    BenchmarkVerificationStatus,
    UnderpaymentAssessmentStatus,
    UnderpaymentFindingType,
    VerifiedContractBenchmark,
)


def _make_staged_snapshot_with_remittance(
    *,
    claim_id: str | None = None,
    payer_id: str = "payer-001",
    service_code: str = "99213",
    service_date: str = "2026-10-15",
    allowed_amount: str = "150.00",
    paid_amount: str = "120.00",
) -> tuple[dict, str, str]:
    c_id = claim_id or str(uuid4())
    claim_row = {
        "intake_id": c_id,
        "source_system": "ehr",
        "source_claim_id": "claim-101",
        "claim_type": "professional",
        "claim_status": "active",
        "payer_organization_id": payer_id,
        "billed_amount": "250.00",
        "allowed_amount": allowed_amount,
        "paid_amount": paid_amount,
        "currency": "USD",
        "intake_status": "READY_FOR_REVIEW",
    }
    line_rows = [
        {
            "intake_line_id": str(uuid4()),
            "line_number": 1,
            "service_code_system": "CPT",
            "service_code": service_code,
            "service_date": service_date,
            "units": "1",
            "source_net_amount": "250.00",
            "currency": "USD",
        }
    ]

    adj = {
        "matching": {
            "status": "MATCHED",
            "acceptance_status": "ACCEPTED",
            "accepted_target": {"source_type": "STAGED", "claim_intake_id": c_id},
        },
        "transaction": {
            "transaction_id": "TXN-01",
            "transaction_control_number": "TCN-01",
            "payment_amount": paid_amount,
        },
        "batch": {"batch_id": "BATCH-01"},
        "adjudication": {
            "adjudication_id": "ADJ-01",
            "active_for_payment": True,
            "lineage_validation": {"status": "VALIDATED"},
            "evidence": {
                "service_lines": [
                    {
                        "service_line_adjudication_id": "SL-01",
                        "service_identifier": {"procedure_code": service_code, "modifiers": []},
                        "dates": [{"qualifier": "472", "value": service_date}],
                        "payer_reported_allowed_amount": {
                            "amount": allowed_amount,
                            "currency": "USD",
                            "basis": "REPORTED",
                            "source_ref": {
                                "scope": "SERVICE_LINE",
                                "artifact_id": "art-1",
                                "segment_id": "SVC",
                                "segment_ordinal": 1,
                                "transaction_control_number": "TCN-01",
                            },
                        },
                        "payer_paid_amount": {
                            "amount": paid_amount,
                            "currency": "USD",
                            "basis": "REPORTED",
                            "source_ref": {
                                "scope": "SERVICE_LINE",
                                "artifact_id": "art-1",
                                "segment_id": "SVC",
                                "segment_ordinal": 1,
                                "transaction_control_number": "TCN-01",
                            },
                        },
                    }
                ]
            },
        },
    }

    raw_snapshot = build_staged_source_snapshot(claim_row, line_rows)
    raw_snapshot["accepted_remittance"] = {
        "version": 1,
        "adjudications": [adj],
        "active_adjudications": [adj],
        "excluded_evidence": [],
    }

    return canonicalize_snapshot(raw_snapshot)


def _make_a02_snapshot(
    *,
    analysis_id=None,
    allowed_amount="150.00",
    paid_amount="120.00",
    status="COMPLETED",
) -> A02AnalysisSnapshot:
    a_id = analysis_id or uuid4()
    norm_snap, canon_text, digest = _make_staged_snapshot_with_remittance(
        allowed_amount=allowed_amount,
        paid_amount=paid_amount,
    )

    return A02AnalysisSnapshot(
        analysis_id=a_id,
        analysis_version=1,
        is_latest=True,
        analysis_status=status,
        source_snapshot=norm_snap,
        source_snapshot_canonical=canon_text,
        source_snapshot_hash=digest,
        currency="USD",
        currency_consistent=True,
        header_billed_amount=Decimal("250.00"),
        header_allowed_amount=Decimal(allowed_amount),
        header_paid_amount=Decimal(paid_amount),
        effective_billed_amount=Decimal("250.00"),
        effective_billed_source="HEADER",
        effective_allowed_amount=Decimal(allowed_amount),
        effective_allowed_source="HEADER",
        effective_paid_amount=Decimal(paid_amount),
        effective_paid_source="HEADER",
        total_disallowed_amount=Decimal("100.00"),
        total_disputed_amount=Decimal("130.00"),
        is_remittance_reconciled=True,
        data_completeness="COMPLETE",
        consistency_status="CONSISTENT",
        remittance_status="REMITTANCE_VERIFIED",
        created_at=datetime.now(timezone.utc),
        lines=(
            A02LineAnalysisSnapshot(
                line_analysis_id=uuid4(),
                analysis_id=a_id,
                line_number=1,
                currency="USD",
                billed_amount=Decimal("250.00"),
                allowed_amount=Decimal(allowed_amount),
                paid_amount=Decimal(paid_amount),
                disallowed_amount=Decimal("100.00"),
                disputed_amount=Decimal("130.00"),
            ),
        ),
    )


def test_successful_orchestration_with_underpayment():
    snapshot = _make_a02_snapshot(allowed_amount="150.00", paid_amount="120.00")

    # Contractual benchmark expected allowed: $200.00 > actual allowed $150.00 -> $50.00 underpayment
    benchmark = VerifiedContractBenchmark(
        benchmark_id=uuid4(),
        benchmark_version=1,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=uuid4(),
        source_document_hash="b" * 64,
        payer_identifier="payer-001",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )

    repo = InMemoryContractualBenchmarkRepository([benchmark])
    service = UnderpaymentService(benchmark_repository=repo)

    response = service.assess_snapshot(snapshot)

    assert response.status == UnderpaymentAssessmentStatus.COMPLETED
    assert response.analysis_id == snapshot.analysis_id
    assert response.analysis_version == snapshot.analysis_version
    assert response.source_snapshot_hash == snapshot.source_snapshot_hash
    assert response.federal_idr_eligibility_assessed is False

    assert len(response.findings) == 1
    finding = response.findings[0]
    assert finding.finding_type == UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT
    assert finding.line_number == 1
    assert finding.expected_allowed_amount == Decimal("200.00")
    assert finding.actual_allowed_amount == Decimal("150.00")
    assert finding.potential_underpayment_amount == Decimal("50.00")


def test_missing_snapshot_raises_not_found():
    mock_db = MagicMock()
    mock_db.scalars.return_value.one_or_none.return_value = None

    service = UnderpaymentService()
    missing_id = uuid4()

    with pytest.raises(UnderpaymentAnalysisNotFoundError, match=str(missing_id)):
        service.assess_by_analysis_id(mock_db, analysis_id=missing_id)


def test_invalid_snapshot_non_completed_status():
    # Attempting to assess an analysis that is not COMPLETED
    snapshot_dict = _make_a02_snapshot().model_dump(mode="python")
    snapshot_dict["analysis_status"] = "FAILED"

    service = UnderpaymentService()
    with pytest.raises(UnderpaymentSnapshotInvalidError, match="COMPLETED"):
        service.assess_snapshot(snapshot_dict)


def test_missing_contractual_benchmarks_produces_insufficient_data():
    snapshot = _make_a02_snapshot()

    # Empty benchmark repository
    empty_repo = InMemoryContractualBenchmarkRepository([])
    service = UnderpaymentService(benchmark_repository=empty_repo)

    response = service.assess_snapshot(snapshot)

    assert response.status == UnderpaymentAssessmentStatus.INSUFFICIENT_DATA
    assert len(response.findings) == 1
    finding = response.findings[0]
    assert finding.finding_type == UnderpaymentFindingType.INSUFFICIENT_EVIDENCE
    assert finding.potential_underpayment_amount is None
    assert "benchmark" in finding.explanation.lower()


def test_ambiguous_benchmarks_produces_insufficient_data():
    snapshot = _make_a02_snapshot()

    # Two conflicting benchmarks for same code/payer
    b1 = VerifiedContractBenchmark(
        benchmark_id=uuid4(),
        benchmark_version=1,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=uuid4(),
        source_document_hash="1" * 64,
        payer_identifier="payer-001",
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        currency="USD",
        expected_allowed_amount=Decimal("180.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )
    b2 = VerifiedContractBenchmark(
        benchmark_id=uuid4(),
        benchmark_version=1,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=uuid4(),
        source_document_hash="2" * 64,
        payer_identifier="payer-001",
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        currency="USD",
        expected_allowed_amount=Decimal("195.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )

    repo = InMemoryContractualBenchmarkRepository([b1, b2])
    service = UnderpaymentService(benchmark_repository=repo)

    response = service.assess_snapshot(snapshot)

    assert response.status == UnderpaymentAssessmentStatus.INSUFFICIENT_DATA
    assert len(response.findings) == 1
    assert response.findings[0].finding_type == UnderpaymentFindingType.INSUFFICIENT_EVIDENCE
    assert any("ambiguous" in lim.lower() for lim in response.limitations)


def test_puf_only_context_preserves_reference_without_contractual_underpayment():
    snapshot = _make_a02_snapshot()

    puf_signal = BenchmarkReferenceSignal(
        reference_id=uuid4(),
        reference_type=BenchmarkReferenceType.CMS_PUF,
        service_code="99213",
        currency="USD",
        reference_amount=Decimal("190.00"),
        source_description="CMS PUF QPA Median Reference",
    )

    empty_repo = InMemoryContractualBenchmarkRepository([])
    service = UnderpaymentService(benchmark_repository=empty_repo)

    response = service.assess_snapshot(
        snapshot,
        reference_signals=[puf_signal],
    )

    # Status must be INSUFFICIENT_DATA, NOT COMPLETED or UNDERPAYMENT
    assert response.status == UnderpaymentAssessmentStatus.INSUFFICIENT_DATA
    assert len(response.reference_signals) == 1
    assert response.reference_signals[0].reference_id == puf_signal.reference_id

    # Finding remains INSUFFICIENT_EVIDENCE: PUF is never proof of contractual underpayment
    finding = response.findings[0]
    assert finding.finding_type == UnderpaymentFindingType.INSUFFICIENT_EVIDENCE
    assert finding.potential_underpayment_amount is None


def test_exact_source_binding_and_provenance():
    snapshot = _make_a02_snapshot()
    service = UnderpaymentService(benchmark_repository=InMemoryContractualBenchmarkRepository([]))

    response = service.assess_snapshot(snapshot)

    assert response.analysis_id == snapshot.analysis_id
    assert response.analysis_version == snapshot.analysis_version
    assert response.source_snapshot_hash == snapshot.source_snapshot_hash

    for f in response.findings:
        assert f.analysis_id == snapshot.analysis_id
        assert f.analysis_version == snapshot.analysis_version
        assert f.source_snapshot_hash == snapshot.source_snapshot_hash


def test_proof_a02_financials_not_recalculated():
    snapshot = _make_a02_snapshot()

    # Capture original A02 values
    original_billed = snapshot.header_billed_amount
    original_allowed = snapshot.effective_allowed_amount
    original_paid = snapshot.effective_paid_amount

    service = UnderpaymentService()
    response = service.assess_snapshot(snapshot)

    # Snapshot values must be identical and unmutated
    assert snapshot.header_billed_amount == original_billed
    assert snapshot.effective_allowed_amount == original_allowed
    assert snapshot.effective_paid_amount == original_paid


def test_federal_idr_eligibility_remains_unassessed():
    snapshot = _make_a02_snapshot()
    service = UnderpaymentService()
    response = service.assess_snapshot(snapshot)

    assert response.federal_idr_eligibility_assessed is False


def test_missing_production_repository_configuration(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(
        UnderpaymentServiceError,
        match="Production execution requires an explicitly configured ContractualBenchmarkRepository",
    ):
        UnderpaymentService()

    # Supplying a repository explicitly in production succeeds
    repo = InMemoryContractualBenchmarkRepository()
    service = UnderpaymentService(benchmark_repository=repo)
    assert service.benchmark_repository is repo


def test_provider_specific_benchmark_matching_behavior():
    snapshot = _make_a02_snapshot(allowed_amount="150.00")

    # 1. Register a provider-specific benchmark (provider_identifier="PROV-999")
    prov_specific_benchmark = VerifiedContractBenchmark(
        benchmark_id=uuid4(),
        benchmark_version=1,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=uuid4(),
        source_document_hash="c" * 64,
        payer_identifier="payer-001",
        provider_identifier="PROV-999",
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )

    repo = InMemoryContractualBenchmarkRepository([prov_specific_benchmark])
    service = UnderpaymentService(benchmark_repository=repo)

    # Because A02 snapshot does not contain provider identity, A03 queries with provider_identifier=None.
    # The provider-specific benchmark must NOT be matched without provider provenance.
    response = service.assess_snapshot(snapshot)
    assert response.status == UnderpaymentAssessmentStatus.INSUFFICIENT_DATA
    assert response.findings[0].finding_type == UnderpaymentFindingType.INSUFFICIENT_EVIDENCE
    assert response.findings[0].potential_underpayment_amount is None

    # 2. Add a payer-wide benchmark (provider_identifier=None)
    payer_wide_benchmark = prov_specific_benchmark.model_copy(
        update={
            "benchmark_id": uuid4(),
            "provider_identifier": None,
        }
    )
    repo.add_benchmark(payer_wide_benchmark)

    # Now the payer-wide benchmark is matched
    response2 = service.assess_snapshot(snapshot)
    assert response2.status == UnderpaymentAssessmentStatus.COMPLETED
    assert response2.findings[0].finding_type == UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT
    assert response2.findings[0].potential_underpayment_amount == Decimal("50.00")


def test_invalid_canonical_snapshot_hash_fails_integrity():
    snapshot = _make_a02_snapshot()
    # Tamper with snapshot hash
    tampered_snapshot = snapshot.model_copy(
        update={"source_snapshot_hash": "0" * 64}
    )

    service = UnderpaymentService()
    with pytest.raises(UnderpaymentSnapshotInvalidError, match="source_snapshot_hash mismatch"):
        service.assess_snapshot(tampered_snapshot)


def test_mismatched_canonical_text_fails_integrity():
    snapshot = _make_a02_snapshot()
    # Tamper with canonical JSON text
    tampered_snapshot = snapshot.model_copy(
        update={"source_snapshot_canonical": '{"tampered": true}'}
    )

    service = UnderpaymentService()
    with pytest.raises(
        UnderpaymentSnapshotInvalidError,
        match="source_snapshot_canonical does not match canonical source_snapshot",
    ):
        service.assess_snapshot(tampered_snapshot)


def test_tampered_source_snapshot_dict_fails_integrity():
    snapshot = _make_a02_snapshot()
    # Tamper with dictionary contents without updating hash/canonical text
    tampered_source = dict(snapshot.source_snapshot)
    tampered_source["unauthorized_field"] = "tampered"
    tampered_snapshot = snapshot.model_copy(
        update={"source_snapshot": tampered_source}
    )

    service = UnderpaymentService()
    with pytest.raises(UnderpaymentSnapshotInvalidError):
        service.assess_snapshot(tampered_snapshot)


def test_puf_retrieval_failure_preserves_deterministic_assessment_with_diagnostics():
    snapshot = _make_a02_snapshot(allowed_amount="150.00")
    benchmark = VerifiedContractBenchmark(
        benchmark_id=uuid4(),
        benchmark_version=1,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=uuid4(),
        source_document_hash="b" * 64,
        payer_identifier="payer-001",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )
    repo = InMemoryContractualBenchmarkRepository([benchmark])

    mock_puf_adapter = MagicMock()
    mock_puf_adapter.get_reference_signals.side_effect = RuntimeError(
        "CMS PUF database connection timeout"
    )

    service = UnderpaymentService(
        benchmark_repository=repo,
        puf_adapter=mock_puf_adapter,
    )
    mock_db = MagicMock()

    # Assessment must NOT raise or abort; deterministic contractual assessment must complete
    response = service.assess_snapshot(
        snapshot,
        db=mock_db,
        include_puf_references=True,
    )

    # 1. Assessment completed deterministically based on contractual benchmark
    assert response.status == UnderpaymentAssessmentStatus.COMPLETED
    assert len(response.findings) == 1
    assert response.findings[0].finding_type == UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT
    assert response.findings[0].potential_underpayment_amount == Decimal("50.00")

    # 2. Reference signals list is empty (failed retrieval omitted contextual signal)
    assert len(response.reference_signals) == 0

    # 3. Diagnostic warning is captured in limitations without swallowing
    assert any(
        "Non-contractual CMS PUF reference retrieval for service code '99213' was unavailable"
        in lim
        and "CMS PUF database connection timeout" in lim
        for lim in response.limitations
    )


def test_fabricated_snapshot_rejected_for_authoritative_assessment(monkeypatch):
    """
    Demonstrate that a caller cannot submit a fabricated snapshot as an authoritative
    production assessment, even if the caller calculates a matching canonical JSON and SHA-256 hash.

    Snapshot integrity (matching hash) != Snapshot authenticity (authoritative database provenance).
    """
    # 1. Caller fabricates a snapshot out of thin air with arbitrary numbers
    fake_analysis_id = uuid4()
    fabricated_source = {
        "snapshot_schema_version": "1.0",
        "source_type": "STAGED_INTAKE",
        "claim": {
            "intake_id": str(uuid4()),
            "source_system": "ehr",
            "source_claim_id": "fabricated-claim-999",
            "payer_organization_id": "payer-001",
            "billed_amount": "5000.00",
            "allowed_amount": "100.00",
            "paid_amount": "80.00",
            "currency": "USD",
        },
        "lines": [
            {
                "intake_line_id": str(uuid4()),
                "line_number": 1,
                "service_code": "99213",
                "service_date": "2026-10-15",
                "units": "1",
                "source_net_amount": "5000.00",
                "currency": "USD",
            }
        ],
        "adjustments": [],
    }
    norm, canon, calculated_hash = canonicalize_snapshot(fabricated_source)

    # Caller constructs a valid-looking snapshot with perfect integrity
    fabricated_snapshot = A02AnalysisSnapshot(
        analysis_id=fake_analysis_id,
        analysis_version=1,
        is_latest=True,
        analysis_status="COMPLETED",
        source_snapshot=norm,
        source_snapshot_canonical=canon,
        source_snapshot_hash=calculated_hash,
        currency="USD",
        currency_consistent=True,
        header_billed_amount=Decimal("5000.00"),
        header_allowed_amount=Decimal("100.00"),
        header_paid_amount=Decimal("80.00"),
        effective_billed_amount=Decimal("5000.00"),
        effective_billed_source="HEADER",
        effective_allowed_amount=Decimal("100.00"),
        effective_allowed_source="HEADER",
        effective_paid_amount=Decimal("80.00"),
        effective_paid_source="HEADER",
        total_disallowed_amount=Decimal("4900.00"),
        total_disputed_amount=Decimal("4920.00"),
        is_remittance_reconciled=True,
        data_completeness="COMPLETE",
        consistency_status="CONSISTENT",
        remittance_status="REMITTANCE_VERIFIED",
        created_at=datetime.now(timezone.utc),
        lines=(),
    )

    repo = InMemoryContractualBenchmarkRepository()
    service = UnderpaymentService(benchmark_repository=repo)

    # Attempt A: In production, caller attempts to submit fabricated snapshot without DB provenance
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(
        UnderpaymentSnapshotInvalidError,
        match="Caller-supplied snapshots cannot be accepted as authoritative production assessments",
    ):
        service.assess_snapshot(fabricated_snapshot)

    # Attempt B: Caller attempts to bypass trust boundary by passing is_authoritative=True directly
    with pytest.raises(TypeError, match="unexpected keyword argument 'is_authoritative'"):
        service.assess_snapshot(fabricated_snapshot, is_authoritative=True)

    # Attempt C: Caller attempts to pass obsolete verify_authenticity flag
    with pytest.raises(TypeError, match="unexpected keyword argument 'verify_authenticity'"):
        service.assess_snapshot(fabricated_snapshot, verify_authenticity=True)

    # Attempt D: In production, caller attempts to invoke via assess_by_analysis_id using fake analysis_id
    mock_db = MagicMock()
    mock_db.scalars.return_value.one_or_none.return_value = None  # Not in DB
    with pytest.raises(UnderpaymentAnalysisNotFoundError, match=str(fake_analysis_id)):
        service.assess_by_analysis_id(mock_db, analysis_id=fake_analysis_id)

    # Attempt E: When analysis exists in DB, assess_by_analysis_id retrieves authoritative record
    real_authentic_snapshot = _make_a02_snapshot(analysis_id=fake_analysis_id)
    persisted_row = MagicMock()
    for attr in (
        "analysis_id",
        "analysis_version",
        "is_latest",
        "analysis_status",
        "source_snapshot",
        "source_snapshot_canonical",
        "source_snapshot_hash",
        "currency",
        "currency_consistent",
        "header_billed_amount",
        "header_allowed_amount",
        "header_paid_amount",
        "effective_billed_amount",
        "effective_billed_source",
        "effective_allowed_amount",
        "effective_allowed_source",
        "effective_paid_amount",
        "effective_paid_source",
        "total_disallowed_amount",
        "total_disputed_amount",
        "is_remittance_reconciled",
        "data_completeness",
        "consistency_status",
        "remittance_status",
        "created_at",
    ):
        setattr(persisted_row, attr, getattr(real_authentic_snapshot, attr))
    persisted_row.line_total_billed_amount = None
    persisted_row.line_total_allowed_amount = None
    persisted_row.line_total_paid_amount = None
    persisted_row.payment_ratio_billed = None
    persisted_row.payment_ratio_allowed = None
    persisted_row.remittance_total_adjustments = None
    persisted_row.remittance_unreconciled_delta = None
    persisted_row.analysis_details = {}
    real_line = real_authentic_snapshot.lines[0]
    line_mock = MagicMock()
    for attr in (
        "line_analysis_id",
        "analysis_id",
        "line_number",
        "currency",
        "billed_amount",
        "allowed_amount",
        "paid_amount",
        "disallowed_amount",
        "disputed_amount",
    ):
        setattr(line_mock, attr, getattr(real_line, attr))
    line_mock.payment_ratio_billed = None
    line_mock.payment_ratio_allowed = None
    line_mock.line_details = {}
    persisted_row.lines = [line_mock]

    mock_db.scalars.return_value.one_or_none.return_value = persisted_row

    authoritative_response = service.assess_by_analysis_id(
        mock_db,
        analysis_id=fake_analysis_id,
        include_puf_references=False,
    )
    assert authoritative_response.analysis_id == fake_analysis_id
    # Authoritative assessment must NOT have the NON_AUTHORITATIVE_SNAPSHOT limitation
    assert not any(
        "NON_AUTHORITATIVE_SNAPSHOT" in lim
        for lim in authoritative_response.limitations
    )


def test_alternative_production_environment_variables_prevent_silent_fallback(monkeypatch):
    """
    Ensure production cannot silently fall back to InMemoryContractualBenchmarkRepository
    when alternative standard deployment variables (ENVIRONMENT, ENV, STAGE) are used.
    """
    # 1. ENVIRONMENT=production
    monkeypatch.setenv("APP_ENV", "development")  # APP_ENV says dev, but deployment says prod
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(
        UnderpaymentServiceError,
        match="Production execution requires an explicitly configured ContractualBenchmarkRepository",
    ):
        UnderpaymentService()

    # 2. ENV=prod
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("ENV", "prod")
    with pytest.raises(
        UnderpaymentServiceError,
        match="Production execution requires an explicitly configured ContractualBenchmarkRepository",
    ):
        UnderpaymentService()

    # 3. STAGE=production
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.setenv("STAGE", "production")
    with pytest.raises(
        UnderpaymentServiceError,
        match="Production execution requires an explicitly configured ContractualBenchmarkRepository",
    ):
        UnderpaymentService()


def test_unrecognized_environment_configuration_fails_closed(monkeypatch):
    """
    Ensure missing or unrecognized environment configuration fails closed outside dev/test.
    """
    monkeypatch.setenv("APP_ENV", "unknown_cloud_env")
    with pytest.raises(
        UnderpaymentServiceError,
        match="Environment configuration 'unknown_cloud_env' is unrecognized. Fail-closed",
    ):
        UnderpaymentService()


def test_explicit_repository_dependency_injection_succeeds_in_all_environments(monkeypatch):
    """
    Explicit dependency injection of ContractualBenchmarkRepository takes precedence
    and succeeds across all environments (production, staging, development).
    """
    repo = InMemoryContractualBenchmarkRepository()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENV", "prod")

    service = UnderpaymentService(benchmark_repository=repo)
    assert service.benchmark_repository is repo


def test_unverified_snapshot_in_test_mode_carries_trust_boundary_limitation():
    """
    Verify that assess_snapshot() evaluated in non-production test mode without database
    provenance clearly attaches an unverified trust boundary notice in limitations.
    """
    snapshot = _make_a02_snapshot()
    service = UnderpaymentService()

    response = service.assess_snapshot(snapshot)

    assert any(
        "NON_AUTHORITATIVE_SNAPSHOT" in lim
        for lim in response.limitations
    )



