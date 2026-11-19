
from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import (
    contractual_benchmark_db_repository as repository_module,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_db_repository import (
    ContractualBenchmarkConflictError,
    DatabaseContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.models.underpayment import (
    ContractualBenchmarkRecord,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    VerifiedContractBenchmark,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def benchmark_data():
    return {
        "benchmark_id": uuid4(),
        "benchmark_version": 1,
        "source_type": "PAYER_CONTRACT",
        "verification_status": "VERIFIED",
        "source_document_id": uuid4(),
        "source_document_hash": "a" * 64,
        "payer_identifier": "PAYER_A",
        "provider_identifier": None,
        "service_code": "99213",
        "modifiers": [],
        "effective_from": date(2026, 1, 1),
        "effective_to": date(2026, 12, 31),
        "currency": "USD",
        "expected_allowed_amount": Decimal("125.00"),
        "expected_amount_basis": "Contractual allowed amount",
    }


@pytest.fixture
def benchmark(benchmark_data):
    return VerifiedContractBenchmark.model_validate(benchmark_data)


@pytest.fixture
def db():
    return MagicMock()


@pytest.fixture
def repository(db):
    return DatabaseContractualBenchmarkRepository(db)


def make_record(**overrides):
    values = {
        "benchmark_id": uuid4(),
        "benchmark_version": 1,
        "source_type": "PAYER_CONTRACT",
        "verification_status": "VERIFIED",
        "source_document_id": uuid4(),
        "source_document_hash": "b" * 64,
        "payer_identifier": "PAYER_A",
        "provider_identifier": None,
        "service_code": "99213",
        "modifiers": [],
        "effective_from": date(2026, 1, 1),
        "effective_to": date(2026, 12, 31),
        "currency": "USD",
        "expected_allowed_amount": Decimal("125.00"),
        "expected_amount_basis": "Contractual allowed amount",
    }
    values.update(overrides)
    return ContractualBenchmarkRecord(**values)


def configure_single_record_result(db, record):
    result = MagicMock()
    result.scalar_one_or_none.return_value = record
    db.execute.return_value = result


def configure_candidate_result(db, records):
    result = MagicMock()
    result.scalars.return_value.all.return_value = records
    db.execute.return_value = result


# ---------------------------------------------------------------------------
# ORM to Pydantic mapping
# ---------------------------------------------------------------------------

def test_record_to_schema_preserves_provenance(repository):
    record = make_record()

    result = repository._to_schema(record)

    assert result.benchmark_id == record.benchmark_id
    assert result.benchmark_version == record.benchmark_version
    assert result.source_document_id == record.source_document_id
    assert result.source_document_hash == record.source_document_hash
    assert result.payer_identifier == record.payer_identifier
    assert result.service_code == record.service_code
    assert result.expected_allowed_amount == Decimal("125.00")


def test_record_to_schema_preserves_modifiers(repository):
    record = make_record(modifiers=["25", "59"])

    result = repository._to_schema(record)

    assert tuple(result.modifiers) == ("25", "59")


# ---------------------------------------------------------------------------
# Benchmark retrieval
# ---------------------------------------------------------------------------

def test_get_benchmark_by_id_returns_requested_version(repository, db):
    record = make_record(benchmark_version=2)
    configure_single_record_result(db, record)

    result = repository.get_benchmark_by_id(
        record.benchmark_id,
        version=2,
    )

    assert result is not None
    assert result.benchmark_id == record.benchmark_id
    assert result.benchmark_version == 2
    db.execute.assert_called_once()


def test_get_benchmark_by_id_returns_none_when_missing(repository, db):
    configure_single_record_result(db, None)

    result = repository.get_benchmark_by_id(uuid4(), version=1)

    assert result is None


def test_get_benchmark_by_id_uses_latest_version_when_version_omitted(
    repository,
    db,
):
    record = make_record(benchmark_version=3)
    configure_single_record_result(db, record)

    result = repository.get_benchmark_by_id(record.benchmark_id)

    assert result is not None
    assert result.benchmark_version == 3


# ---------------------------------------------------------------------------
# Candidate filtering
# ---------------------------------------------------------------------------

def test_candidate_retrieval_returns_matching_payer_wide_benchmark(
    repository,
    db,
):
    record = make_record()
    configure_candidate_result(db, [record])

    results = repository.get_candidate_benchmarks(
        payer_identifier="payer_a",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="usd",
    )

    assert len(results) == 1
    assert results[0].benchmark_id == record.benchmark_id


def test_candidate_retrieval_excludes_provider_specific_benchmark_for_other_provider(
    repository,
    db,
):
    record = make_record(provider_identifier="PROVIDER_A")
    configure_candidate_result(db, [record])

    results = repository.get_candidate_benchmarks(
        payer_identifier="PAYER_A",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="USD",
        provider_identifier="PROVIDER_B",
    )

    assert results == ()


def test_candidate_retrieval_accepts_matching_provider_specific_benchmark(
    repository,
    db,
):
    record = make_record(provider_identifier="PROVIDER_A")
    configure_candidate_result(db, [record])

    results = repository.get_candidate_benchmarks(
        payer_identifier="PAYER_A",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="USD",
        provider_identifier="provider_a",
    )

    assert len(results) == 1
    assert results[0].provider_identifier == "PROVIDER_A"


def test_candidate_retrieval_excludes_provider_specific_benchmark_without_provider(
    repository,
    db,
):
    record = make_record(provider_identifier="PROVIDER_A")
    configure_candidate_result(db, [record])

    results = repository.get_candidate_benchmarks(
        payer_identifier="PAYER_A",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="USD",
        provider_identifier=None,
    )

    assert results == ()


def test_candidate_retrieval_requests_verified_records_only(
    repository,
    db,
):
    configure_candidate_result(db, [])

    repository.get_candidate_benchmarks(
        payer_identifier="PAYER_A",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="USD",
    )

    statement = db.execute.call_args.args[0]
    compiled = statement.compile()

    assert "verification_status" in str(statement).lower()
    assert "VERIFIED" in [
        str(value).upper()
        for value in compiled.params.values()
    ]


def test_candidate_retrieval_can_disable_verified_only_filter(
    repository,
    db,
):
    configure_candidate_result(db, [])

    repository.get_candidate_benchmarks(
        payer_identifier="PAYER_A",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="USD",
        verified_only=False,
    )

    statement = db.execute.call_args.args[0]
    compiled = statement.compile()

    assert not any(
        "verification_status" in key.lower()
        for key in compiled.params
    )


# ---------------------------------------------------------------------------
# Immutable benchmark registration
# ---------------------------------------------------------------------------

def test_add_benchmark_inserts_new_record(repository, db, benchmark):
    configure_single_record_result(db, None)

    repository.add_benchmark(benchmark)

    db.add.assert_called_once()
    db.flush.assert_called_once()
    db.commit.assert_not_called()


def test_add_benchmark_is_idempotent_for_identical_version(
    repository,
    db,
    benchmark,
):
    existing = make_record(
        benchmark_id=benchmark.benchmark_id,
        benchmark_version=benchmark.benchmark_version,
        source_type=benchmark.source_type.value,
        verification_status=benchmark.verification_status.value,
        source_document_id=benchmark.source_document_id,
        source_document_hash=benchmark.source_document_hash,
        payer_identifier=benchmark.payer_identifier,
        provider_identifier=benchmark.provider_identifier,
        service_code=benchmark.service_code,
        modifiers=list(benchmark.modifiers),
        effective_from=benchmark.effective_from,
        effective_to=benchmark.effective_to,
        currency=benchmark.currency,
        expected_allowed_amount=benchmark.expected_allowed_amount,
        expected_amount_basis=benchmark.expected_amount_basis,
    )
    configure_single_record_result(db, existing)

    repository.add_benchmark(benchmark)

    db.add.assert_not_called()
    db.flush.assert_not_called()
    db.commit.assert_not_called()


def test_add_benchmark_rejects_conflicting_existing_version(
    repository,
    db,
    benchmark,
):
    existing = make_record(
        benchmark_id=benchmark.benchmark_id,
        benchmark_version=benchmark.benchmark_version,
        expected_allowed_amount=Decimal("200.00"),
    )
    configure_single_record_result(db, existing)

    with pytest.raises(ContractualBenchmarkConflictError):
        repository.add_benchmark(benchmark)

    db.add.assert_not_called()


def test_add_benchmark_does_not_commit_outer_transaction(
    repository,
    db,
    benchmark,
):
    configure_single_record_result(db, None)

    repository.add_benchmark(benchmark)

    db.commit.assert_not_called()
    db.rollback.assert_not_called()


# ---------------------------------------------------------------------------
# Reference signal rejection
# ---------------------------------------------------------------------------

def test_add_benchmark_rejects_reference_signal(repository, db):
    reference_signal = MagicMock(spec=BenchmarkReferenceSignal)

    with pytest.raises(
        ValueError,
        match="(?i)reference signals",
    ):
        repository.add_benchmark(reference_signal)

    db.add.assert_not_called()


def test_add_benchmark_rejects_cms_puf_mapping(repository, db):
    cms_puf_data = {
        "reference_type": "CMS_PUF",
        "benchmark_id": str(uuid4()),
        "benchmark_version": 1,
    }

    with pytest.raises(ValueError, match="CMS PUF"):
        repository.add_benchmark(cms_puf_data)

    db.add.assert_not_called()


def test_add_benchmark_rejects_dataset_type_mapping(repository, db):
    reference_data = {
        "dataset_type": "PUBLIC_USE_FILE",
        "benchmark_id": str(uuid4()),
    }

    with pytest.raises(ValueError, match="CMS PUF"):
        repository.add_benchmark(reference_data)

    db.add.assert_not_called()


# ---------------------------------------------------------------------------
# Deterministic resolver integration
# ---------------------------------------------------------------------------

def test_resolve_benchmark_uses_verified_candidate_retrieval(
    repository,
    monkeypatch,
):
    record = make_record()
    expected = MagicMock()

    repository.get_candidate_benchmarks = MagicMock(
        return_value=(repository._to_schema(record),)
    )

    def fake_resolve(candidates, **kwargs):
        assert len(candidates) == 1
        assert candidates[0].benchmark_id == record.benchmark_id
        return expected

    monkeypatch.setattr(
        repository_module,
        "resolve_benchmarks",
        fake_resolve,
    )

    result = repository.resolve_benchmark(
        payer_identifier="PAYER_A",
        service_code="99213",
        service_date=date(2026, 6, 1),
        currency="USD",
        provider_identifier=None,
        modifiers=[],
    )

    assert result is expected
    repository.get_candidate_benchmarks.assert_called_once()

    assert (
        repository.get_candidate_benchmarks.call_args.kwargs[
            "verified_only"
        ]
        is True
    )
