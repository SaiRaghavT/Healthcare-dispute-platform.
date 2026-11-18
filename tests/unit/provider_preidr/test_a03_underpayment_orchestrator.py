
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import (
    underpayment_orchestrator as orchestrator_module,
)

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
    DetectionStatus,
    UnderpaymentDetectionResult,
)

from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    UnderpaymentAssessmentStatus,
)


# ---------------------------------------------------------------------
# Fixtures and test doubles
# ---------------------------------------------------------------------


@pytest.fixture
def analysis_id():
    return uuid4()


@pytest.fixture
def snapshot_hash():
    return "a" * 64


def make_source_line(
    line_number=1,
    service_code="99213",
    service_date="2026-09-25",
    currency="USD",
):
    return {
        "line_number": line_number,
        "service_code": service_code,
        "service_date": service_date,
        "currency": currency,
    }


def make_analysis(
    *,
    source_type="STAGED_INTAKE",
    payer_identifier="payer-001",
    source_lines=None,
):
    analysis_id = uuid4()

    if source_lines is None:
        source_lines = [
            make_source_line(
                line_number=1,
                service_code="99213",
                service_date="2026-01-15",
                currency="USD",
            )
        ]

    claim = {}

    if source_type == "STAGED_INTAKE":
        claim["payer_organization_id"] = payer_identifier
    elif source_type == "CANONICAL_DISPUTE":
        claim["opposing_organization_id"] = payer_identifier

    return {
        "analysis_id": analysis_id,
        "analysis_version": 2,
        "analysis_status": "COMPLETED",
        "source_snapshot_hash": "a" * 64,
        "currency": "USD",
        "source_snapshot": {
            "source_type": source_type,
            "claim": claim,
            "lines": source_lines,
        },
    }


def make_detection_result(analysis_id):
    return UnderpaymentDetectionResult(
        analysis_id=analysis_id,
        analysis_version=2,
        source_snapshot_hash="a" * 64,
        status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
        line_results=(),
        total_potential_underpayment=Decimal("0"),
        currency="USD",
        lines_assessed=0,
        lines_with_potential_underpayment=0,
        lines_without_underpayment=0,
        lines_with_insufficient_evidence=0,
        limitations=(),
        federal_idr_eligibility_assessed=False,
    )

