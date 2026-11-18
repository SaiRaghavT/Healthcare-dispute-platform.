
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
    DetectionStatus,
    LineDetectionResult,
    UnderpaymentDetectionResult,
)

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.finding_builder import (
    build_findings,
)

from backend.app.modules.provider_preidr.schemas.underpayment import (
    EvidenceConfidence,
    UnderpaymentFindingType,
)


@pytest.fixture
def analysis_id():
    return uuid4()


@pytest.fixture
def benchmark_id():
    return uuid4()


@pytest.fixture
def provenance(analysis_id):
    return {
        "analysis_id": analysis_id,
        "analysis_version": 2,
        "source_snapshot_hash": "a" * 64,
    }


def make_detection_result(provenance, line_results):
    potential_count = sum(
        line.status == DetectionStatus.POTENTIAL_UNDERPAYMENT
        for line in line_results
    )

    no_underpayment_count = sum(
        line.status == DetectionStatus.NO_UNDERPAYMENT_DETECTED
        for line in line_results
    )

    insufficient_count = sum(
        line.status == DetectionStatus.INSUFFICIENT_EVIDENCE
        for line in line_results
    )

    total = sum(
        (
            line.potential_underpayment_amount or Decimal("0")
            for line in line_results
            if line.status == DetectionStatus.POTENTIAL_UNDERPAYMENT
        ),
        Decimal("0"),
    )

    if insufficient_count and (potential_count or no_underpayment_count):
        overall_status = DetectionStatus.PARTIAL_ASSESSMENT
    elif insufficient_count:
        overall_status = DetectionStatus.INSUFFICIENT_EVIDENCE
    elif potential_count:
        overall_status = DetectionStatus.POTENTIAL_UNDERPAYMENT
    else:
        overall_status = DetectionStatus.NO_UNDERPAYMENT_DETECTED

    return UnderpaymentDetectionResult(
        **provenance,
        status=overall_status,
        line_results=tuple(line_results),
        total_potential_underpayment=total,
        currency="USD",
        lines_assessed=potential_count + no_underpayment_count,
        lines_with_potential_underpayment=potential_count,
        lines_without_underpayment=no_underpayment_count,
        lines_with_insufficient_evidence=insufficient_count,
        limitations=(),
        federal_idr_eligibility_assessed=False,
    )


def test_findings_have_stable_identity_for_replays_and_change_with_evidence(provenance):
    from dataclasses import replace
    line = LineDetectionResult(line_number=1, status=DetectionStatus.INSUFFICIENT_EVIDENCE,
                               currency="USD", explanation="Missing verified contract")
    result = make_detection_result(provenance, [line])
    assert build_findings(result)[0].finding_id == build_findings(result)[0].finding_id
    changed = make_detection_result(provenance, [replace(line, explanation="Different evidence limitation")])
    assert build_findings(result)[0].finding_id != build_findings(changed)[0].finding_id


def test_build_potential_underpayment_finding(
    provenance,
    benchmark_id,
):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
        currency="USD",
        expected_allowed_amount=Decimal("150.00"),
        actual_allowed_amount=Decimal("130.00"),
        actual_paid_amount=Decimal("120.00"),
        potential_underpayment_amount=Decimal("20.00"),
        benchmark_id=benchmark_id,
        benchmark_version=1,
        evidence_id="EVIDENCE-001",
        adjudication_id="ADJ-001",
        explanation="Verified contractual difference detected.",
    )

    result = make_detection_result(provenance, [line])

    findings = build_findings(result)

    assert len(findings) == 1

    finding = findings[0]

    assert finding.finding_type == (
        UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT
    )

    assert finding.evidence_confidence == EvidenceConfidence.MEDIUM

    assert finding.analysis_id == provenance["analysis_id"]
    assert finding.analysis_version == 2
    assert finding.source_snapshot_hash == "a" * 64

    assert finding.line_number == 1
    assert finding.benchmark_id == benchmark_id
    assert finding.benchmark_version == 1

    assert finding.expected_allowed_amount == Decimal("150.00")
    assert finding.actual_allowed_amount == Decimal("130.00")
    assert finding.actual_paid_amount == Decimal("120.00")
    assert finding.potential_underpayment_amount == Decimal("20.00")

    assert "REMITTANCE_EVIDENCE:EVIDENCE-001" in (
        finding.evidence_references
    )

    assert "ADJUDICATION:ADJ-001" in finding.evidence_references

    assert finding.requires_human_review is True
    assert "human review" in finding.explanation.lower()


