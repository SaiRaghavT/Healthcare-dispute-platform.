from collections import OrderedDict
from dataclasses import dataclass
import math
import statistics
from typing import Any, Literal
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

SUPPRESSION_TOKENS = {"^", "+", "*", "REDACTED", "N/A", "N/R", ""}
DEFAULT_MAX_CACHE_SIZE = 256
MIN_QUARTILE_OBSERVATIONS = 4

PUFDatasetType = Literal["QPA_OFFERS", "AIR_AMBULANCE", "GENERAL_OON"]
PUFDatasetSelection = Literal["AUTO", "QPA_OFFERS", "AIR_AMBULANCE", "GENERAL_OON"]


@dataclass(frozen=True)
class _PUFSchemaCapabilities:
    """Introspected PostgreSQL schema capabilities for puf_benchmark_record / puf_source_file."""

    id_column: str | None
    has_reporting_year: bool
    has_reporting_quarter: bool
    has_source_file_id: bool
    has_puf_source_file_table: bool
    has_validation_status: bool


_SCHEMA_CAP_CACHE: dict[int, _PUFSchemaCapabilities] = {}


def _detect_schema_capabilities(db_session: Session) -> _PUFSchemaCapabilities | None:
    """
    Detect available columns on puf_benchmark_record when backed by a real SQLAlchemy
    Engine/Connection. Returns None for mock sessions in unit tests.
    """
    bind = getattr(db_session, "bind", None)
    if bind is None and hasattr(db_session, "get_bind"):
        try:
            bind = db_session.get_bind()
        except Exception:
            bind = None
    if not isinstance(bind, (Engine, Connection)):
        return None

    engine_key = id(bind.engine if isinstance(bind, Connection) else bind)
    cached = _SCHEMA_CAP_CACHE.get(engine_key)
    if cached is not None:
        return cached

    col_rows = db_session.execute(
        text(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name IN ('puf_benchmark_record', 'puf_source_file')
            """
        )
    ).fetchall()

    record_cols = {row[1] for row in col_rows if row[0] == "puf_benchmark_record"}
    source_file_cols = {row[1] for row in col_rows if row[0] == "puf_source_file"}

    id_column: str | None = None
    if "benchmark_record_id" in record_cols:
        id_column = "benchmark_record_id"
    elif "record_id" in record_cols:
        id_column = "record_id"

    caps = _PUFSchemaCapabilities(
        id_column=id_column,
        has_reporting_year="reporting_year" in record_cols,
        has_reporting_quarter="reporting_quarter" in record_cols,
        has_source_file_id="puf_source_file_id" in record_cols,
        has_puf_source_file_table=bool(source_file_cols),
        has_validation_status="validation_status" in record_cols,
    )
    _SCHEMA_CAP_CACHE[engine_key] = caps
    return caps


def _classify_metric_value(val: Any) -> tuple[Literal["VALID", "SUPPRESSED", "INVALID_OR_UNAVAILABLE"], float | None]:
    """
    Classify a single raw CMS PUF metric string as VALID numeric (>= 0),
    explicit CMS SUPPRESSED token, or INVALID_OR_UNAVAILABLE (NULL/negative/malformed).
    """
    if val is None:
        return "INVALID_OR_UNAVAILABLE", None
    raw = str(val).strip()
    if raw.upper() in SUPPRESSION_TOKENS or raw in SUPPRESSION_TOKENS:
        return "SUPPRESSED", None
    try:
        parsed = float(raw)
        if math.isfinite(parsed) and parsed >= 0:
            return "VALID", parsed
        return "INVALID_OR_UNAVAILABLE", None
    except (ValueError, TypeError):
        return "INVALID_OR_UNAVAILABLE", None


def _clean_year_token(val: Any) -> str | None:
    if val is None:
        return None
    raw = str(val).strip()
    if raw.upper() in SUPPRESSION_TOKENS or raw in SUPPRESSION_TOKENS:
        return None
    return raw


def _build_neutral_reliability_metadata(
    *,
    total_records: int,
    effective_observations: int,
    service_code: str,
    place_of_service: str | None,
    limitations: list[str],
    metric_breakdown: str | None = None,
) -> dict[str, Any]:
    """
    Report factual external CMS PUF sample size & observation counts neutrally.

    Because the application has no documented statistical reliability cutoff for
    external CMS PUF samples (the internal MIN_COHORT_SIZE=15 applies strictly to
    internal peer MAD cohorts), external CMS PUF benchmarks emit an UNCLASSIFIED
    status rather than fabricating a "Sufficient Sample" verdict.
    """
    scope_desc = (
        f"service code {service_code} with POS {place_of_service}"
        if place_of_service
        else f"service code {service_code} (all POS settings)"
    )
    if effective_observations <= 0:
        explanation = (
            f"No valid numeric observations were available across {total_records:,} matching "
            f"CMS PUF disclosure(s) for {scope_desc}."
        )
    elif metric_breakdown:
        explanation = (
            f"Across {total_records:,} matching CMS PUF disclosure(s) for {scope_desc}: "
            f"{metric_breakdown}. No formal statistical cutoff is defined for external "
            "CMS PUF references; interpret small sample counts cautiously."
        )
    else:
        explanation = (
            f"Observed {effective_observations:,} valid numeric observation(s) across {total_records:,} matching "
            f"CMS PUF disclosure(s) for {scope_desc}. No formal statistical cutoff is defined for external "
            "CMS PUF references; interpret small sample counts cautiously."
        )

    return {
        "reliability_criteria_documented": False,
        "min_recommended_sample_size": None,
        "effective_sample_size": effective_observations,
        "reliability_status": "UNCLASSIFIED",
        "reliability_explanation": explanation,
        "limitations": limitations,
    }


class PUFBenchmarkService:
    """
    Service to query empirical CMS Federal IDR Public Use File (PUF) records.

    IMPORTANT COMPARABILITY CLARIFICATION:
    CMS PUF data represents historical dispute disclosures under the Federal No Surprises
    Act (NSA). Depending on dataset_type:
      - QPA_OFFERS provides dollar Initial Payment Amount, QPA, and Prevailing Offer values.
      - AIR_AMBULANCE provides ratio/percentage-of-QPA and determination outcome metrics.
      - GENERAL_OON provides ratio/percentage-of-QPA and determination outcome metrics.
    These metrics serve as an EXTERNAL_REFERENCE_INDICATOR, NOT as representative
    in-network market payment rates or contracted fee schedules. Incomparable datasets
    (dollar vs ratio datasets) are never combined.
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
        max_samples: int = 2000,
        *,
        dataset_type: PUFDatasetSelection = "AUTO",
        reporting_year: int | None = None,
        reporting_quarter: int | None = None,
        include_broader_fallback_context: bool = True,
    ) -> dict[str, Any] | None:
        """
        Fetch empirical CMS PUF external reference metrics for a specific service code.

        Deterministic dataset selection rules (when dataset_type='AUTO'):
          1. QPA_OFFERS (primary dollar benchmark supporting payment anomaly scoring).
          2. AIR_AMBULANCE (when QPA_OFFERS has 0 rows and AIR_AMBULANCE matches).
          3. GENERAL_OON (when QPA_OFFERS and AIR_AMBULANCE have 0 rows and GENERAL_OON matches).

        Always records alternative matching dataset types when present, separates CMS
        publication release metadata from service years, distinguishes valid vs
        suppressed vs invalid/unavailable counts per metric, and aggregates complete
        populations deterministically (upgrading to SQL PERCENTILE_CONT whenever rows
        exceed max_samples).
        """
        if not service_code or not service_code.strip():
            return None

        clean_code = service_code.strip()
        clean_pos = (
            place_of_service.strip()
            if place_of_service and place_of_service.strip()
            else None
        )
        cache_key = (
            f"{dataset_type}:{clean_code}:{clean_pos or 'ALL'}:"
            f"{reporting_year or 'LATEST'}:{reporting_quarter or 'LATEST'}:{max_samples}"
        )
        if self._cache_enabled and cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key]

        caps = _detect_schema_capabilities(db_session)

        if dataset_type == "AUTO":
            result = self._resolve_auto_dataset(
                db_session,
                caps=caps,
                clean_code=clean_code,
                clean_pos=clean_pos,
                max_samples=max_samples,
                reporting_year=reporting_year,
                reporting_quarter=reporting_quarter,
                include_broader_fallback_context=include_broader_fallback_context,
            )
        else:
            result = self._query_single_dataset(
                db_session,
                caps=caps,
                dataset_type=dataset_type,
                clean_code=clean_code,
                clean_pos=clean_pos,
                max_samples=max_samples,
                reporting_year=reporting_year,
                reporting_quarter=reporting_quarter,
                include_broader_fallback_context=include_broader_fallback_context,
                selection_reason=f"Explicitly queried CMS PUF dataset_type={dataset_type}.",
                include_alternatives=True,
            )

        if self._cache_enabled:
            self._record_cache(cache_key, result)
        return result

    def _detect_alternative_datasets(
        self,
        db_session: Session,
        *,
        caps: _PUFSchemaCapabilities | None = None,
        selected_dataset: PUFDatasetType,
        clean_code: str,
        clean_pos: str | None,
    ) -> list[dict[str, Any]]:
        """Identify other dataset_types containing matching records without mixing metrics."""
        alternatives: list[dict[str, Any]] = []
        for other_dt in ("QPA_OFFERS", "AIR_AMBULANCE", "GENERAL_OON"):
            if other_dt == selected_dataset:
                continue
            where_parts = [
                "dataset_type = :dt",
                "dimensions->>'Service Code' = :code",
            ]
            params: dict[str, Any] = {"dt": other_dt, "code": clean_code}
            if clean_pos:
                where_parts.append("dimensions->>'Place of Service Code' = :pos")
                params["pos"] = clean_pos
            if caps and caps.has_validation_status:
                where_parts.append("(validation_status IS NULL OR validation_status != 'INVALID')")
            cnt = int(
                db_session.execute(
                    text(
                        f"SELECT COUNT(*) FROM public.puf_benchmark_record "
                        f"WHERE {' AND '.join(where_parts)}"
                    ),
                    params,
                ).scalar_one()
                or 0
            )
            if cnt > 0:
                alternatives.append(
                    {
                        "dataset_type": other_dt,
                        "matching_record_count": cnt,
                        "metric_unit": "CURRENCY" if other_dt == "QPA_OFFERS" else "RATIO_TO_QPA",
                    }
                )
        return alternatives

    def _resolve_auto_dataset(
        self,
        db_session: Session,
        *,
        caps: _PUFSchemaCapabilities | None,
        clean_code: str,
        clean_pos: str | None,
        max_samples: int,
        reporting_year: int | None,
        reporting_quarter: int | None,
        include_broader_fallback_context: bool,
    ) -> dict[str, Any] | None:
        if caps is None:
            return self._query_qpa_offers_mock_compatible(
                db_session,
                clean_code=clean_code,
                clean_pos=clean_pos,
                max_samples=max_samples,
            )

        qpa_result = self._query_single_dataset(
            db_session,
            caps=caps,
            dataset_type="QPA_OFFERS",
            clean_code=clean_code,
            clean_pos=clean_pos,
            max_samples=max_samples,
            reporting_year=reporting_year,
            reporting_quarter=reporting_quarter,
            include_broader_fallback_context=include_broader_fallback_context,
            selection_reason=(
                "Selected QPA_OFFERS as primary dollar benchmark supporting Initial Payment, "
                "QPA, and Prevailing Offer comparison."
            ),
            include_alternatives=True,
        )
        if qpa_result is not None:
            return qpa_result

        air_result = self._query_single_dataset(
            db_session,
            caps=caps,
            dataset_type="AIR_AMBULANCE",
            clean_code=clean_code,
            clean_pos=clean_pos,
            max_samples=max_samples,
            reporting_year=reporting_year,
            reporting_quarter=reporting_quarter,
            include_broader_fallback_context=include_broader_fallback_context,
            selection_reason=(
                f"QPA_OFFERS contained 0 matching disclosures for {clean_code}; "
                "selected AIR_AMBULANCE normalized ratio/outcome disclosures."
            ),
            include_alternatives=True,
        )
        if air_result is not None:
            return air_result

        return self._query_single_dataset(
            db_session,
            caps=caps,
            dataset_type="GENERAL_OON",
            clean_code=clean_code,
            clean_pos=clean_pos,
            max_samples=max_samples,
            reporting_year=reporting_year,
            reporting_quarter=reporting_quarter,
            include_broader_fallback_context=include_broader_fallback_context,
            selection_reason=(
                f"QPA_OFFERS and AIR_AMBULANCE contained 0 matching disclosures for {clean_code}; "
                "selected GENERAL_OON normalized ratio/outcome disclosures."
            ),
            include_alternatives=True,
        )

    def _resolve_latest_release(
        self,
        db_session: Session,
        *,
        caps: _PUFSchemaCapabilities,
        dataset_type: PUFDatasetType,
        reporting_year: int | None,
        reporting_quarter: int | None,
    ) -> tuple[int | None, int | None, list[str], list[str]]:
        if not (caps.has_reporting_year and caps.has_reporting_quarter):
            return reporting_year, reporting_quarter, [], []

        if caps.has_puf_source_file_table:
            where_parts = ["dataset_type = :dt"]
            params: dict[str, Any] = {"dt": dataset_type}
            if reporting_year is not None:
                where_parts.append("reporting_year = :ry")
                params["ry"] = reporting_year
            if reporting_quarter is not None:
                where_parts.append("reporting_quarter = :rq")
                params["rq"] = reporting_quarter

            rows = db_session.execute(
                text(
                    f"""
                    SELECT reporting_year, reporting_quarter, original_file_name, puf_source_file_id::text
                    FROM public.puf_source_file
                    WHERE {' AND '.join(where_parts)}
                    ORDER BY reporting_year DESC, reporting_quarter DESC, original_file_name ASC
                    """
                ),
                params,
            ).fetchall()
            if rows:
                target_year = int(rows[0][0])
                target_quarter = int(rows[0][1])
                matching = [r for r in rows if int(r[0]) == target_year and int(r[1]) == target_quarter]
                file_names = sorted({str(r[2]) for r in matching if r[2]})
                file_ids = sorted({str(r[3]) for r in matching if r[3]})
                return target_year, target_quarter, file_names, file_ids

        where_parts = ["dataset_type = :dt"]
        params = {"dt": dataset_type}
        if reporting_year is not None:
            where_parts.append("reporting_year = :ry")
            params["ry"] = reporting_year
        if reporting_quarter is not None:
            where_parts.append("reporting_quarter = :rq")
            params["rq"] = reporting_quarter
        if caps.has_validation_status:
            where_parts.append("(validation_status IS NULL OR validation_status != 'INVALID')")

        row = db_session.execute(
            text(
                f"""
                SELECT reporting_year, reporting_quarter
                FROM public.puf_benchmark_record
                WHERE {' AND '.join(where_parts)}
                ORDER BY reporting_year DESC, reporting_quarter DESC
                LIMIT 1
                """
            ),
            params,
        ).fetchone()
        if row and row[0] is not None and row[1] is not None:
            return int(row[0]), int(row[1]), [], []
        return reporting_year, reporting_quarter, [], []

    def _build_release_metadata(
        self,
        *,
        dataset_type: PUFDatasetType,
        pub_year: int | None,
        pub_quarter: int | None,
        file_names: list[str],
        file_ids: list[str],
        service_years: list[str],
    ) -> dict[str, Any]:
        if pub_year is not None and pub_quarter is not None:
            release_label = f"{pub_year} Q{pub_quarter}"
        elif pub_year is not None:
            release_label = str(pub_year)
        else:
            release_label = None

        dataset_version = (
            f"CMS Federal IDR {dataset_type} · Release {release_label}"
            if release_label
            else f"CMS Federal IDR {dataset_type}"
        )

        return {
            "dataset_type": dataset_type,
            "dataset_version": dataset_version,
            "publication_reporting_year": pub_year,
            "publication_reporting_quarter": pub_quarter,
            "publication_release": release_label,
            "source_file_names": file_names,
            "source_file_ids": file_ids,
            "service_years": service_years,
        }

    def _query_single_dataset(
        self,
        db_session: Session,
        *,
        caps: _PUFSchemaCapabilities,
        dataset_type: PUFDatasetType,
        clean_code: str,
        clean_pos: str | None,
        max_samples: int,
        reporting_year: int | None,
        reporting_quarter: int | None,
        include_broader_fallback_context: bool,
        selection_reason: str,
        include_alternatives: bool,
    ) -> dict[str, Any] | None:
        pub_year, pub_quarter, file_names, file_ids = self._resolve_latest_release(
            db_session,
            caps=caps,
            dataset_type=dataset_type,
            reporting_year=reporting_year,
            reporting_quarter=reporting_quarter,
        )

        pos_filtered = False
        fallback_applied = False
        fallback_reason: str | None = None
        used_pos: str | None = None

        rows, exact_agg = self._execute_dataset_query(
            db_session,
            caps=caps,
            dataset_type=dataset_type,
            clean_code=clean_code,
            clean_pos=clean_pos,
            pub_year=pub_year,
            pub_quarter=pub_quarter,
            max_samples=max_samples,
        )

        if clean_pos and not rows and exact_agg is None:
            fallback_applied = True
            fallback_reason = (
                f"No CMS PUF {dataset_type} records matched service code {clean_code} "
                f"with POS {clean_pos}; broadened to all Places of Service for {clean_code}."
            )
            rows, exact_agg = self._execute_dataset_query(
                db_session,
                caps=caps,
                dataset_type=dataset_type,
                clean_code=clean_code,
                clean_pos=None,
                pub_year=pub_year,
                pub_quarter=pub_quarter,
                max_samples=max_samples,
            )
        elif clean_pos and (rows or exact_agg is not None):
            pos_filtered = True
            used_pos = clean_pos

        if not rows and exact_agg is None:
            return None

        alt_datasets = (
            self._detect_alternative_datasets(
                db_session,
                caps=caps,
                selected_dataset=dataset_type,
                clean_code=clean_code,
                clean_pos=used_pos if pos_filtered else None,
            )
            if include_alternatives
            else []
        )

        if dataset_type == "QPA_OFFERS":
            benchmark = self._assemble_qpa_offers_result(
                rows=rows,
                exact_agg=exact_agg,
                clean_code=clean_code,
                requested_pos=clean_pos,
                used_pos=used_pos,
                pos_filtered=pos_filtered,
                fallback_applied=fallback_applied,
                fallback_reason=fallback_reason,
                pub_year=pub_year,
                pub_quarter=pub_quarter,
                file_names=file_names,
                file_ids=file_ids,
                selection_reason=selection_reason,
                alternative_datasets=alt_datasets,
            )
        else:
            benchmark = self._assemble_ratio_dataset_result(
                dataset_type=dataset_type,
                rows=rows,
                exact_agg=exact_agg,
                clean_code=clean_code,
                requested_pos=clean_pos,
                used_pos=used_pos,
                pos_filtered=pos_filtered,
                fallback_applied=fallback_applied,
                fallback_reason=fallback_reason,
                pub_year=pub_year,
                pub_quarter=pub_quarter,
                file_names=file_names,
                file_ids=file_ids,
                selection_reason=selection_reason,
                alternative_datasets=alt_datasets,
            )

        # Attach code-wide context cleanly without mixing ER/hospital settings into POS-specific medians
        if (
            include_broader_fallback_context
            and pos_filtered
            and used_pos is not None
        ):
            broader = self._query_single_dataset(
                db_session,
                caps=caps,
                dataset_type=dataset_type,
                clean_code=clean_code,
                clean_pos=None,
                max_samples=max_samples,
                reporting_year=pub_year,
                reporting_quarter=pub_quarter,
                include_broader_fallback_context=False,
                selection_reason="Code-wide supplementary context across all Places of Service.",
                include_alternatives=False,
            )
            if broader and broader["total_puf_records_sampled"] > benchmark["total_puf_records_sampled"]:
                benchmark["broader_scope_reference"] = {
                    "benchmark_scope": "SERVICE_CODE_ALL_POS",
                    "dataset_type": broader["dataset_type"],
                    "publication_release": broader["publication_release"],
                    "service_years": broader["service_years"],
                    "total_puf_records": broader["total_puf_records_sampled"],
                    "valid_initial_paid_count": broader.get("valid_initial_paid_count"),
                    "initial_paid_median": broader.get("initial_paid_median"),
                    "qpa_median": broader.get("qpa_median"),
                    "prevailing_offer_median": broader.get("prevailing_offer_median"),
                    "effective_sample_size": broader["effective_sample_size"],
                    "reliability_status": broader["reliability_status"],
                    "note": (
                        f"Broader {clean_code} disclosures across all Places of Service contain "
                        f"{broader['total_puf_records_sampled']} record(s), shown solely for setting "
                        f"context without merging distinct settings into POS {used_pos}."
                    ),
                }

        return benchmark

    def _execute_dataset_query(
        self,
        db_session: Session,
        *,
        caps: _PUFSchemaCapabilities,
        dataset_type: PUFDatasetType,
        clean_code: str,
        clean_pos: str | None,
        pub_year: int | None,
        pub_quarter: int | None,
        max_samples: int,
    ) -> tuple[list[Any], dict[str, Any] | None]:
        where_clauses = [
            "dataset_type = :dt",
            "dimensions->>'Service Code' = :code",
        ]
        params: dict[str, Any] = {"dt": dataset_type, "code": clean_code}

        if clean_pos:
            where_clauses.append("dimensions->>'Place of Service Code' = :pos")
            params["pos"] = clean_pos
        if caps.has_reporting_year and pub_year is not None:
            where_clauses.append("reporting_year = :ry")
            params["ry"] = pub_year
        if caps.has_reporting_quarter and pub_quarter is not None:
            where_clauses.append("reporting_quarter = :rq")
            params["rq"] = pub_quarter
        if caps.has_validation_status:
            where_clauses.append("(validation_status IS NULL OR validation_status != 'INVALID')")

        where_sql = " AND ".join(where_clauses)

        order_parts: list[str] = []
        if caps.has_reporting_year:
            order_parts.append("reporting_year DESC")
        if caps.has_reporting_quarter:
            order_parts.append("reporting_quarter DESC")
        if caps.id_column:
            order_parts.append(f"{caps.id_column} ASC")
        order_sql = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""

        if dataset_type == "QPA_OFFERS":
            select_cols = (
                "metrics->>'QPA' AS qpa, "
                "metrics->>'Initial Payment Amount' AS initial_paid, "
                "metrics->>'Prevailing Offer' AS prevailing_offer, "
                "dimensions->>'Year of Service' AS service_year"
            )
            if caps.has_validation_status:
                select_cols += ", validation_status"
        else:
            select_cols = (
                "metrics->>'QPA as Percent of Median QPA' AS qpa_pct, "
                "metrics->>'Prevailing Party Offer as % of QPA' AS prevailing_pct, "
                "metrics->>'Health Plan/Issuer Offer as % of QPA' AS plan_pct, "
                "metrics->>'Provider/Facility Offer as % of QPA' AS provider_pct, "
                "metrics->>'IDRE Compensation' AS idre_comp, "
                "dimensions->>'Payment Determination Outcome' AS outcome"
            )
            if caps.has_validation_status:
                select_cols += ", validation_status"

        rows = db_session.execute(
            text(
                f"SELECT {select_cols} FROM public.puf_benchmark_record "
                f"WHERE {where_sql}{order_sql} LIMIT :fetch_limit"
            ),
            {**params, "fetch_limit": max_samples + 1},
        ).fetchall()

        if len(rows) <= max_samples:
            return rows, None

        supp_list = "('^', '+', '*', 'REDACTED', 'N/A', 'N/R', '')"
        num_regex = "^[0-9]+(\\.[0-9]+)?$"
        v_col_sql = "validation_status" if caps.has_validation_status else "'UNKNOWN' AS validation_status"

        if dataset_type == "QPA_OFFERS":
            agg_sql = f"""
                WITH base AS (
                    SELECT
                        dimensions->>'Year of Service' AS service_year,
                        TRIM(metrics->>'QPA') AS qpa_raw,
                        TRIM(metrics->>'Initial Payment Amount') AS init_raw,
                        TRIM(metrics->>'Prevailing Offer') AS offer_raw,
                        {v_col_sql}
                    FROM public.puf_benchmark_record
                    WHERE {where_sql}
                ),
                classified AS (
                    SELECT
                        service_year,
                        CASE WHEN qpa_raw ~ '{num_regex}' THEN qpa_raw::double precision ELSE NULL END AS qpa_val,
                        CASE WHEN qpa_raw IS NOT NULL AND UPPER(qpa_raw) IN {supp_list} THEN 1 ELSE 0 END AS qpa_supp,
                        CASE WHEN init_raw ~ '{num_regex}' THEN init_raw::double precision ELSE NULL END AS init_val,
                        CASE WHEN init_raw IS NOT NULL AND UPPER(init_raw) IN {supp_list} THEN 1 ELSE 0 END AS init_supp,
                        CASE WHEN offer_raw ~ '{num_regex}' THEN offer_raw::double precision ELSE NULL END AS offer_val,
                        CASE WHEN offer_raw IS NOT NULL AND UPPER(offer_raw) IN {supp_list} THEN 1 ELSE 0 END AS offer_supp,
                        CASE WHEN UPPER(TRIM(validation_status)) = 'PENDING' THEN 1 ELSE 0 END AS row_pending,
                        CASE WHEN UPPER(TRIM(validation_status)) = 'VALID' THEN 1 ELSE 0 END AS row_valid
                    FROM base
                )
                SELECT
                    COUNT(*) AS total_rows,
                    COUNT(qpa_val) AS valid_qpa,
                    SUM(qpa_supp) AS suppressed_qpa,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY qpa_val) AS qpa_median,
                    PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY qpa_val) AS qpa_q25,
                    PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY qpa_val) AS qpa_q75,
                    COUNT(init_val) AS valid_init,
                    SUM(init_supp) AS suppressed_init,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY init_val) AS init_median,
                    COUNT(offer_val) AS valid_offer,
                    SUM(offer_supp) AS suppressed_offer,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY offer_val) AS offer_median,
                    COALESCE(SUM(row_pending), 0) AS pending_rows,
                    COALESCE(SUM(row_valid), 0) AS valid_rows,
                    ARRAY_AGG(DISTINCT service_year) FILTER (WHERE service_year IS NOT NULL AND service_year <> '' AND UPPER(service_year) NOT IN {supp_list}) AS service_years
                FROM classified
            """
        else:
            agg_sql = f"""
                WITH base AS (
                    SELECT
                        TRIM(metrics->>'QPA as Percent of Median QPA') AS qpa_pct_raw,
                        TRIM(metrics->>'Prevailing Party Offer as % of QPA') AS prev_pct_raw,
                        TRIM(metrics->>'Health Plan/Issuer Offer as % of QPA') AS plan_pct_raw,
                        TRIM(metrics->>'Provider/Facility Offer as % of QPA') AS prov_pct_raw,
                        TRIM(metrics->>'IDRE Compensation') AS comp_raw,
                        dimensions->>'Payment Determination Outcome' AS outcome,
                        {v_col_sql}
                    FROM public.puf_benchmark_record
                    WHERE {where_sql}
                ),
                classified AS (
                    SELECT
                        CASE WHEN qpa_pct_raw ~ '{num_regex}' THEN qpa_pct_raw::double precision ELSE NULL END AS qpa_pct_val,
                        CASE WHEN qpa_pct_raw IS NOT NULL AND UPPER(qpa_pct_raw) IN {supp_list} THEN 1 ELSE 0 END AS qpa_pct_supp,
                        CASE WHEN prev_pct_raw ~ '{num_regex}' THEN prev_pct_raw::double precision ELSE NULL END AS prev_pct_val,
                        CASE WHEN prev_pct_raw IS NOT NULL AND UPPER(prev_pct_raw) IN {supp_list} THEN 1 ELSE 0 END AS prev_pct_supp,
                        CASE WHEN plan_pct_raw ~ '{num_regex}' THEN plan_pct_raw::double precision ELSE NULL END AS plan_pct_val,
                        CASE WHEN prov_pct_raw ~ '{num_regex}' THEN prov_pct_raw::double precision ELSE NULL END AS prov_pct_val,
                        CASE WHEN comp_raw ~ '{num_regex}' THEN comp_raw::double precision ELSE NULL END AS comp_val,
                        CASE WHEN UPPER(TRIM(validation_status)) = 'PENDING' THEN 1 ELSE 0 END AS row_pending,
                        CASE WHEN UPPER(TRIM(validation_status)) = 'VALID' THEN 1 ELSE 0 END AS row_valid,
                        outcome
                    FROM base
                )
                SELECT
                    COUNT(*) AS total_rows,
                    COUNT(qpa_pct_val) AS valid_qpa_pct,
                    SUM(qpa_pct_supp) AS suppressed_qpa_pct,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY qpa_pct_val) AS qpa_pct_median,
                    COUNT(prev_pct_val) AS valid_prev_pct,
                    SUM(prev_pct_supp) AS suppressed_prev_pct,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY prev_pct_val) AS prev_pct_median,
                    COUNT(plan_pct_val) AS valid_plan_pct,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY plan_pct_val) AS plan_pct_median,
                    COUNT(prov_pct_val) AS valid_prov_pct,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY prov_pct_val) AS prov_pct_median,
                    COUNT(comp_val) AS valid_comp,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY comp_val) AS comp_median,
                    COALESCE(SUM(row_pending), 0) AS pending_rows,
                    COALESCE(SUM(row_valid), 0) AS valid_rows,
                    COUNT(*) FILTER (WHERE outcome ILIKE '%Provider%') AS provider_favored_count,
                    COUNT(*) FILTER (WHERE outcome ILIKE '%Issuer%' OR outcome ILIKE '%Plan%') AS plan_favored_count
                FROM classified
            """

        agg_row = db_session.execute(text(agg_sql), params).mappings().one()
        return [], dict(agg_row)

    def _assemble_qpa_offers_result(
        self,
        *,
        rows: list[Any],
        exact_agg: dict[str, Any] | None,
        clean_code: str,
        requested_pos: str | None,
        used_pos: str | None,
        pos_filtered: bool,
        fallback_applied: bool,
        fallback_reason: str | None,
        pub_year: int | None,
        pub_quarter: int | None,
        file_names: list[str],
        file_ids: list[str],
        selection_reason: str,
        alternative_datasets: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if exact_agg is not None:
            total_rows = int(exact_agg["total_rows"])
            valid_qpa = int(exact_agg["valid_qpa"])
            suppressed_qpa = int(exact_agg["suppressed_qpa"] or 0)
            invalid_qpa = max(0, total_rows - valid_qpa - suppressed_qpa)
            qpa_median = round(float(exact_agg["qpa_median"]), 2) if exact_agg["qpa_median"] is not None else None
            qpa_q25 = round(float(exact_agg["qpa_q25"]), 2) if valid_qpa >= MIN_QUARTILE_OBSERVATIONS and exact_agg["qpa_q25"] is not None else None
            qpa_q75 = round(float(exact_agg["qpa_q75"]), 2) if valid_qpa >= MIN_QUARTILE_OBSERVATIONS and exact_agg["qpa_q75"] is not None else None

            valid_init = int(exact_agg["valid_init"])
            suppressed_init = int(exact_agg["suppressed_init"] or 0)
            invalid_init = max(0, total_rows - valid_init - suppressed_init)
            init_median = round(float(exact_agg["init_median"]), 2) if exact_agg["init_median"] is not None else None

            valid_offers = int(exact_agg["valid_offer"])
            suppressed_offers = int(exact_agg["suppressed_offer"] or 0)
            invalid_offers = max(0, total_rows - valid_offers - suppressed_offers)
            offer_median = round(float(exact_agg["offer_median"]), 2) if exact_agg["offer_median"] is not None else None

            raw_years = exact_agg.get("service_years") or []
            service_years = sorted(
                {y for item in raw_years if (y := _clean_year_token(item)) is not None}
            )
            pending_rows = int(exact_agg.get("pending_rows") or 0)
            valid_rows = int(exact_agg.get("valid_rows") or 0)
            sampling_methodology = "EXACT_POPULATION_AGGREGATION"
        else:
            qpas: list[float] = []
            initial_paids: list[float] = []
            offers: list[float] = []
            suppressed_qpa = suppressed_init = suppressed_offers = 0
            invalid_qpa = invalid_init = invalid_offers = 0
            pending_rows = 0
            valid_rows = 0
            service_year_set: set[str] = set()

            for row in rows:
                q_kind, q_val = _classify_metric_value(row[0])
                i_kind, i_val = _classify_metric_value(row[1])
                o_kind, o_val = _classify_metric_value(row[2])

                if len(row) > 4 and row[4] is not None:
                    v_raw = str(row[4]).strip().upper()
                    if v_raw == "PENDING":
                        pending_rows += 1
                    elif v_raw == "VALID":
                        valid_rows += 1

                if q_kind == "VALID" and q_val is not None:
                    qpas.append(q_val)
                elif q_kind == "SUPPRESSED":
                    suppressed_qpa += 1
                else:
                    invalid_qpa += 1

                if i_kind == "VALID" and i_val is not None:
                    initial_paids.append(i_val)
                elif i_kind == "SUPPRESSED":
                    suppressed_init += 1
                else:
                    invalid_init += 1

                if o_kind == "VALID" and o_val is not None:
                    offers.append(o_val)
                elif o_kind == "SUPPRESSED":
                    suppressed_offers += 1
                else:
                    invalid_offers += 1

                if len(row) >= 4:
                    cleaned_year = _clean_year_token(row[3])
                    if cleaned_year is not None:
                        service_year_set.add(cleaned_year)

            total_rows = len(rows)
            valid_qpa = len(qpas)
            valid_init = len(initial_paids)
            valid_offers = len(offers)
            qpa_median = round(statistics.median(qpas), 2) if qpas else None
            qpa_q25 = round(statistics.quantiles(qpas, n=4)[0], 2) if valid_qpa >= MIN_QUARTILE_OBSERVATIONS else None
            qpa_q75 = round(statistics.quantiles(qpas, n=4)[2], 2) if valid_qpa >= MIN_QUARTILE_OBSERVATIONS else None
            init_median = round(statistics.median(initial_paids), 2) if initial_paids else None
            offer_median = round(statistics.median(offers), 2) if offers else None
            service_years = sorted(service_year_set)
            sampling_methodology = "COMPLETE_POPULATION"

        limitations = [
            "CMS PUF QPA_OFFERS reflects Federal IDR disputed out-of-network disclosures, not commercial in-network fee schedules."
        ]
        if pending_rows > 0:
            limitations.append(
                f"Sample contains {pending_rows:,} unvalidated (PENDING) CMS PUF record(s); "
                "import completion does not verify individual row integrity."
            )
        if valid_qpa < MIN_QUARTILE_OBSERVATIONS:
            limitations.append(
                f"QPA quartiles (Q25/Q75) withheld because valid QPA observations ({valid_qpa}) < {MIN_QUARTILE_OBSERVATIONS}."
            )
        if fallback_applied and fallback_reason:
            limitations.append(fallback_reason)
        if alternative_datasets:
            alt_names = ", ".join(f"{a['dataset_type']} ({a['matching_record_count']})" for a in alternative_datasets)
            limitations.append(
                f"Alternative PUF dataset disclosures also matched but were not merged to preserve metric comparability: {alt_names}."
            )

        actual_pos_scope = (
            "EXACT_POS"
            if pos_filtered
            else ("ALL_POS_FALLBACK" if fallback_applied else "ALL_POS")
        )

        release_meta = self._build_release_metadata(
            dataset_type="QPA_OFFERS",
            pub_year=pub_year,
            pub_quarter=pub_quarter,
            file_names=file_names,
            file_ids=file_ids,
            service_years=service_years,
        )
        metric_breakdown = (
            f"Initial Paid: {valid_init:,} valid / {suppressed_init:,} suppressed / {invalid_init:,} invalid; "
            f"QPA: {valid_qpa:,} valid / {suppressed_qpa:,} suppressed / {invalid_qpa:,} invalid; "
            f"Prevailing Offer: {valid_offers:,} valid / {suppressed_offers:,} suppressed / {invalid_offers:,} invalid"
        )
        reliability = _build_neutral_reliability_metadata(
            total_records=total_rows,
            effective_observations=valid_init,
            service_code=clean_code,
            place_of_service=used_pos if pos_filtered else None,
            limitations=limitations,
            metric_breakdown=metric_breakdown,
        )

        return {
            **release_meta,
            **reliability,
            "indicator_type": "EXTERNAL_REFERENCE_INDICATOR",
            "metric_unit": "CURRENCY",
            "supports_dollar_payment_scoring": True,
            "currency": "USD",
            "selection_reason": selection_reason,
            "alternative_datasets_available": alternative_datasets,
            "requested_place_of_service": requested_pos,
            "actual_pos_scope": actual_pos_scope,
            "benchmark_scope": "SERVICE_CODE_POS" if pos_filtered else "SERVICE_CODE_ALL_POS",
            "fallback_applied": fallback_applied,
            "fallback_reason": fallback_reason,
            "broader_scope_reference": None,
            "sampling_methodology": sampling_methodology,
            "is_truncated_sample": False,
            "matching_record_count": total_rows,
            "total_population_count": total_rows,
            "reference_description": (
                "Historical CMS Federal IDR QPA & Offers public dataset disclosures. "
                "Serves as an external reference indicator for disputed claims under the No Surprises Act, "
                "not a general in-network commercial market payment rate."
            ),
            "service_code": clean_code,
            "place_of_service": used_pos if pos_filtered else None,
            "total_puf_records_sampled": total_rows,
            "valid_qpa_count": valid_qpa,
            "suppressed_qpa_count": suppressed_qpa,
            "invalid_or_unavailable_qpa_count": invalid_qpa,
            "qpa_median": qpa_median,
            "qpa_q25": qpa_q25,
            "qpa_q75": qpa_q75,
            "valid_initial_paid_count": valid_init,
            "suppressed_initial_paid_count": suppressed_init,
            "invalid_or_unavailable_initial_paid_count": invalid_init,
            "initial_paid_median": init_median,
            "valid_offers_count": valid_offers,
            "suppressed_offers_count": suppressed_offers,
            "invalid_or_unavailable_offers_count": invalid_offers,
            "prevailing_offer_median": offer_median,
            "valid_record_count": valid_rows,
            "pending_record_count": pending_rows,
            "row_validation_summary": (
                "ALL_VALID"
                if (total_rows > 0 and valid_rows == total_rows)
                else ("INCLUDES_PENDING" if pending_rows > 0 else "UNKNOWN_OR_UNVALIDATED")
            ),
        }

    def _assemble_ratio_dataset_result(
        self,
        *,
        dataset_type: Literal["AIR_AMBULANCE", "GENERAL_OON"],
        rows: list[Any],
        exact_agg: dict[str, Any] | None,
        clean_code: str,
        requested_pos: str | None,
        used_pos: str | None,
        pos_filtered: bool,
        fallback_applied: bool,
        fallback_reason: str | None,
        pub_year: int | None,
        pub_quarter: int | None,
        file_names: list[str],
        file_ids: list[str],
        selection_reason: str,
        alternative_datasets: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if exact_agg is not None:
            total_rows = int(exact_agg["total_rows"])
            valid_qpa_pct = int(exact_agg["valid_qpa_pct"])
            suppressed_qpa_pct = int(exact_agg["suppressed_qpa_pct"] or 0)
            invalid_qpa_pct = max(0, total_rows - valid_qpa_pct - suppressed_qpa_pct)
            valid_prev_pct = int(exact_agg["valid_prev_pct"])
            suppressed_prev_pct = int(exact_agg["suppressed_prev_pct"] or 0)
            invalid_prev_pct = max(0, total_rows - valid_prev_pct - suppressed_prev_pct)
            valid_plan_pct = int(exact_agg["valid_plan_pct"])
            valid_prov_pct = int(exact_agg["valid_prov_pct"])
            valid_comp = int(exact_agg["valid_comp"])
            qpa_pct_med = round(float(exact_agg["qpa_pct_median"]), 4) if exact_agg["qpa_pct_median"] is not None else None
            prev_pct_med = round(float(exact_agg["prev_pct_median"]), 4) if exact_agg["prev_pct_median"] is not None else None
            plan_pct_med = round(float(exact_agg["plan_pct_median"]), 4) if exact_agg["plan_pct_median"] is not None else None
            prov_pct_med = round(float(exact_agg["prov_pct_median"]), 4) if exact_agg["prov_pct_median"] is not None else None
            comp_med = round(float(exact_agg["comp_median"]), 2) if exact_agg["comp_median"] is not None else None
            provider_favored = int(exact_agg["provider_favored_count"])
            plan_favored = int(exact_agg["plan_favored_count"])
            pending_rows = int(exact_agg.get("pending_rows") or 0)
            valid_rows = int(exact_agg.get("valid_rows") or 0)
            sampling_methodology = "EXACT_POPULATION_AGGREGATION"
        else:
            qpa_pcts: list[float] = []
            prev_pcts: list[float] = []
            plan_pcts: list[float] = []
            prov_pcts: list[float] = []
            comps: list[float] = []
            suppressed_qpa_pct = invalid_qpa_pct = 0
            suppressed_prev_pct = invalid_prev_pct = 0
            provider_favored = plan_favored = 0
            pending_rows = 0
            valid_rows = 0

            for row in rows:
                qk, qp = _classify_metric_value(row[0])
                pk, pp = _classify_metric_value(row[1])
                _, hp = _classify_metric_value(row[2])
                _, vp = _classify_metric_value(row[3])
                _, cp = _classify_metric_value(row[4])
                outcome = str(row[5] or "").lower()

                if len(row) > 6 and row[6] is not None:
                    v_raw = str(row[6]).strip().upper()
                    if v_raw == "PENDING":
                        pending_rows += 1
                    elif v_raw == "VALID":
                        valid_rows += 1

                if qk == "VALID" and qp is not None:
                    qpa_pcts.append(qp)
                elif qk == "SUPPRESSED":
                    suppressed_qpa_pct += 1
                else:
                    invalid_qpa_pct += 1

                if pk == "VALID" and pp is not None:
                    prev_pcts.append(pp)
                elif pk == "SUPPRESSED":
                    suppressed_prev_pct += 1
                else:
                    invalid_prev_pct += 1

                if hp is not None:
                    plan_pcts.append(hp)
                if vp is not None:
                    prov_pcts.append(vp)
                if cp is not None:
                    comps.append(cp)
                if "provider" in outcome:
                    provider_favored += 1
                elif "issuer" in outcome or "plan" in outcome:
                    plan_favored += 1

            total_rows = len(rows)
            valid_qpa_pct = len(qpa_pcts)
            valid_prev_pct = len(prev_pcts)
            valid_plan_pct = len(plan_pcts)
            valid_prov_pct = len(prov_pcts)
            valid_comp = len(comps)
            qpa_pct_med = round(statistics.median(qpa_pcts), 4) if qpa_pcts else None
            prev_pct_med = round(statistics.median(prev_pcts), 4) if prev_pcts else None
            plan_pct_med = round(statistics.median(plan_pcts), 4) if plan_pcts else None
            prov_pct_med = round(statistics.median(prov_pcts), 4) if prov_pcts else None
            comp_med = round(statistics.median(comps), 2) if comps else None
            sampling_methodology = "COMPLETE_POPULATION"

        effective_n = max(valid_qpa_pct, valid_prev_pct, valid_plan_pct, valid_prov_pct)
        limitations = [
            f"CMS PUF {dataset_type} publishes QPA-relative ratio and IDR outcome disclosures rather than dollar Initial Payment amounts, so dollar payment anomaly scoring is not applicable."
        ]
        if pending_rows > 0:
            limitations.append(
                f"Sample contains {pending_rows:,} unvalidated (PENDING) CMS PUF record(s); "
                "import completion does not verify individual row integrity."
            )
        if fallback_applied and fallback_reason:
            limitations.append(fallback_reason)
        if alternative_datasets:
            alt_names = ", ".join(f"{a['dataset_type']} ({a['matching_record_count']})" for a in alternative_datasets)
            limitations.append(f"Alternative PUF datasets available: {alt_names}.")

        actual_pos_scope = (
            "EXACT_POS"
            if pos_filtered
            else ("ALL_POS_FALLBACK" if fallback_applied else "ALL_POS")
        )

        release_meta = self._build_release_metadata(
            dataset_type=dataset_type,
            pub_year=pub_year,
            pub_quarter=pub_quarter,
            file_names=file_names,
            file_ids=file_ids,
            service_years=[],
        )
        ratio_breakdown = (
            f"QPA % of Median QPA: {valid_qpa_pct:,} valid / {suppressed_qpa_pct:,} suppressed / {invalid_qpa_pct:,} invalid; "
            f"Prevailing Offer % of QPA: {valid_prev_pct:,} valid / {suppressed_prev_pct:,} suppressed / {invalid_prev_pct:,} invalid"
        )
        reliability = _build_neutral_reliability_metadata(
            total_records=total_rows,
            effective_observations=effective_n,
            service_code=clean_code,
            place_of_service=used_pos if pos_filtered else None,
            limitations=limitations,
            metric_breakdown=ratio_breakdown,
        )

        return {
            **release_meta,
            **reliability,
            "indicator_type": "EXTERNAL_REFERENCE_INDICATOR",
            "metric_unit": "RATIO_TO_QPA",
            "supports_dollar_payment_scoring": False,
            "currency": None,
            "selection_reason": selection_reason,
            "alternative_datasets_available": alternative_datasets,
            "requested_place_of_service": requested_pos,
            "actual_pos_scope": actual_pos_scope,
            "benchmark_scope": "SERVICE_CODE_POS" if pos_filtered else "SERVICE_CODE_ALL_POS",
            "fallback_applied": fallback_applied,
            "fallback_reason": fallback_reason,
            "broader_scope_reference": None,
            "sampling_methodology": sampling_methodology,
            "is_truncated_sample": False,
            "matching_record_count": total_rows,
            "total_population_count": total_rows,
            "reference_description": (
                f"Historical CMS Federal IDR {dataset_type} public dataset disclosures reporting "
                "QPA-normalized offer ratios and determination outcomes. Because this dataset does not "
                "publish dollar Initial Payment Amount values, it cannot directly score dollar payment deviation."
            ),
            "service_code": clean_code,
            "place_of_service": used_pos if pos_filtered else None,
            "total_puf_records_sampled": total_rows,
            "valid_qpa_count": 0,
            "suppressed_qpa_count": total_rows,
            "invalid_or_unavailable_qpa_count": 0,
            "qpa_median": None,
            "qpa_q25": None,
            "qpa_q75": None,
            "valid_initial_paid_count": 0,
            "suppressed_initial_paid_count": total_rows,
            "invalid_or_unavailable_initial_paid_count": 0,
            "initial_paid_median": None,
            "valid_offers_count": 0,
            "suppressed_offers_count": total_rows,
            "invalid_or_unavailable_offers_count": 0,
            "prevailing_offer_median": None,
            "valid_qpa_pct_of_median_count": valid_qpa_pct,
            "suppressed_qpa_pct_of_median_count": suppressed_qpa_pct,
            "invalid_or_unavailable_qpa_pct_of_median_count": invalid_qpa_pct,
            "qpa_pct_of_median_median": qpa_pct_med,
            "valid_prevailing_offer_pct_of_qpa_count": valid_prev_pct,
            "suppressed_prevailing_offer_pct_of_qpa_count": suppressed_prev_pct,
            "invalid_or_unavailable_prevailing_offer_pct_of_qpa_count": invalid_prev_pct,
            "prevailing_offer_pct_of_qpa_median": prev_pct_med,
            "valid_health_plan_offer_pct_of_qpa_count": valid_plan_pct,
            "health_plan_offer_pct_of_qpa_median": plan_pct_med,
            "valid_provider_offer_pct_of_qpa_count": valid_prov_pct,
            "provider_offer_pct_of_qpa_median": prov_pct_med,
            "valid_idre_compensation_count": valid_comp,
            "idre_compensation_median": comp_med,
            "provider_favored_count": provider_favored,
            "plan_favored_count": plan_favored,
            "provider_favored_rate": round(provider_favored / total_rows, 4) if total_rows > 0 else None,
            "valid_record_count": valid_rows,
            "pending_record_count": pending_rows,
            "row_validation_summary": (
                "ALL_VALID"
                if (total_rows > 0 and valid_rows == total_rows)
                else ("INCLUDES_PENDING" if pending_rows > 0 else "UNKNOWN_OR_UNVALIDATED")
            ),
        }

    def _query_qpa_offers_mock_compatible(
        self,
        db_session: Session,
        *,
        clean_code: str,
        clean_pos: str | None,
        max_samples: int,
    ) -> dict[str, Any] | None:
        sql = """
            SELECT
                metrics->>'QPA' AS qpa,
                metrics->>'Initial Payment Amount' AS initial_paid,
                metrics->>'Prevailing Offer' AS prevailing_offer,
                dimensions->>'Year of Service' AS service_year
            FROM puf_benchmark_record
            WHERE dataset_type = 'QPA_OFFERS'
              AND dimensions->>'Service Code' = :code
        """
        params: dict[str, Any] = {"code": clean_code}
        if clean_pos:
            sql += " AND dimensions->>'Place of Service Code' = :pos"
            params["pos"] = clean_pos
        sql += f" ORDER BY benchmark_record_id ASC LIMIT {max_samples + 1}"

        rows = db_session.execute(text(sql), params).fetchall()
        pos_filtered = bool(clean_pos and rows)
        fallback_applied = False
        fallback_reason: str | None = None

        if not rows and clean_pos:
            fallback_applied = True
            fallback_reason = (
                f"No CMS PUF QPA_OFFERS records matched service code {clean_code} "
                f"with POS {clean_pos}; broadened to all Places of Service for {clean_code}."
            )
            fallback_sql = f"""
                SELECT
                    metrics->>'QPA' AS qpa,
                    metrics->>'Initial Payment Amount' AS initial_paid,
                    metrics->>'Prevailing Offer' AS prevailing_offer,
                    dimensions->>'Year of Service' AS service_year
                FROM puf_benchmark_record
                WHERE dataset_type = 'QPA_OFFERS'
                  AND dimensions->>'Service Code' = :code
                ORDER BY benchmark_record_id ASC
                LIMIT {max_samples + 1}
            """
            rows = db_session.execute(text(fallback_sql), {"code": clean_code}).fetchall()

        if not rows:
            return None

        is_truncated = len(rows) > max_samples
        eval_rows = rows[:max_samples] if is_truncated else rows

        result = self._assemble_qpa_offers_result(
            rows=eval_rows,
            exact_agg=None,
            clean_code=clean_code,
            requested_pos=clean_pos,
            used_pos=clean_pos if pos_filtered else None,
            pos_filtered=pos_filtered,
            fallback_applied=fallback_applied,
            fallback_reason=fallback_reason,
            pub_year=None,
            pub_quarter=None,
            file_names=[],
            file_ids=[],
            selection_reason=(
                "Selected QPA_OFFERS as primary dollar benchmark supporting Initial Payment, "
                "QPA, and Prevailing Offer comparison."
            ),
            alternative_datasets=[],
        )
        if is_truncated:
            result["is_truncated_sample"] = True
            result["sampling_methodology"] = "DETERMINISTIC_ORDERED_SAMPLE"
            result["total_population_count"] = None
        return result

    def _record_cache(self, key: str, value: dict[str, Any] | None) -> None:
        if len(self._cache) >= self._max_cache_size:
            self._cache.popitem(last=False)
        self._cache[key] = value
