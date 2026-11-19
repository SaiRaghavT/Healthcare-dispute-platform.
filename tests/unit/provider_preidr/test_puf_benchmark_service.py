from unittest.mock import MagicMock

from backend.app.modules.provider_preidr.services.A03_underpayment_detection.puf_benchmark_service import (
    PUFBenchmarkService,
)


def test_puf_benchmark_service_parsing_and_quantiles():
    mock_session = MagicMock()
    # Mocking rows returned: (qpa, initial_paid, prevailing_offer)
    mock_session.execute.return_value.fetchall.return_value = [
        ("100.00", "80.00", "300.00"),
        ("200.00", "150.00", "500.00"),
        ("300.00", "220.00", "700.00"),
        ("400.00", "310.00", "900.00"),
        ("^", "REDACTED", "*"),  # Suppression tokens should be ignored
        ("500.00", "400.00", "1100.00"),
    ]

    service = PUFBenchmarkService(cache_enabled=False)
    bench = service.get_benchmark(mock_session, service_code="99285")

    assert bench is not None
    assert bench["indicator_type"] == "EXTERNAL_REFERENCE_INDICATOR"
    assert "Historical CMS Federal IDR" in bench["reference_description"]
    assert bench["service_code"] == "99285"
    assert bench["total_puf_records_sampled"] == 6
    assert bench["valid_qpa_count"] == 5
    assert bench["qpa_median"] == 300.00
    assert bench["valid_initial_paid_count"] == 5
    assert bench["initial_paid_median"] == 220.00
    assert bench["prevailing_offer_median"] == 700.00
    assert "is_low_sample" not in bench
    assert bench["reliability_status"] == "UNCLASSIFIED"
    assert bench["reliability_criteria_documented"] is False
    assert bench["min_recommended_sample_size"] is None
    assert bench["supports_dollar_payment_scoring"] is True
    assert "Initial Paid: 5 valid" in bench["reliability_explanation"]
    assert "QPA: 5 valid" in bench["reliability_explanation"]
    assert "Prevailing Offer: 5 valid" in bench["reliability_explanation"]


def test_puf_benchmark_service_empty_results():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = []

    service = PUFBenchmarkService(cache_enabled=False)
    bench = service.get_benchmark(mock_session, service_code="NONEXISTENT")
    assert bench is None


def test_puf_benchmark_service_caching_and_lru_eviction():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = [
        ("150.00", "100.00", "400.00")
    ]

    service = PUFBenchmarkService(cache_enabled=True, max_cache_size=2)
    service.get_benchmark(mock_session, service_code="CODE1")
    service.get_benchmark(mock_session, service_code="CODE2")
    assert len(service._cache) == 2

    # Query CODE3 -> should evict CODE1 (oldest)
    service.get_benchmark(mock_session, service_code="CODE3")
    assert len(service._cache) == 2
    assert not any("CODE1:" in k for k in service._cache)
    assert any("CODE2:" in k for k in service._cache)
    assert any("CODE3:" in k for k in service._cache)


def test_puf_benchmark_service_provenance_suppression_and_service_years():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.return_value = [
        ("70.00", "55.85", "300.00", "2025"),
        ("^", "60.00", "+", "2025"),
        ("-5.00", "*", "N/A", "2024"),
        (None, "50.00", "319.20", "2025"),
    ]

    service = PUFBenchmarkService(cache_enabled=False)
    bench = service.get_benchmark(mock_session, service_code="99213")

    assert bench is not None
    assert bench["dataset_type"] == "QPA_OFFERS"
    assert bench["dataset_version"] == "CMS Federal IDR QPA_OFFERS"
    # Year of Service must be cleanly separated and NEVER labeled as reporting_periods
    assert "reporting_periods" not in bench
    assert bench["service_years"] == ["2024", "2025"]
    assert bench["currency"] == "USD"
    assert bench["total_puf_records_sampled"] == 4
    assert bench["matching_record_count"] == 4
    assert bench["valid_qpa_count"] == 1
    assert bench["suppressed_qpa_count"] == 1
    assert bench["invalid_or_unavailable_qpa_count"] == 2
    assert bench["valid_initial_paid_count"] == 3
    assert bench["suppressed_initial_paid_count"] == 1
    assert bench["invalid_or_unavailable_initial_paid_count"] == 0
    assert bench["initial_paid_median"] == 55.85
    assert bench["valid_offers_count"] == 2
    assert bench["suppressed_offers_count"] == 2
    assert bench["invalid_or_unavailable_offers_count"] == 0
    assert bench["sampling_methodology"] == "COMPLETE_POPULATION"
    assert bench["is_truncated_sample"] is False