def test_no_underpayment_line_does_not_create_finding(provenance):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
        currency="USD",
        expected_allowed_amount=Decimal("100.00"),
        actual_allowed_amount=Decimal("100.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("0"),
        explanation="No underpayment detected.",
    )

    result = make_detection_result(provenance, [line])

    findings = build_findings(result)

    assert findings == ()


def test_insufficient_evidence_creates_insufficient_finding(provenance):
    line = LineDetectionResult(
        line_number=2,
        status=DetectionStatus.INSUFFICIENT_EVIDENCE,
        explanation="Service-line evidence was not available.",
        limitations=("Evidence missing.",),
    )

    result = make_detection_result(provenance, [line])

    findings = build_findings(result)

    assert len(findings) == 1

    finding = findings[0]

    assert finding.finding_type == (
        UnderpaymentFindingType.INSUFFICIENT_EVIDENCE
    )

    assert finding.evidence_confidence == EvidenceConfidence.INSUFFICIENT

    assert finding.analysis_id == provenance["analysis_id"]
    assert finding.analysis_version == 2
    assert finding.source_snapshot_hash == "a" * 64

    assert finding.line_number == 2
    assert finding.requires_human_review is True

    assert "could not be reliably assessed" in (
        finding.explanation.lower()
    )


def test_builder_preserves_provenance_across_multiple_findings(
    provenance,
    benchmark_id,
):
    lines = [
        LineDetectionResult(
            line_number=1,
            status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
            currency="USD",
            expected_allowed_amount=Decimal("200.00"),
            actual_allowed_amount=Decimal("175.00"),
            actual_paid_amount=Decimal("170.00"),
            potential_underpayment_amount=Decimal("25.00"),
            benchmark_id=benchmark_id,
            benchmark_version=3,
            evidence_id="EVIDENCE-002",
            adjudication_id="ADJ-002",
            explanation="Potential underpayment.",
        ),
        LineDetectionResult(
            line_number=2,
            status=DetectionStatus.INSUFFICIENT_EVIDENCE,
            explanation="Missing evidence.",
        ),
    ]

    result = make_detection_result(provenance, lines)

    findings = build_findings(result)

    assert len(findings) == 2

    for finding in findings:
        assert finding.analysis_id == provenance["analysis_id"]
        assert finding.analysis_version == 2
        assert finding.source_snapshot_hash == "a" * 64


def test_invalid_detection_result_type_is_rejected():
    with pytest.raises(
        ValueError,
        match="UnderpaymentDetectionResult",
    ):
        build_findings(None)


def test_inconsistent_line_counts_are_rejected(provenance):
    result = UnderpaymentDetectionResult(
        **provenance,
        status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
        line_results=(),
        total_potential_underpayment=Decimal("0"),
        currency="USD",
        lines_assessed=1,
        lines_with_potential_underpayment=1,
        lines_without_underpayment=0,
        lines_with_insufficient_evidence=0,
        limitations=(),
        federal_idr_eligibility_assessed=False,
    )

    with pytest.raises(
        ValueError,
        match="count mismatch",
    ):
        build_findings(result)


def test_federal_idr_assessment_is_rejected(provenance):
    result = UnderpaymentDetectionResult(
        **provenance,
        status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
        line_results=(),
        total_potential_underpayment=Decimal("0"),
        currency="USD",
        lines_assessed=0,
        lines_with_potential_underpayment=0,
        lines_without_underpayment=0,
        lines_with_insufficient_evidence=0,
        limitations=(),
        federal_idr_eligibility_assessed=True,
    )

    with pytest.raises(
        ValueError,
        match="Federal IDR",
    ):
        build_findings(result)


def test_potential_underpayment_without_benchmark_is_rejected(
    provenance,
):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
        currency="USD",
        expected_allowed_amount=Decimal("150.00"),
        actual_allowed_amount=Decimal("130.00"),
        actual_paid_amount=Decimal("120.00"),
        potential_underpayment_amount=Decimal("20.00"),
        benchmark_id=None,
        benchmark_version=None,
        evidence_id="EVIDENCE-001",
        adjudication_id="ADJ-001",
        explanation="Potential underpayment.",
    )

    result = make_detection_result(provenance, [line])

    with pytest.raises(
        ValueError,
        match="benchmark ID",
    ):
        build_findings(result)


