from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import ValidationError

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    canonicalize_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.benchmark_resolver import (
    BenchmarkResolutionResult,
    resolve_benchmarks,
    _normalize_modifiers as _normalize_modifiers_resolver,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
    LineDetectionInput,
    UnderpaymentDetectionEngine,
    VerifiedServiceLinePaymentEvidence,
    DetectionStatus,
    _validate_benchmark_resolution,
    _get_validated_adjudication_ids,
    _validate_analysis_snapshot,
    _validate_line_input_against_source_snapshot,
    _normalize_modifiers as _normalize_modifiers_engine,
)

_normalize_modifiers = _normalize_modifiers_resolver
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import (
    EvidenceValidationResult,
    validate_a02_evidence,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkSourceType,
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)


ANALYSIS_ID = UUID("e58887b2-b588-4d8c-8511-39c68ad6c3d1")
SNAPSHOT_HASH = "a" * 64


def _snapshot(*, line_currency="USD", source_type="STAGED_INTAKE", lines=None):
    payer_field = (
        "payer_organization_id"
        if source_type == "STAGED_INTAKE"
        else "opposing_organization_id"
    )
    if lines is None:
        source_lines = [
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": "2026-09-25",
                "currency": line_currency,
            }
        ]
    else:
        source_lines = lines
    source_snapshot = {
        "snapshot_schema_version": "1.0",
        "source_type": source_type,
        "claim": {payer_field: "payer-1"},
        "lines": source_lines,
    }
    _, canonical, snapshot_hash = canonicalize_snapshot(source_snapshot)
    return SimpleNamespace(
        analysis_id=ANALYSIS_ID,
        analysis_version=2,
        analysis_status="COMPLETED",
        source_snapshot_hash=snapshot_hash,
        source_snapshot_canonical=canonical,
        currency="USD",
        lines=[
            SimpleNamespace(analysis_id=ANALYSIS_ID, line_number=line["line_number"])
            for line in source_lines
        ],
        source_snapshot=source_snapshot,
    )


def _line(**overrides):
    values = {
        "line_number": 1,
        "service_code": "99213",
        "payer_identifier": "payer-1",
        "service_date": date(2026, 9, 25),
        "benchmark_resolution": None,
        "payment_evidence": None,
        "provider_identifier": None,
        "modifiers": (),
    }
    values.update(overrides)
    return LineDetectionInput(**values)


def test_source_line_rejects_non_null_caller_supplied_provider():
    snapshot = _snapshot()
    validated = _validate_analysis_snapshot(snapshot)
    with pytest.raises(
        ValueError,
        match="A02 source snapshot does not retain provider identifiers",
    ):
        _validate_line_input_against_source_snapshot(
            _line(provider_identifier="unpersisted-caller-value"),
            source_line=validated[5][1],
            source_payer_identifier=validated[6],
            analysis_currency=validated[3],
        )


def test_source_line_accepts_exact_context_with_null_provider():
    snapshot = _snapshot()
    validated = _validate_analysis_snapshot(snapshot)
    _validate_line_input_against_source_snapshot(
        _line(provider_identifier=None),
        source_line=validated[5][1],
        source_payer_identifier=validated[6],
        analysis_currency=validated[3],
    )


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"payer_identifier": "payer-2"}, "payer identifier"),
        ({"service_code": "93000"}, "service code"),
        ({"service_date": date(2026, 9, 26)}, "service date"),
        ({"modifiers": ("25",)}, "modifiers"),
        ({"provider_identifier": "caller-provider"}, "provider"),
    ],
)
def test_source_context_mismatch_is_rejected(changes, message):
    snapshot = _snapshot()
    validated = _validate_analysis_snapshot(snapshot)
    with pytest.raises(ValueError, match=message):
        _validate_line_input_against_source_snapshot(
            _line(**changes),
            source_line=validated[5][1],
            source_payer_identifier=validated[6],
            analysis_currency=validated[3],
        )


def test_missing_source_line_currency_fails_closed():
    snapshot = _snapshot(line_currency=None)
    validated = _validate_analysis_snapshot(snapshot)
    with pytest.raises(ValueError, match="has no currency"):
        _validate_line_input_against_source_snapshot(
            _line(),
            source_line=validated[5][1],
            source_payer_identifier=validated[6],
            analysis_currency=validated[3],
        )


