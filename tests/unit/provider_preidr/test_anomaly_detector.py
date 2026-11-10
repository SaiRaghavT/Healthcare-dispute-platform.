from decimal import Decimal
from unittest.mock import MagicMock
import pytest

from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyInput,
)
from backend.app.modules.provider_preidr.services.anomaly_detector import (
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


def test_anomaly_detector_normal_claim():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = _generate_mock_cohort(30)

    detector = PaymentAnomalyDetector()
    claim = AnomalyInput(
        claim_id="CLM-NORM-01",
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
        "valid_initial_paid_count": 50,
        "initial_paid_median": 250.00,
        "qpa_median": 300.00,
    }

    detector = PaymentAnomalyDetector(puf_service=mock_puf)
    # Paid is $50 (20% of CMS PUF median of $250)
    claim = AnomalyInput(
        claim_id="CLM-PUF-04",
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
