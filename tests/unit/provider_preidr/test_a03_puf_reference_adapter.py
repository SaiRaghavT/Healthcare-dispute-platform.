"""
Unit tests for A03 CMS PUF Reference Adapter.

Verifies:
- QPA_OFFERS reference conversion with currency USD.
- GENERAL_OON and AIR_AMBULANCE reference conversion with currency None.
- Preservation of complete provenance (files, IDs, release, reporting period).
- Safe handling of PENDING validation states without misrepresenting them as verified.
- Safe handling of ALL_VALID and missing validation statuses.
- Safe handling of suppressed, empty, or malformed records.
- Strict prohibition on promotion to VerifiedContractBenchmark.
- Delegation to PUFBenchmarkService without SQL duplication.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock
import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.a03_puf_reference_adapter import (
    PUFReferenceAdapter,
    convert_puf_benchmark,
    get_puf_reference_signals,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    VerifiedContractBenchmark,
)


def _sample_qpa_offers_payload() -> dict:
    return {
        "dataset_type": "QPA_OFFERS",
        "dataset_version": "CMS Federal IDR QPA_OFFERS · Release 2025 Q4",
        "publication_reporting_year": 2025,
        "publication_reporting_quarter": 4,
        "publication_release": "2025 Q4",
        "source_file_names": ["federal-idr-puf-2025-q4-qpa-offers.csv"],
        "source_file_ids": ["file-qpa-101"],
        "service_years": ["2024", "2025"],
        "service_code": "99213",
        "place_of_service": "11",
        "requested_place_of_service": "11",
        "actual_pos_scope": "EXACT_POS",
        "total_puf_records_sampled": 10,
        "matching_record_count": 10,
        "total_population_count": 10,
        "indicator_type": "EXTERNAL_REFERENCE_INDICATOR",
        "metric_unit": "CURRENCY",
        "supports_dollar_payment_scoring": True,
        "currency": "USD",
        "fallback_applied": False,
        "fallback_reason": None,
        "valid_initial_paid_count": 8,
        "suppressed_initial_paid_count": 1,
        "invalid_or_unavailable_initial_paid_count": 1,
        "initial_paid_median": 120.50,
        "valid_qpa_count": 9,
        "suppressed_qpa_count": 1,
        "invalid_or_unavailable_qpa_count": 0,
        "qpa_median": 150.00,
        "qpa_q25": 130.00,
        "qpa_q75": 180.00,
        "valid_offers_count": 7,
        "suppressed_offers_count": 2,
        "invalid_or_unavailable_offers_count": 1,
        "prevailing_offer_median": 210.00,
        "valid_record_count": 0,
        "pending_record_count": 10,
        "row_validation_summary": "INCLUDES_PENDING",
        "reliability_status": "UNCLASSIFIED",
        "reliability_explanation": "Sample contains 10 records",
        "reliability_limitations": [
            "Sample contains 10 unvalidated (PENDING) CMS PUF record(s); import completion does not verify individual row integrity."
        ],
    }


def _sample_general_oon_payload() -> dict:
    return {
        "dataset_type": "GENERAL_OON",
        "dataset_version": "CMS Federal IDR GENERAL_OON · Release 2025 Q4",
        "publication_reporting_year": 2025,
        "publication_reporting_quarter": 4,
        "publication_release": "2025 Q4",
        "source_file_names": ["federal-idr-puf-2025-q4-oon-general.csv"],
        "source_file_ids": ["file-oon-201"],
        "service_years": ["2025"],
        "service_code": "99285",
        "place_of_service": None,
        "requested_place_of_service": "23",
        "actual_pos_scope": "ALL_POS_FALLBACK",
        "total_puf_records_sampled": 15,
        "indicator_type": "EXTERNAL_REFERENCE_INDICATOR",
        "metric_unit": "RATIO_TO_QPA",
        "supports_dollar_payment_scoring": False,
        "currency": None,
        "fallback_applied": True,
        "fallback_reason": "Broadened to all Places of Service.",
        "valid_qpa_pct_of_median_count": 14,
        "suppressed_qpa_pct_of_median_count": 1,
        "invalid_or_unavailable_qpa_pct_of_median_count": 0,
        "qpa_pct_of_median_median": 0.8525,
        "valid_prevailing_offer_pct_of_qpa_count": 12,
        "suppressed_prevailing_offer_pct_of_qpa_count": 3,
        "invalid_or_unavailable_prevailing_offer_pct_of_qpa_count": 0,
        "prevailing_offer_pct_of_qpa_median": 2.1050,
        "valid_health_plan_offer_pct_of_qpa_count": 13,
        "health_plan_offer_pct_of_qpa_median": 1.0500,
        "valid_provider_offer_pct_of_qpa_count": 13,
        "provider_offer_pct_of_qpa_median": 2.5000,
        "valid_record_count": 15,
        "pending_record_count": 0,
        "row_validation_summary": "ALL_VALID",
        "reliability_limitations": [
            "CMS PUF GENERAL_OON publishes QPA-relative ratio disclosures rather than dollar Initial Payment amounts."
        ],
    }


def _sample_air_ambulance_payload() -> dict:
    return {
        "dataset_type": "AIR_AMBULANCE",
        "dataset_version": "CMS Federal IDR AIR_AMBULANCE · Release 2025 Q3",
        "publication_reporting_year": 2025,
        "publication_reporting_quarter": 3,
        "publication_release": "2025 Q3",
        "source_file_names": ["federal-idr-puf-2025-q3-oon-air-ambulance.csv"],
        "source_file_ids": ["file-aa-301"],
        "service_years": ["2025"],
        "service_code": "A0426",
        "place_of_service": None,
        "actual_pos_scope": "ALL_POS",
        "total_puf_records_sampled": 8,
        "indicator_type": "EXTERNAL_REFERENCE_INDICATOR",
        "metric_unit": "RATIO_TO_QPA",
        "supports_dollar_payment_scoring": False,
        "currency": None,
        "fallback_applied": False,
        "valid_qpa_pct_of_median_count": 8,
        "qpa_pct_of_median_median": 0.6500,
        "valid_prevailing_offer_pct_of_qpa_count": 7,
        "prevailing_offer_pct_of_qpa_median": 3.7500,
        "valid_record_count": 0,
        "pending_record_count": 8,
        "row_validation_summary": "INCLUDES_PENDING",
    }


def test_qpa_offers_reference_conversion():
    payload = _sample_qpa_offers_payload()
    signals = convert_puf_benchmark(payload)

    assert len(signals) == 3
    for s in signals:
        assert isinstance(s, BenchmarkReferenceSignal)
        assert s.reference_type == BenchmarkReferenceType.CMS_PUF
        assert s.currency == "USD"
        assert s.service_code == "99213"
        assert s.geography == "11"
        assert s.reference_period_start == date(2025, 10, 1)
        assert s.reference_period_end == date(2025, 12, 31)
        assert s.is_authoritative_contractual_evidence is False

    # Check amounts and metric distinctions
    amounts = {s.reference_amount for s in signals}
    assert Decimal("120.50") in amounts  # initial_paid_median
    assert Decimal("150.00") in amounts  # qpa_median
    assert Decimal("210.00") in amounts  # prevailing_offer_median


def test_general_oon_reference_conversion():
    payload = _sample_general_oon_payload()
    signals = convert_puf_benchmark(payload)

    assert len(signals) == 4
    for s in signals:
        assert isinstance(s, BenchmarkReferenceSignal)
        assert s.reference_type == BenchmarkReferenceType.CMS_PUF
        assert s.currency is None  # Ratio dataset MUST NOT have a currency
        assert s.service_code == "99285"
        assert s.geography is None  # Fallback ALL_POS
        assert s.reference_period_start == date(2025, 10, 1)
        assert s.reference_period_end == date(2025, 12, 31)
        assert s.is_authoritative_contractual_evidence is False

    amounts = {s.reference_amount for s in signals}
    assert Decimal("0.8525") in amounts
    assert Decimal("2.1050") in amounts
    assert Decimal("1.0500") in amounts
    assert Decimal("2.5000") in amounts


def test_air_ambulance_reference_conversion():
    payload = _sample_air_ambulance_payload()
    signals = convert_puf_benchmark(payload)

    assert len(signals) == 2
    for s in signals:
        assert isinstance(s, BenchmarkReferenceSignal)
        assert s.currency is None
        assert s.service_code == "A0426"
        assert s.reference_period_start == date(2025, 7, 1)
        assert s.reference_period_end == date(2025, 9, 30)


def test_pending_validation_state_preserved():
    payload = _sample_qpa_offers_payload()
    payload["pending_record_count"] = 10
    payload["valid_record_count"] = 0
    payload["row_validation_summary"] = "INCLUDES_PENDING"

    signals = convert_puf_benchmark(payload)
    assert len(signals) > 0
    for s in signals:
        assert "INCLUDES_PENDING" in s.source_description
        assert "10 pending unvalidated record(s)" in s.source_description
        assert "ALL_VALID" not in s.source_description


def test_all_valid_validation_state_preserved():
    payload = _sample_general_oon_payload()
    signals = convert_puf_benchmark(payload)
    for s in signals:
        assert "Row Validation: ALL_VALID (15 record(s) verified)" in s.source_description
        assert "INCLUDES_PENDING" not in s.source_description


def test_missing_validation_status_handled_safely():
    payload = _sample_qpa_offers_payload()
    del payload["row_validation_summary"]
    del payload["pending_record_count"]
    del payload["valid_record_count"]

    signals = convert_puf_benchmark(payload)
    assert len(signals) > 0
    for s in signals:
        assert "Row Validation: UNKNOWN_OR_UNVALIDATED" in s.source_description


def test_suppressed_records_handled_safely():
    payload = _sample_qpa_offers_payload()
    # Suppress all values
    payload["initial_paid_median"] = None
    payload["qpa_median"] = None
    payload["prevailing_offer_median"] = None

    signals = convert_puf_benchmark(payload)
    assert signals == ()


def test_empty_or_none_puf_results():
    assert convert_puf_benchmark(None) == ()
    assert convert_puf_benchmark({}) == ()
    assert convert_puf_benchmark({"total_puf_records_sampled": 0}) == ()
    assert convert_puf_benchmark({"dataset_type": "UNKNOWN"}) == ()


def test_provenance_preservation():
    payload = _sample_qpa_offers_payload()
    signals = convert_puf_benchmark(payload)

    for s in signals:
        desc = s.source_description
        assert "CMS Federal IDR Public Use File (PUF) Reference: QPA_OFFERS" in desc
        assert "federal-idr-puf-2025-q4-qpa-offers.csv" in desc
        assert "file-qpa-101" in desc
        assert "Release: 2025 Q4" in desc
        assert "Reporting Year: 2025, Quarter: 4" in desc
        assert "Service Code 99213" in desc
        assert "Service Years Represented: 2024, 2025" in desc


def test_currency_versus_ratio_separation():
    qpa_signals = convert_puf_benchmark(_sample_qpa_offers_payload())
    for s in qpa_signals:
        assert s.currency == "USD"
        assert "CURRENCY (USD)" in s.source_description

    oon_signals = convert_puf_benchmark(_sample_general_oon_payload())
    for s in oon_signals:
        assert s.currency is None
        assert "RATIO_TO_QPA" in s.source_description

    aa_signals = convert_puf_benchmark(_sample_air_ambulance_payload())
    for s in aa_signals:
        assert s.currency is None
        assert "RATIO_TO_QPA" in s.source_description


def test_never_promotes_to_verified_contract_benchmark():
    payload = _sample_qpa_offers_payload()
    signals = convert_puf_benchmark(payload)

    for s in signals:
        # Strictly BenchmarkReferenceSignal, never VerifiedContractBenchmark
        assert isinstance(s, BenchmarkReferenceSignal)
        assert not isinstance(s, VerifiedContractBenchmark)
        assert s.is_authoritative_contractual_evidence is False

        # Verify that schema rejects attempting to mark it authoritative
        with pytest.raises(Exception):
            BenchmarkReferenceSignal(
                reference_id=s.reference_id,
                reference_type=s.reference_type,
                reference_amount=s.reference_amount,
                source_description="Test",
                is_authoritative_contractual_evidence=True,
            )


def test_malformed_values_handled_defensively():
    payload = _sample_qpa_offers_payload()
    payload["initial_paid_median"] = "INVALID_NUMERIC"
    payload["qpa_median"] = -10.0  # Negative amount rejected
    payload["prevailing_offer_median"] = 250.00  # Valid

    signals = convert_puf_benchmark(payload)
    # Only prevailing_offer_median should convert
    assert len(signals) == 1
    assert signals[0].reference_amount == Decimal("250.00")


def test_primary_only_option():
    payload = _sample_qpa_offers_payload()
    signals = convert_puf_benchmark(payload, primary_only=True)
    assert len(signals) == 1
    assert signals[0].reference_amount == Decimal("120.50")


def test_adapter_delegation_to_service():
    mock_service = MagicMock()
    mock_service.get_benchmark.return_value = _sample_qpa_offers_payload()
    mock_session = MagicMock()

    signals = get_puf_reference_signals(
        mock_session,
        service_code="99213",
        place_of_service="11",
        dataset_type="QPA_OFFERS",
        reporting_year=2025,
        reporting_quarter=4,
        puf_service=mock_service,
    )

    mock_service.get_benchmark.assert_called_once_with(
        mock_session,
        service_code="99213",
        place_of_service="11",
        dataset_type="QPA_OFFERS",
        reporting_year=2025,
        reporting_quarter=4,
        max_samples=256,
    )
    assert len(signals) == 3