def test_source_line_currency_must_match_analysis_currency():
    validated = _validate_analysis_snapshot(_snapshot(line_currency="CAD"))
    with pytest.raises(ValueError, match="currency conflicts"):
        _validate_line_input_against_source_snapshot(
            _line(),
            source_line=validated[5][1],
            source_payer_identifier=validated[6],
            analysis_currency=validated[3],
        )


@pytest.mark.parametrize(
    "source_type,payer_key",
    [
        ("STAGED_INTAKE", "payer_organization_id"),
        ("CANONICAL_DISPUTE", "opposing_organization_id"),
    ],
)
def test_supported_snapshot_types_resolve_their_actual_payer_field(source_type, payer_key):
    validated = _validate_analysis_snapshot(_snapshot(source_type=source_type))
    assert validated[6] == "payer-1"
    assert payer_key in _snapshot(source_type=source_type).source_snapshot["claim"]


def test_valid_canonical_source_snapshot_passes_hash_verification():
    validated = _validate_analysis_snapshot(_snapshot())
    assert validated[0] == ANALYSIS_ID


def test_modified_source_snapshot_with_unchanged_hash_is_rejected():
    snapshot = _snapshot()
    snapshot.source_snapshot["lines"][0]["service_code"] = "93000"
    with pytest.raises(ValueError, match="canonical source snapshot"):
        _validate_analysis_snapshot(snapshot)


@pytest.mark.parametrize(
    "canonical_field,hash_field",
    [
        ("{malformed", None),
        (None, "f" * 64),
    ],
)
def test_canonical_json_or_hash_mismatch_is_rejected(canonical_field, hash_field):
    snapshot = _snapshot()
    if canonical_field is not None:
        snapshot.source_snapshot_canonical = canonical_field
    if hash_field is not None:
        snapshot.source_snapshot_hash = hash_field
    with pytest.raises(ValueError, match="canonical source snapshot|hash"):
        _validate_analysis_snapshot(snapshot)


@pytest.mark.parametrize(
    "analysis_id,version,snapshot_hash",
    [
        (UUID("f58887b2-b588-4d8c-8511-39c68ad6c3d1"), 2, SNAPSHOT_HASH),
        (ANALYSIS_ID, 3, SNAPSHOT_HASH),
        (ANALYSIS_ID, 2, "c" * 64),
    ],
)
def test_evidence_result_is_bound_to_analysis_id_version_and_hash(
    analysis_id, version, snapshot_hash
):
    evidence = EvidenceValidationResult(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(),
        excluded_evidence_count=0,
        limitations=(),
        errors=(),
        analysis_id=str(ANALYSIS_ID),
        analysis_version=2,
        source_snapshot_hash=SNAPSHOT_HASH,
    )
    with pytest.raises(ValueError, match="provenance"):
        _get_validated_adjudication_ids(
            evidence,
            analysis_id=analysis_id,
            analysis_version=version,
            source_snapshot_hash=snapshot_hash,
        )


def test_validator_carries_provenance_even_when_snapshot_is_incomplete():
    result = validate_a02_evidence(
        {
            "analysis_id": str(ANALYSIS_ID),
            "analysis_version": 2,
            "source_snapshot_hash": SNAPSHOT_HASH,
        }
    )
    assert result.analysis_id == str(ANALYSIS_ID)
    assert result.analysis_version == 2
    assert result.source_snapshot_hash == SNAPSHOT_HASH


def _benchmark(
    *,
    benchmark_id=None,
    version=1,
    provider_identifier=None,
    modifiers=(),
    effective_from=date(2026, 1, 1),
    effective_to=None,
    currency="USD",
    expected_allowed_amount=Decimal("100.00"),
    payer_identifier="payer-1",
    service_code="99213",
):
    return VerifiedContractBenchmark(
        benchmark_id=benchmark_id or UUID("5d5070c7-8f74-4fe5-b5e9-0083278fbb65"),
        benchmark_version=version,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=UUID("5d5070c7-8f74-4fe5-b5e9-0083278fbb66"),
        source_document_hash="b" * 64,
        payer_identifier=payer_identifier,
        provider_identifier=provider_identifier,
        service_code=service_code,
        modifiers=modifiers,
        effective_from=effective_from,
        effective_to=effective_to,
        currency=currency,
        expected_allowed_amount=expected_allowed_amount,
        expected_amount_basis="PER_SERVICE_LINE",
    )