class FakeDetectionEngine:

    def __init__(self, result):
        self.result = result
        self.calls = []

    def detect(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


def configure_orchestrator(
    monkeypatch,
    analysis_dict,
    detection_result,
    *,
    payment_evidence=None,
    adapter_errors=(),
    adapter_limitations=(),
    benchmark_available=True,
    reference_signals=(),
):
    """
    Replace external module boundaries with controlled test doubles.

    These tests focus on orchestration and do not perform database access.
    """

    analysis_object = SimpleNamespace(
        analysis_status=analysis_dict["analysis_status"],
        source_snapshot=analysis_dict["source_snapshot"],
        analysis_id=analysis_dict["analysis_id"],
        analysis_version=analysis_dict["analysis_version"],
        source_snapshot_hash=analysis_dict["source_snapshot_hash"],
        currency=analysis_dict["currency"],
    )

    class FakeA02Snapshot:
        @staticmethod
        def model_validate(data):
            return analysis_object

    monkeypatch.setattr(
        orchestrator_module,
        "A02AnalysisSnapshot",
        FakeA02Snapshot,
    )

    validation_result = SimpleNamespace(
        status="REMITTANCE_VERIFIED",
        is_reliable=True,
        accepted_adjudications=(),
        limitations=(),
        errors=(),
        analysis_id=str(analysis_dict["analysis_id"]),
        analysis_version=analysis_dict["analysis_version"],
        source_snapshot_hash=analysis_dict["source_snapshot_hash"],
    )

    validator_calls = []

    def fake_validate(analysis):
        validator_calls.append(analysis)
        return validation_result

    monkeypatch.setattr(
        orchestrator_module,
        "validate_a02_evidence",
        fake_validate,
    )

    if payment_evidence is None:
        payment_evidence = [SimpleNamespace(line_number=1)]

    adapter_result = SimpleNamespace(
        payment_evidence=tuple(payment_evidence),
        source_references=(),
        limitations=tuple(adapter_limitations),
        errors=tuple(adapter_errors),
    )

    adapter_calls = []

    def fake_adapt(analysis, evidence_validation):
        adapter_calls.append((analysis, evidence_validation))
        return adapter_result

    monkeypatch.setattr(
        orchestrator_module,
        "adapt_service_line_evidence",
        fake_adapt,
    )

    benchmark_calls = []

    resolution = SimpleNamespace(
        has_verified_benchmark=benchmark_available,
        limitations=(),
        errors=(),
        reference_signals=tuple(reference_signals),
    )

    def fake_resolve(**kwargs):
        benchmark_calls.append(kwargs)
        return resolution

    monkeypatch.setattr(
        orchestrator_module,
        "resolve_benchmarks",
        fake_resolve,
    )

    engine = FakeDetectionEngine(detection_result)

    monkeypatch.setattr(
        orchestrator_module,
        "build_findings",
        lambda result: (),
    )

    return {
        "analysis_object": analysis_object,
        "validation_result": validation_result,
        "validator_calls": validator_calls,
        "adapter_calls": adapter_calls,
        "adapter_result": adapter_result,
        "benchmark_calls": benchmark_calls,
        "engine": engine,
    }

# ---------------------------------------------------------------------
# Successful orchestration
# ---------------------------------------------------------------------


def test_successful_explicit_assessment(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    response = orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert response.status == UnderpaymentAssessmentStatus.COMPLETED

    assert response.analysis_id == analysis["analysis_id"]
    assert response.analysis_version == 2
    assert response.source_snapshot_hash == "a" * 64

    assert response.federal_idr_eligibility_assessed is False

    assert len(configured["validator_calls"]) == 1
    assert len(configured["adapter_calls"]) == 1
    assert len(configured["benchmark_calls"]) == 1
    assert len(configured["engine"].calls) == 1


def test_orchestrator_preserves_a02_provenance(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    response = orchestrator_module.UnderpaymentOrchestrator(
        detection_engine=configured["engine"],
    ).assess(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
    )

    assert response.analysis_id == result.analysis_id
    assert response.analysis_version == result.analysis_version
    assert response.source_snapshot_hash == result.source_snapshot_hash

    detector_call = configured["engine"].calls[0]

    assert detector_call["analysis_snapshot"] is (
        configured["analysis_object"]
    )

    assert detector_call["evidence_validation"] is (
        configured["validation_result"]
    )


# ---------------------------------------------------------------------
# Payer identifier resolution
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "source_type",
    [
        "STAGED_INTAKE",
        "CANONICAL_DISPUTE",
    ],
)
def test_resolves_payer_from_supported_source_type(
    monkeypatch,
    source_type,
):
    analysis = make_analysis(source_type=source_type)
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert configured["benchmark_calls"]

    assert (
        configured["benchmark_calls"][0]["payer_identifier"]
        == "payer-001"
    )


def test_rejects_unsupported_source_type(
    monkeypatch,
):
    analysis = make_analysis(source_type="UNKNOWN")
    result = make_detection_result(analysis["analysis_id"])

    configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    with pytest.raises(
        orchestrator_module.UnderpaymentOrchestrationError,
        match="Unsupported A02 source type",
    ):
        orchestrator_module.assess_underpayment(
            analysis_snapshot=analysis,
            contractual_benchmarks=(),
        )


def test_rejects_missing_payer_identifier(
    monkeypatch,
):
    analysis = make_analysis(payer_identifier=None)
    result = make_detection_result(analysis["analysis_id"])

    configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    with pytest.raises(
        orchestrator_module.UnderpaymentOrchestrationError,
        match="valid payer identifier",
    ):
        orchestrator_module.assess_underpayment(
            analysis_snapshot=analysis,
            contractual_benchmarks=(),
        )


# ---------------------------------------------------------------------
# Service-line evidence and benchmark handling
# ---------------------------------------------------------------------


def test_only_lines_with_one_payment_evidence_record_are_resolved(
    monkeypatch,
):
    analysis = make_analysis(
        source_lines=[
            make_source_line(1),
            make_source_line(2, "99214"),
        ]
    )

    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
        payment_evidence=[
            SimpleNamespace(line_number=1),
        ],
    )

    orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert len(configured["benchmark_calls"]) == 1
    assert configured["benchmark_calls"][0]["service_code"] == "99213"


def test_multiple_payment_records_for_one_line_are_not_aggregated(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
        payment_evidence=[
            SimpleNamespace(line_number=1),
            SimpleNamespace(line_number=1),
        ],
    )

    response = orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert configured["benchmark_calls"] == []
    assert any(
        "multiple accepted service-line payment records" in item
        for item in response.limitations
    )


def test_no_verified_benchmark_means_no_detection_input(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
        benchmark_available=False,
    )

    orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    detector_call = configured["engine"].calls[0]

    assert detector_call["line_inputs"] == ()


def test_reference_signals_are_kept_separate(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    reference = BenchmarkReferenceSignal(
        reference_id=uuid4(),
        reference_type=BenchmarkReferenceType.CMS_PUF,
        reference_amount=Decimal("150.00"),
        source_description="CMS PUF benchmark",
    )

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
        benchmark_available=False,
        reference_signals=[reference],
    )

    response = orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        reference_signals=[reference],
        detection_engine=configured["engine"],
    )

    assert response.reference_signals == (reference,)

    # A reference signal alone must not create a detection input.
    assert configured["engine"].calls[0]["line_inputs"] == ()


