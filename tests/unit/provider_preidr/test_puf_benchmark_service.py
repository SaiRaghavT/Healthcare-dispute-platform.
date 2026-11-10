from unittest.mock import MagicMock
import pytest

from backend.app.modules.provider_preidr.services.puf_benchmark_service import (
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

    # Create service with max_cache_size=2
    service = PUFBenchmarkService(cache_enabled=True, max_cache_size=2)
    service.get_benchmark(mock_session, service_code="CODE1")
    service.get_benchmark(mock_session, service_code="CODE2")
    assert len(service._cache) == 2

    # Query CODE3 -> should evict CODE1 (oldest)
    service.get_benchmark(mock_session, service_code="CODE3")
    assert len(service._cache) == 2
    assert "CODE1:ALL" not in service._cache
    assert "CODE2:ALL" in service._cache
    assert "CODE3:ALL" in service._cache