def test_payer_wide_benchmark_is_usable_without_persisted_provider_context():
    benchmark = _benchmark()
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    assert _validate_benchmark_resolution(
        resolution,
        service_code="99213",
        payer_identifier="payer-1",
        provider_identifier=None,
        service_date=date(2026, 9, 25),
        modifiers=(),
        currency="USD",
    )[2] == Decimal("100.00")


def test_provider_specific_benchmark_is_rejected_without_source_provider():
    benchmark = _benchmark(provider_identifier="provider-1")
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    # Rejected when provider_identifier is None
    with pytest.raises(ValueError, match="Provider-specific benchmark"):
        _validate_benchmark_resolution(
            resolution,
            service_code="99213",
            payer_identifier="payer-1",
            provider_identifier=None,
            service_date=date(2026, 9, 25),
            modifiers=(),
            currency="USD",
        )
    # Also rejected when caller passes matching provider (caller cannot verify A02 provenance)
    with pytest.raises(ValueError, match="Provider-specific benchmark"):
        _validate_benchmark_resolution(
            resolution,
            service_code="99213",
            payer_identifier="payer-1",
            provider_identifier="provider-1",
            service_date=date(2026, 9, 25),
            modifiers=(),
            currency="USD",
        )


def test_payer_wide_benchmark_rejects_caller_supplied_provider():
    benchmark = _benchmark(provider_identifier=None)
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    with pytest.raises(
        ValueError,
        match="Caller-supplied provider identifiers cannot be verified",
    ):
        _validate_benchmark_resolution(
            resolution,
            service_code="99213",
            payer_identifier="payer-1",
            provider_identifier="provider-1",
            service_date=date(2026, 9, 25),
            modifiers=(),
            currency="USD",
        )


@pytest.mark.parametrize("amount", [100.0, True])
def test_contract_benchmark_rejects_float_and_boolean_money(amount):
    with pytest.raises((ValidationError, ValueError)):
        _benchmark().model_copy(
            update={"expected_allowed_amount": amount}
        ).model_validate(
            {**_benchmark().model_dump(), "expected_allowed_amount": amount}
        )


@pytest.mark.parametrize(
    "actual_allowed, expected_status, expected_delta",
    [
        (Decimal("70.00"), DetectionStatus.POTENTIAL_UNDERPAYMENT, Decimal("30.00")),
        (Decimal("100.00"), DetectionStatus.NO_UNDERPAYMENT_DETECTED, Decimal("0")),
    ],
)
def test_decimal_underpayment_and_no_underpayment_keep_paid_amount_separate(
    actual_allowed, expected_status, expected_delta
):
    benchmark = _benchmark()
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    evidence = VerifiedServiceLinePaymentEvidence(
        evidence_id="evidence-1",
        adjudication_id="adj-1",
        line_number=1,
        service_code="99213",
        currency="USD",
        actual_allowed_amount=actual_allowed,
        actual_paid_amount=Decimal("50.00"),
        service_date=date(2026, 9, 25),
        payer_identifier="payer-1",
    )
    input_line = _line(
        benchmark_resolution=resolution,
        payment_evidence=evidence,
    )
    result = UnderpaymentDetectionEngine().detect_line(
        line_input=input_line,
        analysis_currency="USD",
        accepted_adjudication_ids={"adj-1"},
    )
    assert result.status == expected_status
    assert result.potential_underpayment_amount == expected_delta
    assert result.actual_allowed_amount == actual_allowed
    assert result.actual_paid_amount == Decimal("50.00")