def test_potential_underpayment_without_evidence_reference_is_rejected(
    provenance,
    benchmark_id,
):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
        currency="USD",
        expected_allowed_amount=Decimal("150.00"),
        actual_allowed_amount=Decimal("130.00"),
        actual_paid_amount=Decimal("120.00"),
        potential_underpayment_amount=Decimal("20.00"),
        benchmark_id=benchmark_id,
        benchmark_version=1,
        evidence_id=None,
        adjudication_id="ADJ-001",
        explanation="Potential underpayment.",
    )

    result = make_detection_result(provenance, [line])

    with pytest.raises(
        ValueError,
        match="evidence and adjudication references",
    ):
        build_findings(result)


def test_invalid_analysis_id_is_rejected(provenance, benchmark_id):
    from dataclasses import replace

    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
        currency="USD",
        explanation="No underpayment detected.",
    )

    result = make_detection_result(provenance, [line])
    result = replace(result, analysis_id="not-a-valid-uuid")

    with pytest.raises(ValueError, match="analysis ID"):
        build_findings(result)


@pytest.mark.parametrize(
    "invalid_version",
    [None, 0, -1, True, "2"],
)
def test_invalid_analysis_version_is_rejected(
    provenance,
    invalid_version,
):
    from dataclasses import replace

    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
        currency="USD",
        explanation="No underpayment detected.",
    )

    result = make_detection_result(provenance, [line])
    result = replace(result, analysis_version=invalid_version)

    with pytest.raises(ValueError, match="analysis version"):
        build_findings(result)


def test_non_hexadecimal_snapshot_hash_is_rejected(provenance):
    from dataclasses import replace

    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.NO_UNDERPAYMENT_DETECTED,
        currency="USD",
        explanation="No underpayment detected.",
    )

    result = make_detection_result(provenance, [line])
    result = replace(result, source_snapshot_hash="g" * 64)

    with pytest.raises(ValueError, match="hexadecimal"):
        build_findings(result)


def test_non_line_result_object_is_rejected(provenance):
    from dataclasses import replace

    result = make_detection_result(provenance, [])
    result = replace(result, line_results=("invalid-line",))

    with pytest.raises(
        ValueError,
        match="invalid LineDetectionResult",
    ):
        build_findings(result)


@pytest.mark.parametrize(
    "invalid_identifier",
    [None, "", "   ", 123],
)
def test_invalid_evidence_identifier_is_rejected(
    provenance,
    benchmark_id,
    invalid_identifier,
):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
        currency="USD",
        expected_allowed_amount=Decimal("150.00"),
        actual_allowed_amount=Decimal("130.00"),
        actual_paid_amount=Decimal("120.00"),
        potential_underpayment_amount=Decimal("20.00"),
        benchmark_id=benchmark_id,
        benchmark_version=1,
        evidence_id=invalid_identifier,
        adjudication_id="ADJ-001",
        explanation="Potential underpayment.",
    )

    result = make_detection_result(provenance, [line])

    with pytest.raises(ValueError, match="evidence_id"):
        build_findings(result)


@pytest.mark.parametrize(
    "invalid_identifier",
    [None, "", "   ", 123],
)
def test_invalid_adjudication_identifier_is_rejected(
    provenance,
    benchmark_id,
    invalid_identifier,
):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.POTENTIAL_UNDERPAYMENT,
        currency="USD",
        expected_allowed_amount=Decimal("150.00"),
        actual_allowed_amount=Decimal("130.00"),
        actual_paid_amount=Decimal("120.00"),
        potential_underpayment_amount=Decimal("20.00"),
        benchmark_id=benchmark_id,
        benchmark_version=1,
        evidence_id="EVIDENCE-001",
        adjudication_id=invalid_identifier,
        explanation="Potential underpayment.",
    )

    result = make_detection_result(provenance, [line])

    with pytest.raises(ValueError, match="adjudication_id"):
        build_findings(result)


def test_non_string_insufficient_evidence_explanation_is_rejected(
    provenance,
):
    line = LineDetectionResult(
        line_number=1,
        status=DetectionStatus.INSUFFICIENT_EVIDENCE,
        explanation=123,
    )

    result = make_detection_result(provenance, [line])

    with pytest.raises(
        ValueError,
        match="explanation must be a string",
    ):
        build_findings(result)

