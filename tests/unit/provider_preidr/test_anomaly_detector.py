from decimal import Decimal
from unittest.mock import MagicMock
import pytest

from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyInput,
    AnomalyLineInput,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import (
    PaymentAnomalyDetector,
)


def _generate_mock_cohort(size: int = 25, median_billed: float = 6000.0, median_paid: float = 2500.0):
    rows = []
    for i in range(size):
        offset = (i - size // 2) * 20.0
        b = median_billed + offset
        a = (median_billed * 0.5) + offset * 0.5
        p = median_paid + offset * 0.4
        rows.append((b, a, p))
    return rows


def test_cohort_formatting_preserves_missing_metrics_and_collapses_claim_lines():
    detector = PaymentAnomalyDetector()
    rows = [
        ("peer-1", "USD", 1000, None, 400),
        ("peer-1", "USD", 1200, 600, None),
        ("peer-2", "USD", 900, 500, 300),
        ("peer-3", "EUR", 900, 500, 300),
    ]

    peers = detector._format_cohort_rows(rows, currency="USD")

    assert len(peers) == 2
    first = next(item for item in peers if item["claim_id"] == "peer-1")
    assert first["service_line_count"] == 2
    assert first["paid_amount"] == 400
    assert first["allowed_amount"] == 600


def test_evaluated_scores_remain_null_when_no_metric_has_a_sufficient_cohort():
    session = MagicMock()
    session.execute.return_value.fetchall.return_value = []
    result = PaymentAnomalyDetector().detect_anomaly(session, AnomalyInput(
        claim_id="SYNTHETIC-NO-COHORT", currency="USD", service_code="99213",
        billed_amount=Decimal("100"), allowed_amount=Decimal("80"), paid_amount=Decimal("70"),
    ))
    assert result.evaluation_status == "NOT_EVALUATED"
    assert result.anomaly_score is None


def test_anomaly_detector_normal_claim():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = _generate_mock_cohort(30)

    detector = PaymentAnomalyDetector()
    claim = AnomalyInput(
        claim_id="CLM-NORM-01",
        currency="USD",
        service_code="99285",
        payer_id="PAY-001",
        place_of_service="23",
        billed_amount=Decimal("6000.00"),
        allowed_amount=Decimal("3000.00"),
        paid_amount=Decimal("2500.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.claim_id == "CLM-NORM-01"
    assert result.is_anomaly is False
    assert result.severity == "NORMAL"
    assert result.anomaly_score < 0.4
    assert result.detection_method == "ROBUST_MAD_PAYER"
    assert len(result.contributing_factors) == 0


def test_anomaly_detector_severe_underpayment_anomaly():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = _generate_mock_cohort(30)

    detector = PaymentAnomalyDetector()
    # Claim with paid of only $200 (vs median $2500)
    claim = AnomalyInput(
        claim_id="CLM-UNDERPAID-02",
        currency="USD",
        service_code="99285",
        payer_id="PAY-001",
        place_of_service="23",
        billed_amount=Decimal("6000.00"),
        allowed_amount=Decimal("3000.00"),
        paid_amount=Decimal("200.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.claim_id == "CLM-UNDERPAID-02"
    assert result.is_anomaly is True
    assert result.severity in ("MEDIUM", "HIGH")
    assert result.anomaly_score > 0.5
    assert len(result.contributing_factors) > 0
    paid_factors = [f for f in result.contributing_factors if f.direction == "BELOW_EXPECTED"]
    assert len(paid_factors) > 0


def test_anomaly_detector_cohort_fallback_to_service_code():
    mock_session = MagicMock()
    # First call for payer cohort returns only 4 rows (< 15)
    # Second call for service code cohort returns 30 rows
    mock_session.execute.return_value.fetchall.side_effect = [
        _generate_mock_cohort(4),
        _generate_mock_cohort(30),
    ]

    detector = PaymentAnomalyDetector()
    claim = AnomalyInput(
        claim_id="CLM-FALLBACK-03",
        currency="USD",
        service_code="70450",
        payer_id="RARE_PAYER",
        place_of_service="22",
        billed_amount=Decimal("6000.00"),
        allowed_amount=Decimal("3000.00"),
        paid_amount=Decimal("2500.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.detection_method == "ROBUST_MAD_SERVICE_CODE"
    assert any("statistical reliability threshold" in w for w in result.warnings)


def test_anomaly_detector_fallback_to_cms_puf_benchmark():
    mock_session = MagicMock()
    # Both local queries return 0 or < 15 rows
    mock_session.execute.return_value.fetchall.return_value = []

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99285",
        "currency": "USD",
        "valid_initial_paid_count": 50,
        "initial_paid_median": 250.00,
        "qpa_median": 300.00,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    # Paid is $50 (20% of CMS PUF median of $250)
    claim = AnomalyInput(
        claim_id="CLM-PUF-04",
        currency="USD",
        service_code="99285",
        payer_id="NEW_PAYER",
        billed_amount=Decimal("1500.00"),
        allowed_amount=Decimal("800.00"),
        paid_amount=Decimal("50.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.detection_method == "CMS_PUF_BENCHMARK"
    assert result.is_anomaly is True
    assert result.severity == "HIGH"
    assert any("severely below CMS PUF" in f.explanation for f in result.contributing_factors)


def test_anomaly_detector_insufficient_data_never_reports_normal():
    # Crucial requirement: When benchmark data is missing, severity must be INSUFFICIENT_DATA, NEVER NORMAL!
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = None

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-NODATA-05",
        currency="USD",
        service_code="UNSEEN_CODE",
        billed_amount=Decimal("1000.00"),
        paid_amount=Decimal("500.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.detection_method == "INSUFFICIENT_DATA"
    assert result.is_anomaly is False
    assert result.severity == "INSUFFICIENT_DATA"
    assert any("could not be assessed" in w for w in result.warnings)


def test_anomaly_detector_zero_mad_identical_cohort_no_false_explosion():
    # Constant fee schedule: all 25 cohort claims paid exactly $500.00
    mock_session = MagicMock()
    identical_cohort = [(1000.0, 600.0, 500.0) for _ in range(25)]
    mock_session.execute.return_value.fetchall.return_value = identical_cohort

    detector = PaymentAnomalyDetector()
    # Claim with tiny $1.00 difference ($501.00 paid vs $500.00 median)
    claim = AnomalyInput(
        claim_id="CLM-ZEROMAD-06",
        currency="USD",
        service_code="99213",
        payer_id="PAY-FIXED",
        place_of_service="11",
        billed_amount=Decimal("1000.00"),
        allowed_amount=Decimal("600.00"),
        paid_amount=Decimal("501.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    # Must NOT produce an explosive Z-score or false anomaly!
    assert result.is_anomaly is False
    assert result.severity == "NORMAL"
    assert result.anomaly_score < 0.2


def test_anomaly_detector_zero_mad_material_deviation_detected():
    # Constant fee schedule: all 25 cohort claims paid exactly $500.00
    mock_session = MagicMock()
    identical_cohort = [(1000.0, 600.0, 500.0) for _ in range(25)]
    mock_session.execute.return_value.fetchall.return_value = identical_cohort

    detector = PaymentAnomalyDetector()
    # True material reduction: $200.00 paid vs $500.00 median (diff: -$300)
    claim = AnomalyInput(
        claim_id="CLM-ZEROMAD-07",
        currency="USD",
        service_code="99213",
        payer_id="PAY-FIXED",
        place_of_service="11",
        billed_amount=Decimal("1000.00"),
        allowed_amount=Decimal("600.00"),
        paid_amount=Decimal("200.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.is_anomaly is True
    assert result.severity in ("MEDIUM", "HIGH")
    assert any("Evaluated using minimum feature tolerance floor" in f.explanation for f in result.contributing_factors)


def test_anomaly_detector_correlated_factors_grouped():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = _generate_mock_cohort(30)

    detector = PaymentAnomalyDetector()
    claim = AnomalyInput(
        claim_id="CLM-CORR-08",
        currency="USD",
        service_code="99285",
        payer_id="PAY-001",
        place_of_service="23",
        billed_amount=Decimal("6000.00"),
        allowed_amount=Decimal("3000.00"),
        paid_amount=Decimal("150.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.is_anomaly is True
    # Find payment factors
    paid_factor = next((f for f in result.contributing_factors if f.feature_name == "paid_amount"), None)
    ratio_billed_factor = next((f for f in result.contributing_factors if f.feature_name == "paid_to_billed_ratio"), None)

    assert paid_factor is not None
    assert paid_factor.is_primary_indicator is True
    assert paid_factor.factor_group == "PAYMENT_LEVEL"

    if ratio_billed_factor:
        assert ratio_billed_factor.is_primary_indicator is False
        assert ratio_billed_factor.correlated_with == "paid_amount"


def test_anomaly_detector_missing_paid_with_puf_returns_not_evaluated_none_score():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "qpa_median": 73.96,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-MISSING-PAID-09",
        currency="USD",
        service_code="99213",
        payer_id=None,
        place_of_service="11",
        billed_amount=Decimal("250.00"),
        allowed_amount=None,
        paid_amount=None,
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.evaluation_status == "NOT_EVALUATED"
    assert result.anomaly_decision == "NOT_EVALUATED"
    assert result.anomaly_score is None
    assert result.is_anomaly is False
    assert result.severity == "INSUFFICIENT_DATA"
    assert result.payment_data_available is False
    assert result.internal_cohort_available is False
    assert result.external_benchmark_available is True
    assert result.external_benchmark_sample_count == 107
    assert "paid_amount" in result.unevaluated_metrics
    assert result.evaluated_metrics == []


def test_anomaly_detector_paid_normal_against_puf_returns_evaluated_no_anomaly():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "qpa_median": 73.96,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-PAID-NORM-10",
        currency="USD",
        service_code="99213",
        billed_amount=Decimal("250.00"),
        paid_amount=Decimal("56.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.evaluation_status == "EVALUATED"
    assert result.anomaly_decision == "NO_ANOMALY_DETECTED"
    assert result.is_anomaly is False
    assert result.severity == "NORMAL"
    assert result.anomaly_score is not None and result.anomaly_score < 0.4
    assert result.payment_data_available is True
    assert result.external_benchmark_available is True
    assert "paid_amount (vs CMS PUF initial paid median)" in result.evaluated_metrics


def test_anomaly_detector_paid_anomalous_against_puf_returns_anomaly_detected():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "qpa_median": 73.96,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-PAID-ANOM-11",
        currency="USD",
        service_code="99213",
        billed_amount=Decimal("250.00"),
        paid_amount=Decimal("15.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.evaluation_status == "EVALUATED"
    assert result.anomaly_decision == "ANOMALY_DETECTED"
    assert result.is_anomaly is True
    assert result.severity == "HIGH"
    assert result.anomaly_score is not None and result.anomaly_score > 0.5


def test_anomaly_detector_no_benchmarks_returns_not_evaluated_none_score():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = None

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-NOBENCH-12",
        currency="USD",
        service_code="99999",
        billed_amount=Decimal("250.00"),
        paid_amount=Decimal("100.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.evaluation_status == "NOT_EVALUATED"
    assert result.anomaly_decision == "NOT_EVALUATED"
    assert result.anomaly_score is None
    assert result.severity == "INSUFFICIENT_DATA"
    assert result.internal_cohort_available is False
    assert result.external_benchmark_available is False


def test_anomaly_detector_separates_small_internal_cohort_from_puf_sample_size():
    mock_session = MagicMock()
    # Service code internal cohort has 3 rows (< 15 minimum threshold)
    mock_session.execute.return_value.fetchall.return_value = _generate_mock_cohort(3)

    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "qpa_median": 73.96,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-SEPARATE-13",
        currency="USD",
        service_code="99213",
        payer_id=None,
        billed_amount=Decimal("250.00"),
        paid_amount=Decimal("56.00"),
    )

    result = detector.detect_anomaly(mock_session, claim)

    assert result.internal_cohort_available is False
    assert result.internal_cohort_size == 3
    assert result.internal_cohort_min_threshold == 15
    assert result.external_benchmark_available is True
    assert result.external_benchmark_sample_count == 107
    assert "paid_amount (vs CMS PUF initial paid median)" in result.evaluated_metrics
    assert any("paid_to_billed_ratio" in m for m in result.unevaluated_metrics)


def test_anomaly_detector_single_line_uses_line_results_cleanly():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []
    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "qpa_median": 73.96,
        "supports_dollar_payment_scoring": True,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-SINGLE-LINE",
        currency="USD",
        paid_amount=Decimal("55.00"),
        lines=[
            AnomalyLineInput(
                line_number=1,
                service_code="99213",
                place_of_service="22",
                billed_amount=Decimal("250.00"),
                paid_amount=Decimal("55.00"),
            )
        ],
    )
    res = detector.detect_anomaly(mock_session, claim)
    assert res.evaluation_scope == "SINGLE_LINE"
    assert res.line_attribution_status == "SINGLE_LINE_ATTRIBUTED"
    assert res.evaluated_line_count == 1
    assert res.total_line_count == 1
    assert len(res.line_results) == 1
    assert res.line_results[0].line_number == 1
    assert res.line_results[0].is_anomaly is False


def test_anomaly_detector_multiline_different_line_paid_evaluates_each_line_without_double_counting():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    def _puf_by_code(_db, service_code, pos=None):
        if service_code == "99213":
            return {
                "service_code": "99213",
        "currency": "USD",
                "place_of_service": pos,
                "valid_initial_paid_count": 50,
                "initial_paid_median": 60.00,
                "supports_dollar_payment_scoring": True,
            }
        if service_code == "99285":
            return {
                "service_code": "99285",
        "currency": "USD",
                "place_of_service": pos,
                "valid_initial_paid_count": 100,
                "initial_paid_median": 400.00,
                "supports_dollar_payment_scoring": True,
            }
        return None

    mock_puf = MagicMock()
    mock_puf.get_benchmark.side_effect = _puf_by_code

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    # Claim header paid = $100 (line 1 = $60 normal vs $60 median, line 2 = $40 severely low vs $400 median)
    claim = AnomalyInput(
        claim_id="CLM-MULTI-LINE-PAID",
        currency="USD",
        billed_amount=Decimal("2000.00"),
        paid_amount=Decimal("100.00"),
        lines=[
            AnomalyLineInput(
                line_number=1,
                service_code="99213",
                place_of_service="11",
                billed_amount=Decimal("250.00"),
                paid_amount=Decimal("60.00"),
            ),
            AnomalyLineInput(
                line_number=2,
                service_code="99285",
                place_of_service="23",
                billed_amount=Decimal("1750.00"),
                paid_amount=Decimal("40.00"),
            ),
        ],
    )
    res = detector.detect_anomaly(mock_session, claim)
    assert res.evaluation_scope == "LINE_LEVEL_AGGREGATION"
    assert res.line_attribution_status == "LINE_LEVEL_PAID"
    assert res.evaluated_line_count == 2
    assert res.total_line_count == 2
    assert res.is_anomaly is True
    assert res.severity == "HIGH"
    assert len(res.line_results) == 2
    assert res.line_results[0].is_anomaly is False
    assert res.line_results[0].paid_amount == 60.00
    assert res.line_results[1].is_anomaly is True
    assert res.line_results[1].paid_amount == 40.00
    assert any("[Line #2 · CPT 99285]" in f.explanation for f in res.contributing_factors)


def test_anomaly_detector_multiline_identical_cpt_claim_paid_only_normalizes_without_fabricating_lines():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []
    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "supports_dollar_payment_scoring": True,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    # 2 identical CPT 99213 lines, claim paid = $112.00 ($56.00/unit vs $55.85 median -> NORMAL)
    claim = AnomalyInput(
        claim_id="CLM-HOMOGENEOUS",
        currency="USD",
        billed_amount=Decimal("500.00"),
        paid_amount=Decimal("112.00"),
        lines=[
            AnomalyLineInput(
                line_number=1,
                service_code="99213",
                place_of_service="11",
                billed_amount=Decimal("250.00"),
                paid_amount=None,
                units=Decimal("1"),
            ),
            AnomalyLineInput(
                line_number=2,
                service_code="99213",
                place_of_service="22",
                billed_amount=Decimal("250.00"),
                paid_amount=None,
                units=Decimal("1"),
            ),
        ],
    )
    res = detector.detect_anomaly(mock_session, claim)
    assert res.evaluation_scope == "CLAIM_LEVEL_HOMOGENEOUS"
    assert res.line_attribution_status == "CLAIM_LEVEL_ONLY_HOMOGENEOUS"
    assert res.evaluation_status == "EVALUATED"
    assert res.is_anomaly is False
    assert res.severity == "NORMAL"
    assert res.features_evaluated["normalized_per_unit_paid_amount"] == 56.0
    # Line-level results MUST stay distinct & NOT_EVALUATED (no fabricated line attribution)
    assert len(res.line_results) == 2
    assert all(lr.evaluation_status == "NOT_EVALUATED" for lr in res.line_results)
    assert all(lr.paid_data_source == "CLAIM_HEADER_UNATTRIBUTABLE" for lr in res.line_results)
    assert any("differs or is partially missing" in lim for lim in res.limitations)


def test_anomaly_detector_multiline_heterogeneous_cpts_claim_paid_only_marks_unattributable():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []
    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "service_code": "99213",
        "currency": "USD",
        "valid_initial_paid_count": 107,
        "initial_paid_median": 55.85,
        "supports_dollar_payment_scoring": True,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    claim = AnomalyInput(
        claim_id="CLM-MIXED-HEADER-ONLY",
        currency="USD",
        billed_amount=Decimal("1000.00"),
        paid_amount=Decimal("250.00"),
        lines=[
            AnomalyLineInput(line_number=1, service_code="99213", billed_amount=Decimal("250.00")),
            AnomalyLineInput(line_number=2, service_code="71046", billed_amount=Decimal("750.00")),
        ],
    )
    res = detector.detect_anomaly(mock_session, claim)
    assert res.evaluation_status == "NOT_EVALUATED"
    assert res.anomaly_score is None
    assert res.severity == "INSUFFICIENT_DATA"
    assert res.evaluation_scope == "UNATTRIBUTABLE_CLAIM_LEVEL"
    assert res.line_attribution_status == "UNATTRIBUTABLE_MIXED_CLAIM_PAYMENT"
    assert all(lr.evaluation_status == "NOT_EVALUATED" for lr in res.line_results)
    assert all(lr.paid_data_source == "CLAIM_HEADER_UNATTRIBUTABLE" for lr in res.line_results)


def test_anomaly_detector_multiline_missing_paid_and_mixed_benchmark_availability():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    def _puf_mixed(_db, service_code, pos=None):
        if service_code == "99213":
            return {
                "service_code": "99213",
        "currency": "USD",
                "valid_initial_paid_count": 3,
                "initial_paid_median": 39.98,
                "is_low_sample": True,
                "reliability_explanation": "Limited statistical reliability: only 3 records.",
                "supports_dollar_payment_scoring": True,
            }
        return None

    mock_puf = MagicMock()
    mock_puf.get_benchmark.side_effect = _puf_mixed

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    # Case A: missing paid amounts across multiple lines
    unpaid = detector.detect_anomaly(
        mock_session,
        AnomalyInput(
            claim_id="CLM-MULTI-UNPAID",
        currency="USD",
            lines=[
                AnomalyLineInput(line_number=1, service_code="99213", place_of_service="11"),
                AnomalyLineInput(line_number=2, service_code="UNSEEN", place_of_service="11"),
            ],
        ),
    )
    assert unpaid.evaluation_status == "NOT_EVALUATED"
    assert unpaid.anomaly_score is None
    assert unpaid.line_attribution_status == "NO_PAYMENT_DATA"
    assert unpaid.line_results[0].external_benchmark_available is True
    assert unpaid.line_results[1].external_benchmark_available is False
    assert any("Limited statistical reliability" in w for w in unpaid.warnings)

    # Case B: mixed benchmark availability with line-level paid amounts
    mixed = detector.detect_anomaly(
        mock_session,
        AnomalyInput(
            claim_id="CLM-MIXED-BENCH",
        currency="USD",
            paid_amount=Decimal("139.98"),
            lines=[
                AnomalyLineInput(
                    line_number=1,
                    service_code="99213",
                    place_of_service="11",
                    billed_amount=Decimal("250.00"),
                    paid_amount=Decimal("39.98"),
                ),
                AnomalyLineInput(
                    line_number=2,
                    service_code="UNSEEN",
                    place_of_service="11",
                    billed_amount=Decimal("200.00"),
                    paid_amount=Decimal("100.00"),
                ),
            ],
        ),
    )
    assert mixed.evaluation_scope == "LINE_LEVEL_AGGREGATION"
    assert mixed.evaluated_line_count == 1
    assert mixed.total_line_count == 2
    assert mixed.line_results[0].evaluation_status == "EVALUATED"
    assert mixed.line_results[1].evaluation_status == "NOT_EVALUATED"
    assert any("1 of 2 service line(s) (#2)" in lim for lim in mixed.limitations)


def test_anomaly_detector_ratio_only_puf_dataset_returns_not_evaluated():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []
    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "dataset_type": "AIR_AMBULANCE",
        "service_code": "A0426",
        "currency": "USD",
        "supports_dollar_payment_scoring": False,
        "effective_sample_size": 13,
        "valid_initial_paid_count": 0,
        "qpa_pct_of_median_median": 0.65,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    res = detector.detect_anomaly(
        mock_session,
        AnomalyInput(
            claim_id="CLM-AA-RATIO",
        currency="USD",
            service_code="A0426",
            billed_amount=Decimal("15000.00"),
            paid_amount=Decimal("5000.00"),
        ),
    )
    assert res.evaluation_status == "NOT_EVALUATED"
    assert res.anomaly_score is None
    assert res.external_benchmark_available is True
    assert "ratio/outcome metrics" in (res.not_evaluated_reason or "")


def test_anomaly_detector_benchmark_vs_evaluation_separation_global_matrix():
    # 1. Missing paid amount + PUF retrieved -> informational only, NO false fallback warning
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []
    mock_puf = MagicMock()
    mock_puf.get_benchmark.return_value = {
        "dataset_type": "QPA_OFFERS",
        "service_code": "70551",
        "currency": "USD",
        "valid_initial_paid_count": 2165,
        "valid_qpa_count": 1968,
        "valid_offers_count": 1983,
        "matching_record_count": 2167,
        "initial_paid_median": 134.47,
        "qpa_median": 152.96,
        "prevailing_offer_median": 616.20,
        "actual_pos_scope": "ALL_POS",
        "supports_dollar_payment_scoring": True,
    }
    detector = PaymentAnomalyDetector(puf_service=mock_puf)

    res_unpaid = detector.detect_anomaly(
        mock_session,
        AnomalyInput(
            claim_id="CLM-MATRIX-UNPAID-PUF",
        currency="USD",
            lines=[AnomalyLineInput(line_number=1, service_code="70551", place_of_service=None)],
        ),
    )
    assert res_unpaid.evaluation_status == "NOT_EVALUATED"
    assert res_unpaid.anomaly_decision == "NOT_EVALUATED"
    assert res_unpaid.anomaly_score is None
    assert res_unpaid.external_benchmark_available is True
    assert res_unpaid.actual_benchmark_source == "NONE"
    assert res_unpaid.internal_comparison_used is False
    assert (
        res_unpaid.methodology_summary
        == "Single-line benchmark lookup completed. Payment anomaly evaluation was skipped because the paid amount is unavailable."
    )
    joined_unpaid = " ".join(res_unpaid.warnings).lower()
    assert "informational context" in joined_unpaid
    assert "no scoring benchmark was applied" in joined_unpaid
    assert "fell back to broader" not in joined_unpaid

    # 2. Missing paid amount + PUF unavailable
    mock_puf_none = MagicMock()
    mock_puf_none.get_benchmark.return_value = None
    res_unpaid_nopuf = PaymentAnomalyDetector(puf_service=mock_puf_none).detect_anomaly(
        mock_session,
        AnomalyInput(
            claim_id="CLM-MATRIX-UNPAID-NOPUF",
        currency="USD",
            lines=[AnomalyLineInput(line_number=1, service_code="UNSEEN", place_of_service=None)],
        ),
    )
    assert res_unpaid_nopuf.evaluation_status == "NOT_EVALUATED"
    assert res_unpaid_nopuf.anomaly_score is None
    assert res_unpaid_nopuf.external_benchmark_available is False
    assert res_unpaid_nopuf.actual_benchmark_source == "NONE"
    assert "no usable comparison benchmark" in (res_unpaid_nopuf.methodology_summary or "").lower()

    # 3. Paid available (matching PUF median) + PUF available -> EVALUATED with score 0.0 (not NULL!)
    res_paid_ok = detector.detect_anomaly(
        mock_session,
        AnomalyInput(
            claim_id="CLM-MATRIX-PAID-NORMAL",
        currency="USD",
            paid_amount=Decimal("134.47"),
            lines=[
                AnomalyLineInput(
                    line_number=1,
                    service_code="70551",
                    billed_amount=Decimal("500.00"),
                    paid_amount=Decimal("134.47"),
                )
            ],
        ),
    )
    assert res_paid_ok.evaluation_status == "EVALUATED"
    assert res_paid_ok.anomaly_decision == "NO_ANOMALY_DETECTED"
    assert res_paid_ok.anomaly_score == 0.0
    assert res_paid_ok.actual_benchmark_source == "EXTERNAL_CMS_PUF"
    assert "evaluated directly against matching external CMS PUF" in (res_paid_ok.methodology_summary or "")

    # 4. Internal payer cohort sufficient (>= 15) vs insufficient fallback to service code
    mock_session_int = MagicMock()
    mock_session_int.execute.return_value.fetchall.side_effect = [
        _generate_mock_cohort(18),
    ]
    res_payer = PaymentAnomalyDetector(puf_service=mock_puf).detect_anomaly(
        mock_session_int,
        AnomalyInput(
            claim_id="CLM-INT-PAYER",
        currency="USD",
            payer_id="PAY-SUFF",
            billed_amount=Decimal("6000.00"),
            paid_amount=Decimal("2500.00"),
            lines=[AnomalyLineInput(line_number=1, service_code="70551", paid_amount=Decimal("2500.00"))],
        ),
    )
    assert res_payer.actual_benchmark_source == "INTERNAL_PAYER_COHORT"
    assert res_payer.internal_comparison_used is True
    assert res_payer.internal_payer_cohort_size == 18