NORMALIZER_HELPERS = [
    ("benchmark_resolver", _normalize_modifiers_resolver),
    ("detection_engine", _normalize_modifiers_engine),
]


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
@pytest.mark.parametrize("modifiers", ["25", b"25", {"25": "ignored"}, {b"25": "ignored"}])
def test_both_modifier_normalizers_reject_strings_bytes_and_dictionaries(
    helper_name, normalizer, modifiers
):
    with pytest.raises(ValueError, match="collection of strings"):
        normalizer(modifiers)


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
@pytest.mark.parametrize(
    "modifiers",
    [
        [25],
        [None],
        [object()],
        [""],
        ["  "],
        ["25", 26],
        ("25", None),
        {"25", ""},
        ["25", "   "],
    ],
)
def test_both_modifier_normalizers_reject_integers_none_and_blank_strings(
    helper_name, normalizer, modifiers
):
    with pytest.raises(ValueError, match="non-empty string"):
        normalizer(modifiers)


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
@pytest.mark.parametrize("invalid_scalar", [123, 45.6, True, False, object()])
def test_both_modifier_normalizers_reject_non_collection_scalars(
    helper_name, normalizer, invalid_scalar
):
    with pytest.raises(ValueError, match="collection of strings"):
        normalizer(invalid_scalar)


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
def test_both_modifier_normalizers_accept_none_as_empty(helper_name, normalizer):
    assert normalizer(None) == ()


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
def test_both_modifier_normalizers_accept_valid_lists_tuples_and_sets(
    helper_name, normalizer
):
    assert normalizer(["25", "59"]) == ("25", "59")
    assert normalizer(("25", "59")) == ("25", "59")
    assert normalizer({"25", "59"}) == ("25", "59")
    assert normalizer([]) == ()
    assert normalizer(()) == ()
    assert normalizer(set()) == ()


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
def test_both_modifier_normalizers_normalize_case_and_whitespace(
    helper_name, normalizer
):
    assert normalizer(["  25  ", "  gt  "]) == ("25", "GT")
    assert normalizer((" 26 ", " tc ")) == ("26", "TC")
    assert normalizer({"  59  "}) == ("59",)


@pytest.mark.parametrize("helper_name,normalizer", NORMALIZER_HELPERS)
def test_both_modifier_normalizers_remove_duplicates_and_sort_consistently(
    helper_name, normalizer
):
    assert normalizer(["gt", "25", "GT", "25"]) == ("25", "GT")
    assert normalizer(("TC", "26", "tc", "26")) == ("26", "TC")
    assert normalizer({"59", "25", "59"}) == ("25", "59")


def test_benchmark_resolver_supports_generator_input():
    gen1 = (m for m in ["  gt  ", "25", "GT", "25"])
    assert _normalize_modifiers_resolver(gen1) == ("25", "GT")

    gen2 = (m for m in ["26", "TC"])
    assert _normalize_modifiers_resolver(gen2) == ("26", "TC")


def test_detection_engine_rejects_non_collection_generator():
    gen = (m for m in ["25"])
    with pytest.raises(ValueError, match="collection of strings"):
        _normalize_modifiers_engine(gen)