def test_puf_benchmark_service_sql_uses_deterministic_order_and_marks_truncation():
    mock_session = MagicMock()
    # Return max_samples + 1 rows (e.g. 4 rows when max_samples=3) to trigger truncation indicator
    mock_session.execute.return_value.fetchall.return_value = [
        ("100.00", "90.00", "300.00", "2025"),
        ("200.00", "110.00", "400.00", "2025"),
        ("300.00", "130.00", "500.00", "2025"),
        ("999.00", "999.00", "999.00", "2025"),
    ]

    service = PUFBenchmarkService(cache_enabled=False)
    bench = service.get_benchmark(mock_session, service_code="99284", max_samples=3)

    assert bench is not None
    executed_sql = str(mock_session.execute.call_args[0][0])
    assert "ORDER BY benchmark_record_id ASC" in executed_sql
    assert bench["total_puf_records_sampled"] == 3
    assert bench["is_truncated_sample"] is True
    assert bench["sampling_methodology"] == "DETERMINISTIC_ORDERED_SAMPLE"
    assert bench["initial_paid_median"] == 110.00


def test_puf_benchmark_service_pos_fallback_on_zero_rows():
    mock_session = MagicMock()
    mock_session.execute.return_value.fetchall.side_effect = [
        [],  # POS=11 returns 0 rows
        [("100.00", "80.00", "200.00", "2025")] * 20,  # Fallback code-wide returns 20 rows
    ]

    service = PUFBenchmarkService(cache_enabled=False)
    bench = service.get_benchmark(mock_session, service_code="99285", place_of_service="11")

    assert bench is not None
    assert bench["place_of_service"] is None
    assert bench["requested_place_of_service"] == "11"
    assert bench["actual_pos_scope"] == "ALL_POS_FALLBACK"
    assert bench["benchmark_scope"] == "SERVICE_CODE_ALL_POS"
    assert bench["fallback_applied"] is True
    assert "broadened to all Places of Service" in bench["fallback_reason"]
    assert bench["reliability_status"] == "UNCLASSIFIED"
    assert bench["reliability_criteria_documented"] is False
    assert bench["min_recommended_sample_size"] is None
    assert "is_low_sample" not in bench


def test_puf_benchmark_service_ratio_dataset_disables_dollar_scoring():
    service = PUFBenchmarkService(cache_enabled=False)
    alt = [{"dataset_type": "GENERAL_OON", "matching_record_count": 12}]
    res = service._assemble_ratio_dataset_result(
        dataset_type="AIR_AMBULANCE",
        rows=[
            ("0.50", "3.00", "1.10", "3.00", "595", "In Favor of Provider/Facility/AA Provider"),
            ("0.70", "4.00", "1.50", "4.00", "650", "In Favor of Health Plan/Issuer"),
        ],
        exact_agg=None,
        clean_code="A0426",
        requested_pos=None,
        used_pos=None,
        pos_filtered=False,
        fallback_applied=False,
        fallback_reason=None,
        pub_year=2025,
        pub_quarter=4,
        file_names=["federal-idr-puf-2025-q4-oon-air-ambulance.csv"],
        file_ids=["file-aa-1"],
        selection_reason="Selected AIR_AMBULANCE because QPA_OFFERS had 0 matches.",
        alternative_datasets=alt,
    )

    assert res["dataset_type"] == "AIR_AMBULANCE"
    assert res["publication_reporting_year"] == 2025
    assert res["publication_reporting_quarter"] == 4
    assert res["publication_release"] == "2025 Q4"
    assert res["source_file_names"] == ["federal-idr-puf-2025-q4-oon-air-ambulance.csv"]
    assert res["supports_dollar_payment_scoring"] is False
    assert res["metric_unit"] == "RATIO_TO_QPA"
    assert res["currency"] is None
    assert res["initial_paid_median"] is None
    assert res["qpa_pct_of_median_median"] == 0.6
    assert res["prevailing_offer_pct_of_qpa_median"] == 3.5
    assert res["provider_favored_rate"] == 0.5
    assert "is_low_sample" not in res
    assert res["reliability_status"] == "UNCLASSIFIED"
    assert res["min_recommended_sample_size"] is None
    assert res["alternative_datasets_available"] == alt
