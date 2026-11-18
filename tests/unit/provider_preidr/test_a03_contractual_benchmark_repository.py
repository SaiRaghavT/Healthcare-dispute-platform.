"""
Unit tests for A03 Contractual Benchmark Repository.

Verifies:
- Retrieval and filtering by payer, provider, service code, currency, and date range.
- Strict acceptance of only VERIFIED benchmarks.
- Rejection of expired, unverified, and mismatched benchmarks.
- Ambiguity detection when multiple equally specific benchmarks conflict.
- Provider-specific contract precedence over payer-wide contracts.
- Preservation of benchmark ID, version, source document ID, and integrity hash.
- Strict prohibition of CMS PUF reference data in the contractual repository.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4
import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import (
    InMemoryContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    BenchmarkSourceType,
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)


def _make_benchmark(
    *,
    benchmark_id=None,
    version=1,
    payer_id="payer-001",
    provider_id=None,
    service_code="99213",
    modifiers=(),
    effective_from=date(2026, 1, 1),
    effective_to=date(2026, 12, 31),
    currency="USD",
    expected_amount=Decimal("150.00"),
    status=BenchmarkVerificationStatus.VERIFIED,
) -> VerifiedContractBenchmark:
    return VerifiedContractBenchmark(
        benchmark_id=benchmark_id or uuid4(),
        benchmark_version=version,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=status,
        source_document_id=uuid4(),
        source_document_hash="a" * 64,
        payer_identifier=payer_id,
        provider_identifier=provider_id,
        service_code=service_code,
        modifiers=tuple(modifiers),
        effective_from=effective_from,
        effective_to=effective_to,
        currency=currency,
        expected_allowed_amount=expected_amount,
        expected_amount_basis="PER_SERVICE_LINE",
    )


def test_exact_contractual_benchmark_matching():
    b_id = uuid4()
    doc_id = uuid4()
    doc_hash = "c" * 64
    bench = VerifiedContractBenchmark(
        benchmark_id=b_id,
        benchmark_version=2,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=doc_id,
        source_document_hash=doc_hash,
        payer_identifier="payer-100",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        currency="USD",
        expected_allowed_amount=Decimal("185.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )

    repo = InMemoryContractualBenchmarkRepository([bench])

    candidates = repo.get_candidate_benchmarks(
        payer_identifier="PAYER-100",  # Case-insensitive
        service_code="99213",
        service_date=date(2026, 6, 15),
        currency="USD",
    )
    assert len(candidates) == 1
    c = candidates[0]
    assert c.benchmark_id == b_id
    assert c.benchmark_version == 2
    assert c.source_document_id == doc_id
    assert c.source_document_hash == doc_hash
    assert c.expected_allowed_amount == Decimal("185.00")

    result = repo.resolve_benchmark(
        payer_identifier="payer-100",
        service_code="99213",
        service_date=date(2026, 6, 15),
        currency="USD",
    )
    assert result.status == "MATCHED"
    assert result.has_verified_benchmark is True
    assert result.benchmark is not None
    assert result.benchmark.benchmark_id == b_id


def test_provider_specific_precedence_over_payer_wide():
    payer_wide = _make_benchmark(
        provider_id=None,
        expected_amount=Decimal("100.00"),
    )
    provider_specific = _make_benchmark(
        provider_id="PROV-SPECIALTY",
        expected_amount=Decimal("140.00"),
    )

    repo = InMemoryContractualBenchmarkRepository([payer_wide, provider_specific])

    # Resolving with matching provider prefers provider-specific contract
    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        provider_identifier="prov-specialty",
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result.status == "MATCHED"
    assert result.benchmark.provider_identifier == "PROV-SPECIALTY"
    assert result.benchmark.expected_allowed_amount == Decimal("140.00")

    # Resolving with different provider falls back to payer-wide contract
    result_other = repo.resolve_benchmark(
        payer_identifier="payer-001",
        provider_identifier="prov-other",
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result_other.status == "MATCHED"
    assert result_other.benchmark.provider_identifier is None
    assert result_other.benchmark.expected_allowed_amount == Decimal("100.00")


def test_payer_wide_matches_when_provider_is_none():
    payer_wide = _make_benchmark(provider_id=None)
    repo = InMemoryContractualBenchmarkRepository([payer_wide])

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        provider_identifier=None,
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result.status == "MATCHED"
    assert result.benchmark.benchmark_id == payer_wide.benchmark_id


def test_reject_unverified_benchmark():
    pending_bench = _make_benchmark(status=BenchmarkVerificationStatus.PENDING_REVIEW)
    rejected_bench = _make_benchmark(status=BenchmarkVerificationStatus.REJECTED)

    repo = InMemoryContractualBenchmarkRepository([pending_bench, rejected_bench])

    candidates = repo.get_candidate_benchmarks(
        payer_identifier="payer-001",
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
        verified_only=True,
    )
    assert len(candidates) == 0

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result.status == "NO_MATCH"
    assert result.has_verified_benchmark is False


def test_reject_expired_benchmark():
    expired_bench = _make_benchmark(
        effective_from=date(2025, 1, 1),
        effective_to=date(2025, 12, 31),
    )
    repo = InMemoryContractualBenchmarkRepository([expired_bench])

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        service_date=date(2026, 5, 1),  # Following expiration
        currency="USD",
    )
    assert result.status == "NO_MATCH"


def test_reject_future_effective_benchmark():
    future_bench = _make_benchmark(
        effective_from=date(2027, 1, 1),
        effective_to=date(2027, 12, 31),
    )
    repo = InMemoryContractualBenchmarkRepository([future_bench])

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        service_date=date(2026, 5, 1),  # Preceding effective start
        currency="USD",
    )
    assert result.status == "NO_MATCH"


def test_reject_currency_mismatch():
    usd_bench = _make_benchmark(currency="USD")
    repo = InMemoryContractualBenchmarkRepository([usd_bench])

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="EUR",  # Mismatch
    )
    assert result.status == "NO_MATCH"


def test_reject_service_code_mismatch():
    bench = _make_benchmark(service_code="99213")
    repo = InMemoryContractualBenchmarkRepository([bench])

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99214",  # Different code
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result.status == "NO_MATCH"


def test_reject_payer_mismatch():
    bench = _make_benchmark(payer_id="payer-001")
    repo = InMemoryContractualBenchmarkRepository([bench])

    result = repo.resolve_benchmark(
        payer_identifier="payer-999",  # Different payer
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result.status == "NO_MATCH"


def test_ambiguous_conflicting_benchmarks_rejection():
    # Two payer-wide benchmarks for the same payer, service code, and date with different rates
    bench_a = _make_benchmark(
        benchmark_id=uuid4(),
        expected_amount=Decimal("150.00"),
    )
    bench_b = _make_benchmark(
        benchmark_id=uuid4(),
        expected_amount=Decimal("175.00"),
    )

    repo = InMemoryContractualBenchmarkRepository([bench_a, bench_b])

    result = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result.status == "AMBIGUOUS"
    assert result.has_verified_benchmark is False
    assert result.benchmark is None
    assert any("Ambiguous contractual benchmark" in err for err in result.errors)


def test_prohibit_cms_puf_data_in_contractual_repository():
    repo = InMemoryContractualBenchmarkRepository()

    # Reject BenchmarkReferenceSignal instance
    puf_signal = BenchmarkReferenceSignal(
        reference_id=uuid4(),
        reference_type=BenchmarkReferenceType.CMS_PUF,
        reference_amount=Decimal("150.00"),
        source_description="CMS PUF QPA",
    )
    with pytest.raises(ValueError, match="CMS PUF"):
        repo.add_benchmark(puf_signal)

    # Reject dictionary referencing CMS_PUF
    puf_dict = {
        "source_type": "CMS_PUF",
        "dataset_type": "QPA_OFFERS",
        "expected_allowed_amount": "150.00",
    }
    with pytest.raises(ValueError, match="CMS PUF"):
        repo.add_benchmark(puf_dict)


def test_get_benchmark_by_id_and_version():
    b_id = uuid4()
    v1 = _make_benchmark(benchmark_id=b_id, version=1, expected_amount=Decimal("100.00"))
    v2 = _make_benchmark(benchmark_id=b_id, version=2, expected_amount=Decimal("110.00"))

    repo = InMemoryContractualBenchmarkRepository([v1, v2])

    assert repo.get_benchmark_by_id(b_id, version=1).expected_allowed_amount == Decimal("100.00")
    assert repo.get_benchmark_by_id(b_id, version=2).expected_allowed_amount == Decimal("110.00")
    # Default to latest version when version omitted
    assert repo.get_benchmark_by_id(b_id).expected_allowed_amount == Decimal("110.00")
    assert repo.get_benchmark_by_id(uuid4()) is None


def test_modifier_matching_in_resolution():
    plain_bench = _make_benchmark(modifiers=(), expected_amount=Decimal("100.00"))
    mod_bench = _make_benchmark(modifiers=("25",), expected_amount=Decimal("125.00"))

    repo = InMemoryContractualBenchmarkRepository([plain_bench, mod_bench])

    # Line with modifier 25 matches mod_bench
    result_mod = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        modifiers=["25"],
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result_mod.status == "MATCHED"
    assert result_mod.benchmark.expected_allowed_amount == Decimal("125.00")

    # Line with no modifiers matches plain_bench
    result_plain = repo.resolve_benchmark(
        payer_identifier="payer-001",
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 5, 1),
        currency="USD",
    )
    assert result_plain.status == "MATCHED"
    assert result_plain.benchmark.expected_allowed_amount == Decimal("100.00")