def test_resolve_benchmarks_accepts_generator_modifiers():
    benchmark = _benchmark(modifiers=("25",))
    res = resolve_benchmarks(
        benchmarks=[benchmark],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(m for m in [" 25 "]),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res.status == "MATCHED"
    assert res.benchmark is not None


# =====================================================================
# Benchmark matching tests: payer-wide, provider-specific, dates, currencies, ambiguity
# =====================================================================


def test_payer_wide_contract_matches_any_or_no_provider():
    bm = _benchmark(provider_identifier=None)
    # Request without provider
    res1 = resolve_benchmarks(
        benchmarks=[bm],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res1.status == "MATCHED"
    assert res1.benchmark is not None

    # Request with provider
    res2 = resolve_benchmarks(
        benchmarks=[bm],
        payer_identifier="payer-1",
        provider_identifier="provider-1",
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res2.status == "MATCHED"
    assert res2.benchmark is not None


def test_provider_specific_contract_matching_and_precedence():
    payer_bm = _benchmark(
        benchmark_id=UUID("11111111-1111-1111-1111-111111111111"),
        provider_identifier=None,
        expected_allowed_amount=Decimal("80.00"),
    )
    prov_bm = _benchmark(
        benchmark_id=UUID("22222222-2222-2222-2222-222222222222"),
        provider_identifier="provider-1",
        expected_allowed_amount=Decimal("120.00"),
    )

    # Provider matches: provider-specific takes precedence over payer-wide
    res = resolve_benchmarks(
        benchmarks=[payer_bm, prov_bm],
        payer_identifier="payer-1",
        provider_identifier="provider-1",
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res.status == "MATCHED"
    assert res.benchmark.benchmark_id == prov_bm.benchmark_id
    assert res.benchmark.expected_allowed_amount == Decimal("120.00")

    # Provider differs: provider-specific is excluded, payer-wide matches
    res_diff = resolve_benchmarks(
        benchmarks=[payer_bm, prov_bm],
        payer_identifier="payer-1",
        provider_identifier="provider-2",
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res_diff.status == "MATCHED"
    assert res_diff.benchmark.benchmark_id == payer_bm.benchmark_id

    # Provider absent: provider-specific is rejected
    res_no_prov = resolve_benchmarks(
        benchmarks=[prov_bm],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res_no_prov.status == "NO_MATCH"
    assert res_no_prov.benchmark is None


def test_benchmark_matching_effective_date_boundaries():
    bm = _benchmark(
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
    )
    # Inside effective window
    res_valid = resolve_benchmarks(
        benchmarks=[bm],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 6, 15),
        currency="USD",
    )
    assert res_valid.status == "MATCHED"

    # Precedes effective_from
    res_before = resolve_benchmarks(
        benchmarks=[bm],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2025, 12, 31),
        currency="USD",
    )
    assert res_before.status == "NO_MATCH"
    assert res_before.rejected_benchmark_count == 1

    # Follows effective_to
    res_after = resolve_benchmarks(
        benchmarks=[bm],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2027, 1, 1),
        currency="USD",
    )
    assert res_after.status == "NO_MATCH"
    assert res_after.rejected_benchmark_count == 1


def test_benchmark_matching_currency_validation():
    bm = _benchmark(currency="EUR")
    res = resolve_benchmarks(
        benchmarks=[bm],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res.status == "NO_MATCH"
    assert res.rejected_benchmark_count == 1


def test_ambiguous_benchmark_matches_return_ambiguous_status():
    bm1 = _benchmark(
        benchmark_id=UUID("33333333-3333-3333-3333-333333333333"),
        version=1,
        expected_allowed_amount=Decimal("100.00"),
    )
    bm2 = _benchmark(
        benchmark_id=UUID("44444444-4444-4444-4444-444444444444"),
        version=1,
        expected_allowed_amount=Decimal("110.00"),
    )
    res = resolve_benchmarks(
        benchmarks=[bm1, bm2],
        payer_identifier="payer-1",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        service_date=date(2026, 9, 25),
        currency="USD",
    )
    assert res.status == "AMBIGUOUS"
    assert res.benchmark is None
    assert any("Ambiguous contractual benchmark" in err for err in res.errors)


# =====================================================================
# A03 tests: snapshot tampering, evidence provenance, service line, missing lines
# =====================================================================


def test_tampered_source_snapshot_claim_context_is_rejected():
    snapshot = _snapshot()
    # Tamper with the payer in the source_snapshot dictionary while leaving hash untouched
    snapshot.source_snapshot["claim"]["payer_organization_id"] = "tampered-payer"
    with pytest.raises(ValueError, match="canonical source snapshot"):
        _validate_analysis_snapshot(snapshot)


def test_provider_specific_benchmark_cannot_produce_finding_without_verified_provenance():
    benchmark = _benchmark(
        provider_identifier="provider-1",
        expected_allowed_amount=Decimal("120.00"),
    )
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    evidence = VerifiedServiceLinePaymentEvidence(
        evidence_id="evidence-1",
        adjudication_id="adj-1",
        line_number=1,
        service_code="99213",
        currency="USD",
        actual_allowed_amount=Decimal("100.00"),
        actual_paid_amount=Decimal("80.00"),
        service_date=date(2026, 9, 25),
        payer_identifier="payer-1",
        provider_identifier=None,
    )
    # Even with null provider on line and evidence, provider-specific benchmark cannot pass
    input_line = _line(
        provider_identifier=None,
        benchmark_resolution=resolution,
        payment_evidence=evidence,
    )
    result = UnderpaymentDetectionEngine().detect_line(
        line_input=input_line,
        analysis_currency="USD",
        accepted_adjudication_ids={"adj-1"},
    )
    assert result.status == DetectionStatus.INSUFFICIENT_EVIDENCE
    assert result.potential_underpayment_amount is None
    assert "provider" in result.explanation.lower()

    # With caller-supplied provider identifier, it is rejected immediately
    input_line_with_prov = _line(
        provider_identifier="provider-1",
        benchmark_resolution=resolution,
        payment_evidence=evidence,
    )
    result_with_prov = UnderpaymentDetectionEngine().detect_line(
        line_input=input_line_with_prov,
        analysis_currency="USD",
        accepted_adjudication_ids={"adj-1"},
    )
    assert result_with_prov.status == DetectionStatus.INSUFFICIENT_EVIDENCE
    assert result_with_prov.potential_underpayment_amount is None
    assert "provider" in result_with_prov.explanation.lower()


def test_payer_wide_benchmark_produces_finding_with_valid_evidence():
    benchmark = _benchmark(
        provider_identifier=None,
        expected_allowed_amount=Decimal("120.00"),
    )
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    evidence = VerifiedServiceLinePaymentEvidence(
        evidence_id="evidence-1",
        adjudication_id="adj-1",
        line_number=1,
        service_code="99213",
        currency="USD",
        actual_allowed_amount=Decimal("100.00"),
        actual_paid_amount=Decimal("80.00"),
        service_date=date(2026, 9, 25),
        payer_identifier="payer-1",
        provider_identifier=None,
    )
    input_line = _line(
        provider_identifier=None,
        benchmark_resolution=resolution,
        payment_evidence=evidence,
    )
    result = UnderpaymentDetectionEngine().detect_line(
        line_input=input_line,
        analysis_currency="USD",
        accepted_adjudication_ids={"adj-1"},
    )
    assert result.status == DetectionStatus.POTENTIAL_UNDERPAYMENT
    assert result.potential_underpayment_amount == Decimal("20.00")
    assert result.actual_allowed_amount == Decimal("100.00")
    assert result.expected_allowed_amount == Decimal("120.00")


def test_provider_identity_matching_between_caller_values_is_not_proof():
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
        _validate_payment_evidence,
    )
    evidence = VerifiedServiceLinePaymentEvidence(
        evidence_id="evidence-prov-1",
        adjudication_id="adj-1",
        line_number=1,
        service_code="99213",
        currency="USD",
        actual_allowed_amount=Decimal("100.00"),
        service_date=date(2026, 9, 25),
        payer_identifier="payer-1",
        provider_identifier="provider-1",
    )
    with pytest.raises(
        ValueError,
        match="matching caller-supplied provider identifiers is not treated as proof",
    ):
        _validate_payment_evidence(
            evidence,
            expected_line_number=1,
            expected_service_code="99213",
            expected_currency="USD",
            expected_payer_identifier="payer-1",
            expected_provider_identifier="provider-1",
            expected_service_date=date(2026, 9, 25),
            expected_modifiers=(),
            accepted_adjudication_ids={"adj-1"},
        )


@pytest.mark.parametrize(
    "changes, match_text",
    [
        ({"line_number": 2}, "line number"),
        ({"service_code": "93000"}, "service code"),
        ({"currency": "EUR"}, "currency"),
        ({"payer_identifier": "payer-2"}, "payer"),
        ({"provider_identifier": "other-provider"}, "provider"),
        ({"service_date": date(2026, 9, 26)}, "service date"),
        ({"modifiers": ("59",)}, "modifiers"),
        ({"actual_allowed_amount": Decimal("-1.00")}, "cannot be negative"),
    ],
)
def test_payment_evidence_validation_mismatches(changes, match_text):
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
        _validate_payment_evidence,
    )
    ev_values = {
        "evidence_id": "ev-1",
        "adjudication_id": "adj-1",
        "line_number": 1,
        "service_code": "99213",
        "currency": "USD",
        "actual_allowed_amount": Decimal("100.00"),
        "service_date": date(2026, 9, 25),
        "payer_identifier": "payer-1",
        "provider_identifier": None,
        "modifiers": (),
    }
    ev_values.update(changes)
    ev = VerifiedServiceLinePaymentEvidence(**ev_values)
    with pytest.raises(ValueError, match=match_text):
        _validate_payment_evidence(
            ev,
            expected_line_number=1,
            expected_service_code="99213",
            expected_currency="USD",
            expected_payer_identifier="payer-1",
            expected_provider_identifier=None,
            expected_service_date=date(2026, 9, 25),
            expected_modifiers=(),
            accepted_adjudication_ids={"adj-1"},
        )


def test_claim_level_detection_reports_missing_lines_and_partial_assessment():
    snapshot = _snapshot(
        lines=[
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": "2026-09-25",
                "currency": "USD",
            },
            {
                "line_number": 2,
                "service_code": "99214",
                "service_date": "2026-09-25",
                "currency": "USD",
            },
        ]
    )
    evidence_validation = EvidenceValidationResult(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(
            {
                "adjudication": {
                    "adjudication_id": "adj-1",
                    "active_for_payment": True,
                    "lineage_validation": {"status": "VALIDATED"},
                },
                "matching": {
                    "status": "MATCHED",
                    "acceptance_status": "ACCEPTED",
                },
            },
        ),
        excluded_evidence_count=0,
        limitations=(),
        errors=(),
        analysis_id=str(ANALYSIS_ID),
        analysis_version=2,
        source_snapshot_hash=snapshot.source_snapshot_hash,
    )
    benchmark = _benchmark(expected_allowed_amount=Decimal("100.00"))
    resolution = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=benchmark,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    evidence = VerifiedServiceLinePaymentEvidence(
        evidence_id="evidence-1",
        adjudication_id="adj-1",
        line_number=1,
        service_code="99213",
        currency="USD",
        actual_allowed_amount=Decimal("70.00"),
        actual_paid_amount=Decimal("50.00"),
        service_date=date(2026, 9, 25),
        payer_identifier="payer-1",
    )
    line1_input = _line(
        line_number=1,
        benchmark_resolution=resolution,
        payment_evidence=evidence,
    )

    # Line 2 is intentionally omitted from line_inputs
    result = UnderpaymentDetectionEngine().detect(
        analysis_snapshot=snapshot,
        evidence_validation=evidence_validation,
        line_inputs=[line1_input],
    )

    assert result.status == DetectionStatus.PARTIAL_ASSESSMENT
    assert result.lines_assessed == 1
    assert result.lines_with_potential_underpayment == 1
    assert result.lines_with_insufficient_evidence == 1
    assert len(result.line_results) == 2
    assert result.line_results[0].line_number == 1
    assert result.line_results[0].status == DetectionStatus.POTENTIAL_UNDERPAYMENT
    assert result.line_results[1].line_number == 2
    assert result.line_results[1].status == DetectionStatus.INSUFFICIENT_EVIDENCE
    assert "were supplied for this A02 line" in result.line_results[1].explanation


def test_claim_level_detection_all_lines_missing_is_insufficient_evidence():
    snapshot = _snapshot(
        lines=[
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": "2026-09-25",
                "currency": "USD",
            },
            {
                "line_number": 2,
                "service_code": "99214",
                "service_date": "2026-09-25",
                "currency": "USD",
            },
        ]
    )
    evidence_validation = EvidenceValidationResult(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(
            {
                "adjudication": {
                    "adjudication_id": "adj-1",
                    "active_for_payment": True,
                    "lineage_validation": {"status": "VALIDATED"},
                },
                "matching": {
                    "status": "MATCHED",
                    "acceptance_status": "ACCEPTED",
                },
            },
        ),
        excluded_evidence_count=0,
        limitations=(),
        errors=(),
        analysis_id=str(ANALYSIS_ID),
        analysis_version=2,
        source_snapshot_hash=snapshot.source_snapshot_hash,
    )
    result = UnderpaymentDetectionEngine().detect(
        analysis_snapshot=snapshot,
        evidence_validation=evidence_validation,
        line_inputs=[],
    )
    assert result.status == DetectionStatus.INSUFFICIENT_EVIDENCE
    assert result.lines_assessed == 0
    assert result.lines_with_insufficient_evidence == 2