# ---------------------------------------------------------------------
# Input validation and fail-closed behavior
# ---------------------------------------------------------------------


def test_rejects_non_list_source_lines(
    monkeypatch,
):
    analysis = make_analysis()
    analysis["source_snapshot"]["lines"] = None

    result = make_detection_result(analysis["analysis_id"])

    configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    with pytest.raises(
        orchestrator_module.UnderpaymentOrchestrationError,
        match="source snapshot lines must be a list",
    ):
        orchestrator_module.assess_underpayment(
            analysis_snapshot=analysis,
            contractual_benchmarks=(),
        )


def test_rejects_invalid_service_date(
    monkeypatch,
):
    analysis = make_analysis(
        source_lines=[
            make_source_line(service_date="not-a-date"),
        ]
    )

    result = make_detection_result(analysis["analysis_id"])

    configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    with pytest.raises(
        orchestrator_module.UnderpaymentOrchestrationError,
        match="invalid service date",
    ):
        orchestrator_module.assess_underpayment(
            analysis_snapshot=analysis,
            contractual_benchmarks=(),
        )


def test_adapter_errors_are_preserved_as_limitations(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
        payment_evidence=[],
        adapter_errors=("Service-line evidence could not be verified.",),
    )

    response = orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert (
        "Service-line evidence could not be verified."
        in response.limitations
    )


def test_adapter_limitations_are_preserved(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    limitation = "An excluded adjudication was retained for audit."

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
        payment_evidence=[],
        adapter_limitations=(limitation,),
    )

    response = orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert limitation in response.limitations


# ---------------------------------------------------------------------
# Detection failure handling
# ---------------------------------------------------------------------


def test_detection_engine_failure_is_wrapped(
    monkeypatch,
):
    analysis = make_analysis()

    class FailingDetectionEngine:
        def detect(self, **kwargs):
            raise RuntimeError("Synthetic detector failure")

    configure_orchestrator(
        monkeypatch,
        analysis,
        make_detection_result(analysis["analysis_id"]),
    )

    with pytest.raises(
        orchestrator_module.UnderpaymentOrchestrationError,
        match="A03 detection could not be completed",
    ):
        orchestrator_module.UnderpaymentOrchestrator(
            detection_engine=FailingDetectionEngine(),
        ).assess(
            analysis_snapshot=analysis,
            contractual_benchmarks=(),
        )


# ---------------------------------------------------------------------
# Explicit invocation and functional entry point
# ---------------------------------------------------------------------


def test_functional_entry_point_returns_assessment(
    monkeypatch,
):
    analysis = make_analysis()
    result = make_detection_result(analysis["analysis_id"])

    configured = configure_orchestrator(
        monkeypatch,
        analysis,
        result,
    )

    response = orchestrator_module.assess_underpayment(
        analysis_snapshot=analysis,
        contractual_benchmarks=(),
        detection_engine=configured["engine"],
    )

    assert response.assessment_id is not None
    assert response.assessed_at is not None
    assert response.federal_idr_eligibility_assessed is False
