from collections import OrderedDict
import statistics
from decimal import Decimal
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session

SUPPRESSION_TOKENS = {"^", "+", "*", "REDACTED", "N/A", "N/R", ""}
DEFAULT_MAX_CACHE_SIZE = 256


class PUFBenchmarkService:
    """
    Service to query empirical CMS Federal IDR Public Use File (PUF) records.

    IMPORTANT COMPARABILITY CLARIFICATION:
    CMS PUF data represents historical dispute disclosures under the Federal No Surprises
    Act (NSA). The Initial Payment Amount and QPA values reflect pre-arbitration statutory
    amounts for claims that providers disputed and escalated to federal IDR.
    Consequently, these metrics serve as an EXTERNAL_REFERENCE_INDICATOR, NOT as
    representative in-network market payment rates or contracted fee schedules.
    """

    def __init__(
        self,
        cache_enabled: bool = True,
        max_cache_size: int = DEFAULT_MAX_CACHE_SIZE,
    ):
        self._cache: OrderedDict[str, dict[str, Any] | None] = OrderedDict()
        self._cache_enabled = cache_enabled
        self._max_cache_size = max_cache_size

    def get_benchmark(
        self,
        db_session: Session,
        service_code: str,
        place_of_service: str | None = None,
        max_samples: int = 500,
    ) -> dict[str, Any] | None:
        """
        Fetch empirical CMS PUF external reference metrics for a specific service code.
        Queries dataset_type = 'QPA_OFFERS'.
        """
        if not service_code or not service_code.strip():
            return None

        clean_code = service_code.strip()
        cache_key = f"{clean_code}:{place_of_service or 'ALL'}"
        if self._cache_enabled and cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key]

        sql = """
            SELECT 
                metrics->>'QPA' as qpa,
                metrics->>'Initial Payment Amount' as initial_paid,
                metrics->>'Prevailing Offer' as prevailing_offer
            FROM puf_benchmark_record
            WHERE dataset_type = 'QPA_OFFERS'
              AND dimensions->>'Service Code' = :code
        """
        params: dict[str, Any] = {"code": clean_code}

        if place_of_service and place_of_service.strip():
            sql += " AND dimensions->>'Place of Service Code' = :pos"
            params["pos"] = place_of_service.strip()

        sql += f" LIMIT {max_samples}"

        rows = db_session.execute(text(sql), params).fetchall()

        # If filtered query by POS yielded 0, fall back to code-only
        if not rows and place_of_service:
            fallback_sql = f"""
                SELECT 
                    metrics->>'QPA' as qpa,
                    metrics->>'Initial Payment Amount' as initial_paid,
                    metrics->>'Prevailing Offer' as prevailing_offer
                FROM puf_benchmark_record
                WHERE dataset_type = 'QPA_OFFERS'
                  AND dimensions->>'Service Code' = :code
                LIMIT {max_samples}
            """
            rows = db_session.execute(text(fallback_sql), {"code": clean_code}).fetchall()

        if not rows:
            if self._cache_enabled:
                self._record_cache(cache_key, None)
            return None

        def parse_float(val: str | None) -> float | None:
            if not val or val in SUPPRESSION_TOKENS:
                return None
            try:
                return float(val)
            except (ValueError, TypeError):
                return None

        qpas = [parse_float(r[0]) for r in rows if parse_float(r[0]) is not None]
        initial_paids = [parse_float(r[1]) for r in rows if parse_float(r[1]) is not None]
        offers = [parse_float(r[2]) for r in rows if parse_float(r[2]) is not None]

        benchmark_result = {
            "indicator_type": "EXTERNAL_REFERENCE_INDICATOR",
            "reference_description": (
                "Historical CMS Federal IDR QPA & Offers public dataset disclosures. "
                "Serves as an external reference indicator for disputed claims under the No Surprises Act, "
                "not a general in-network commercial market payment rate."
            ),
            "service_code": clean_code,
            "place_of_service": place_of_service,
            "total_puf_records_sampled": len(rows),
            "valid_qpa_count": len(qpas),
            "qpa_median": round(statistics.median(qpas), 2) if qpas else None,
            "qpa_q25": round(statistics.quantiles(qpas, n=4)[0], 2) if len(qpas) >= 4 else None,
            "qpa_q75": round(statistics.quantiles(qpas, n=4)[2], 2) if len(qpas) >= 4 else None,
            "valid_initial_paid_count": len(initial_paids),
            "initial_paid_median": round(statistics.median(initial_paids), 2) if initial_paids else None,
            "valid_offers_count": len(offers),
            "prevailing_offer_median": round(statistics.median(offers), 2) if offers else None,
        }

        if self._cache_enabled:
            self._record_cache(cache_key, benchmark_result)

        return benchmark_result

    def _record_cache(self, key: str, value: dict[str, Any] | None) -> None:
        if len(self._cache) >= self._max_cache_size:
            # Evict least recently used (first item)
            self._cache.popitem(last=False)
        self._cache[key] = value