def test_claim_level_detection_with_invalid_source_line_input_records_insufficient_evidence_and_continues():
    snapshot = _snapshot(
        lines=[
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": "2026-09-25",
                "currency": "USD",
            },
            {
                "line_number": 2,
                "service_code": "99214",
                "service_date": "2026-09-25",
                "currency": "USD",
            },
        ]
    )
    evidence_validation = EvidenceValidationResult(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(
            {
                "adjudication": {
                    "adjudication_id": "adj-1",
                    "active_for_payment": True,
                    "lineage_validation": {"status": "VALIDATED"},
                },
                "matching": {
                    "status": "MATCHED",
                    "acceptance_status": "ACCEPTED",
                },
            },
        ),
        excluded_evidence_count=0,
        limitations=(),
        errors=(),
        analysis_id=str(ANALYSIS_ID),
        analysis_version=2,
        source_snapshot_hash=snapshot.source_snapshot_hash,
    )
    # Line 1 has an invalid caller-supplied provider_identifier
    line1_input = _line(
        line_number=1,
        provider_identifier="unsupported-caller-provider",
    )
    # Line 2 has valid inputs and evidence demonstrating underpayment
    line2_bm = _benchmark(
        service_code="99214",
        expected_allowed_amount=Decimal("120.00"),
        provider_identifier=None,
    )
    line2_res = BenchmarkResolutionResult(
        status="MATCHED",
        benchmark=line2_bm,
        reference_signals=(),
        rejected_benchmark_count=0,
        rejected_reference_count=0,
        limitations=(),
        errors=(),
    )
    line2_ev = VerifiedServiceLinePaymentEvidence(
        evidence_id="evidence-line-2",
        adjudication_id="adj-1",
        line_number=2,
        service_code="99214",
        currency="USD",
        actual_allowed_amount=Decimal("100.00"),
        actual_paid_amount=Decimal("80.00"),
        service_date=date(2026, 9, 25),
        payer_identifier="payer-1",
        provider_identifier=None,
    )
    line2_input = _line(
        line_number=2,
        service_code="99214",
        provider_identifier=None,
        benchmark_resolution=line2_res,
        payment_evidence=line2_ev,
    )

    result = UnderpaymentDetectionEngine().detect(
        analysis_snapshot=snapshot,
        evidence_validation=evidence_validation,
        line_inputs=[line1_input, line2_input],
    )

    assert result.status == DetectionStatus.PARTIAL_ASSESSMENT
    assert result.lines_assessed == 1
    assert result.lines_with_potential_underpayment == 1
    assert result.lines_with_insufficient_evidence == 1
    assert result.total_potential_underpayment == Decimal("20.00")
    assert len(result.line_results) == 2

    # Line 1 failed source snapshot binding but did not crash claim detection
    assert result.line_results[0].line_number == 1
    assert result.line_results[0].status == DetectionStatus.INSUFFICIENT_EVIDENCE
    assert (
        "A02 source snapshot does not retain provider identifiers"
        in result.line_results[0].explanation
    )
    assert (
        "Service-line input failed validation against the immutable A02 source snapshot."
        in result.line_results[0].limitations
    )

    # Line 2 was successfully evaluated
    assert result.line_results[1].line_number == 2
    assert result.line_results[1].status == DetectionStatus.POTENTIAL_UNDERPAYMENT
    assert result.line_results[1].potential_underpayment_amount == Decimal("20.00")


def test_claim_level_detection_duplicate_line_fails_fast_even_with_error_line():
    snapshot = _snapshot()
    evidence_validation = EvidenceValidationResult(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(
            {
                "adjudication": {
                    "adjudication_id": "adj-1",
                    "active_for_payment": True,
                    "lineage_validation": {"status": "VALIDATED"},
                },
                "matching": {
                    "status": "MATCHED",
                    "acceptance_status": "ACCEPTED",
                },
            },
        ),
        excluded_evidence_count=0,
        limitations=(),
        errors=(),
        analysis_id=str(ANALYSIS_ID),
        analysis_version=2,
        source_snapshot_hash=snapshot.source_snapshot_hash,
    )
    line1_bad = _line(line_number=1, provider_identifier="bad-prov")
    line1_good = _line(line_number=1, provider_identifier=None)

    with pytest.raises(ValueError, match="Duplicate detection input for line 1"):
        UnderpaymentDetectionEngine().detect(
            analysis_snapshot=snapshot,
            evidence_validation=evidence_validation,
            line_inputs=[line1_bad, line1_good],
        )


def test_claim_level_detection_nonexistent_line_fails_fast():
    snapshot = _snapshot()
    evidence_validation = EvidenceValidationResult(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(
            {
                "adjudication": {
                    "adjudication_id": "adj-1",
                    "active_for_payment": True,
                    "lineage_validation": {"status": "VALIDATED"},
                },
                "matching": {
                    "status": "MATCHED",
                    "acceptance_status": "ACCEPTED",
                },
            },
        ),
        excluded_evidence_count=0,
        limitations=(),
        errors=(),
        analysis_id=str(ANALYSIS_ID),
        analysis_version=2,
        source_snapshot_hash=snapshot.source_snapshot_hash,
    )
    line_99 = _line(line_number=99)

    with pytest.raises(ValueError, match="Line 99 does not exist in A02"):
        UnderpaymentDetectionEngine().detect(
            analysis_snapshot=snapshot,
            evidence_validation=evidence_validation,
            line_inputs=[line_99],
        )
