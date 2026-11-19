"""
A03 - CMS PUF Reference Adapter

Responsibilities:
- Call the existing PUFBenchmarkService without duplicating SQL queries or
  statistical aggregation logic.
- Convert external CMS Federal IDR PUF disclosures (QPA_OFFERS, GENERAL_OON,
  AIR_AMBULANCE) into immutable A03 BenchmarkReferenceSignal objects.
- Preserve complete provenance: dataset type, publication release, reporting
  year and quarter, source file IDs, source file names, service code, and
  place of service.
- Preserve statistical metadata: sample sizes, valid observations, suppression
  tokens, and quartile availability.
- Preserve row-level validation status: explicitly distinguish validated rows
  from PENDING rows, and never label unvalidated rows as verified.
- Preserve metric units: strictly distinguish currency metrics (USD for
  QPA_OFFERS) from ratio metrics (currency is None for AIR_AMBULANCE and
  GENERAL_OON).
- Enforce that CMS PUF records are strictly non-authoritative reference signals
  and never create or promote them to VerifiedContractBenchmark objects.
- Handle empty results, missing fields, malformed values, and suppressed records
  safely and defensively.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from uuid import UUID, uuid5

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
)
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.puf_benchmark_service import (
    PUFBenchmarkService,
    PUFDatasetSelection,
)

# Stable namespace for deterministic BenchmarkReferenceSignal UUID generation.
_PUF_REFERENCE_NAMESPACE = UUID("3d4b68e4-18c3-4d6b-8002-6e2c3bb83b01")


def _to_decimal(val: Any) -> Decimal | None:
    """Safely convert a numeric or string value to a finite, non-negative Decimal."""
    if val is None:
        return None
    try:
        dec = Decimal(str(val).strip())
        if not dec.is_finite() or dec < Decimal("0"):
            return None
        return dec
    except (InvalidOperation, TypeError, ValueError):
        return None


def _resolve_reporting_period_dates(
    year: int | None,
    quarter: int | None,
) -> tuple[date | None, date | None]:
    """Derive calendar date bounds from reporting year and quarter if available."""
    if year is None:
        return None, None
    if quarter is None:
        return date(year, 1, 1), date(year, 12, 31)
    if quarter == 1:
        return date(year, 1, 1), date(year, 3, 31)
    if quarter == 2:
        return date(year, 4, 1), date(year, 6, 30)
    if quarter == 3:
        return date(year, 7, 1), date(year, 9, 30)
    if quarter == 4:
        return date(year, 10, 1), date(year, 12, 31)
    return date(year, 1, 1), date(year, 12, 31)


def _generate_reference_id(
    *,
    dataset_type: str,
    metric_key: str,
    service_code: str,
    place_of_service: str | None,
    year: int | None,
    quarter: int | None,
) -> UUID:
    """Generate a deterministic, reproducible UUID for a specific PUF reference metric."""
    name = (
        f"{dataset_type}:{metric_key}:{service_code}:"
        f"{place_of_service or 'ALL'}:{year or 'ALL'}:{quarter or 'ALL'}"
    )
    return uuid5(_PUF_REFERENCE_NAMESPACE, name)


def _build_source_description(
    *,
    dataset_type: str,
    dataset_version: str | None,
    metric_label: str,
    metric_unit: str,
    service_code: str,
    place_of_service: str | None,
    actual_pos_scope: str | None,
    publication_release: str | None,
    reporting_year: int | None,
    reporting_quarter: int | None,
    total_records: int,
    valid_observations: int,
    suppressed_count: int,
    invalid_count: int,
    row_validation_summary: str | None,
    pending_record_count: int,
    valid_record_count: int,
    fallback_applied: bool,
    fallback_reason: str | None,
    source_file_names: list[str],
    source_file_ids: list[str],
    service_years: list[str],
    limitations: list[str],
) -> str:
    """Construct an audit-grade narrative description preserving all PUF provenance."""
    lines: list[str] = [
        f"CMS Federal IDR Public Use File (PUF) Reference: {dataset_type}",
        f"Metric: {metric_label} ({metric_unit})",
    ]

    if dataset_version:
        lines.append(f"Dataset Version: {dataset_version}")

    release_desc = publication_release or "Unspecified"
    lines.append(
        f"Publication Release: {release_desc} "
        f"(Reporting Year: {reporting_year or 'N/A'}, Quarter: {reporting_quarter or 'N/A'})"
    )

    pos_desc = place_of_service if place_of_service else "ALL"
    lines.append(
        f"Scope: Service Code {service_code}, POS {pos_desc} "
        f"(POS Filter Scope: {actual_pos_scope or 'N/A'})"
    )

    lines.append(
        f"Disclosures Sampled: {total_records:,} total records "
        f"({valid_observations:,} valid observations for this metric, "
        f"{suppressed_count:,} suppressed, {invalid_count:,} invalid/unavailable)"
    )

    # Explicitly document validation state
    if pending_record_count > 0:
        lines.append(
            f"Row Validation: INCLUDES_PENDING ({pending_record_count:,} pending unvalidated record(s), "
            f"{valid_record_count:,} validated row(s); import completion does not verify row validity)"
        )
    elif row_validation_summary == "ALL_VALID":
        lines.append(
            f"Row Validation: ALL_VALID ({valid_record_count:,} record(s) verified)"
        )
    else:
        lines.append(
            f"Row Validation: {row_validation_summary or 'UNKNOWN_OR_UNVALIDATED'}"
        )

    if service_years:
        lines.append(f"Service Years Represented: {', '.join(service_years)}")

    if fallback_applied and fallback_reason:
        lines.append(f"Fallback Applied: {fallback_reason}")

    if source_file_names:
        files_str = ", ".join(source_file_names)
        ids_str = ", ".join(source_file_ids) if source_file_ids else "N/A"
        lines.append(f"Source Files: [{files_str}] (File IDs: [{ids_str}])")

    if limitations:
        clean_limits = [lim.strip() for lim in limitations if lim and lim.strip()]
        if clean_limits:
            lines.append("Limitations: " + " | ".join(clean_limits))

    lines.append(
        "Notice: This reference is a non-contractual statistical signal under the No Surprises Act. "
        "It is not proof of contractual underpayment and cannot substitute for verified contract rates."
    )

    return "\n".join(lines)


class PUFReferenceAdapter:
    """
    Adapter converting CMS Federal IDR PUF benchmark records into A03 BenchmarkReferenceSignal objects.

    Guarantees:
    - Never creates VerifiedContractBenchmark objects.
    - Preserves distinct metric units (Currency USD vs Ratio to QPA).
    - Preserves provenance (source files, release, dataset type, reporting year/quarter).
    - Preserves row-level validation status (PENDING records are never labeled validated).
    - Completely read-only.
    """

    def __init__(
        self,
        *,
        puf_service: PUFBenchmarkService | None = None,
    ) -> None:
        self.puf_service = puf_service or PUFBenchmarkService()

    def get_reference_signals(
        self,
        db_session: Session,
        *,
        service_code: str,
        place_of_service: str | None = None,
        dataset_type: PUFDatasetSelection = "AUTO",
        reporting_year: int | None = None,
        reporting_quarter: int | None = None,
        max_samples: int = 256,
        primary_only: bool = False,
    ) -> tuple[BenchmarkReferenceSignal, ...]:
        """
        Query the existing PUFBenchmarkService and convert results into BenchmarkReferenceSignal objects.

        This method delegates database querying and statistical aggregation entirely
        to PUFBenchmarkService.
        """
        puf_result = self.puf_service.get_benchmark(
            db_session,
            service_code=service_code,
            place_of_service=place_of_service,
            dataset_type=dataset_type,
            reporting_year=reporting_year,
            reporting_quarter=reporting_quarter,
            max_samples=max_samples,
        )

        return self.convert(
            puf_result,
            service_code=service_code,
            primary_only=primary_only,
        )

    def convert(
        self,
        puf_result: Mapping[str, Any] | None,
        *,
        service_code: str | None = None,
        primary_only: bool = False,
    ) -> tuple[BenchmarkReferenceSignal, ...]:
        """
        Convert a raw PUFBenchmarkService result dictionary into A03 BenchmarkReferenceSignal objects.

        Returns an empty tuple when puf_result is None, empty, suppressed, or has no valid metrics.
        """
        if not puf_result or not isinstance(puf_result, Mapping):
            return ()

        total_sampled = int(puf_result.get("total_puf_records_sampled") or 0)
        if total_sampled <= 0:
            return ()

        dataset_type = str(puf_result.get("dataset_type") or "").strip().upper()
        if dataset_type not in {"QPA_OFFERS", "GENERAL_OON", "AIR_AMBULANCE"}:
            return ()

        effective_code = str(puf_result.get("service_code") or service_code or "").strip()
        if not effective_code:
            return ()

        pos = puf_result.get("place_of_service")
        clean_pos = str(pos).strip() if pos is not None and str(pos).strip() else None

        dataset_version = puf_result.get("dataset_version")
        actual_pos_scope = puf_result.get("actual_pos_scope")
        pub_release = puf_result.get("publication_release")
        pub_year = puf_result.get("publication_reporting_year")
        pub_quarter = puf_result.get("publication_reporting_quarter")

        source_files = list(puf_result.get("source_file_names") or [])
        source_ids = list(puf_result.get("source_file_ids") or [])
        service_years = list(puf_result.get("service_years") or [])
        limitations = list(puf_result.get("reliability_limitations") or [])

        fallback_applied = bool(puf_result.get("fallback_applied"))
        fallback_reason = puf_result.get("fallback_reason")

        pending_count = int(puf_result.get("pending_record_count") or 0)
        valid_count = int(puf_result.get("valid_record_count") or 0)
        validation_summary = puf_result.get("row_validation_summary")

        period_start, period_end = _resolve_reporting_period_dates(pub_year, pub_quarter)

        signals: list[BenchmarkReferenceSignal] = []

        if dataset_type == "QPA_OFFERS":
            # QPA_OFFERS is strictly a dollar currency benchmark.
            metric_configs = [
                (
                    "initial_paid_median",
                    "valid_initial_paid_count",
                    "suppressed_initial_paid_count",
                    "invalid_or_unavailable_initial_paid_count",
                    "Initial Paid Median",
                    "CURRENCY (USD)",
                    "USD",
                ),
                (
                    "qpa_median",
                    "valid_qpa_count",
                    "suppressed_qpa_count",
                    "invalid_or_unavailable_qpa_count",
                    "QPA Median",
                    "CURRENCY (USD)",
                    "USD",
                ),
                (
                    "prevailing_offer_median",
                    "valid_offers_count",
                    "suppressed_offers_count",
                    "invalid_or_unavailable_offers_count",
                    "Prevailing Offer Median",
                    "CURRENCY (USD)",
                    "USD",
                ),
            ]

            for val_key, valid_key, supp_key, inv_key, label, unit_desc, curr in metric_configs:
                raw_val = puf_result.get(val_key)
                amount = _to_decimal(raw_val)
                if amount is None:
                    continue

                valid_n = int(puf_result.get(valid_key) or 0)
                supp_n = int(puf_result.get(supp_key) or 0)
                inv_n = int(puf_result.get(inv_key) or 0)

                ref_id = _generate_reference_id(
                    dataset_type=dataset_type,
                    metric_key=val_key,
                    service_code=effective_code,
                    place_of_service=clean_pos,
                    year=pub_year,
                    quarter=pub_quarter,
                )

                desc = _build_source_description(
                    dataset_type=dataset_type,
                    dataset_version=dataset_version,
                    metric_label=label,
                    metric_unit=unit_desc,
                    service_code=effective_code,
                    place_of_service=clean_pos,
                    actual_pos_scope=actual_pos_scope,
                    publication_release=pub_release,
                    reporting_year=pub_year,
                    reporting_quarter=pub_quarter,
                    total_records=total_sampled,
                    valid_observations=valid_n,
                    suppressed_count=supp_n,
                    invalid_count=inv_n,
                    row_validation_summary=validation_summary,
                    pending_record_count=pending_count,
                    valid_record_count=valid_count,
                    fallback_applied=fallback_applied,
                    fallback_reason=fallback_reason,
                    source_file_names=source_files,
                    source_file_ids=source_ids,
                    service_years=service_years,
                    limitations=limitations,
                )

                signal = BenchmarkReferenceSignal(
                    reference_id=ref_id,
                    reference_type=BenchmarkReferenceType.CMS_PUF,
                    service_code=effective_code,
                    geography=clean_pos,
                    currency=curr,
                    reference_amount=amount,
                    reference_period_start=period_start,
                    reference_period_end=period_end,
                    source_description=desc,
                    is_authoritative_contractual_evidence=False,
                )
                signals.append(signal)

                if primary_only:
                    break

        else:
            # GENERAL_OON and AIR_AMBULANCE publish QPA-relative ratios.
            # currency MUST be None. Never treat ratios as dollar amounts.
            ratio_configs = [
                (
                    "qpa_pct_of_median_median",
                    "valid_qpa_pct_of_median_count",
                    "suppressed_qpa_pct_of_median_count",
                    "invalid_or_unavailable_qpa_pct_of_median_count",
                    "QPA % of Median QPA (Ratio)",
                ),
                (
                    "prevailing_offer_pct_of_qpa_median",
                    "valid_prevailing_offer_pct_of_qpa_count",
                    "suppressed_prevailing_offer_pct_of_qpa_count",
                    "invalid_or_unavailable_prevailing_offer_pct_of_qpa_count",
                    "Prevailing Offer % of QPA (Ratio)",
                ),
                (
                    "health_plan_offer_pct_of_qpa_median",
                    "valid_health_plan_offer_pct_of_qpa_count",
                    "suppressed_prevailing_offer_pct_of_qpa_count",
                    "invalid_or_unavailable_prevailing_offer_pct_of_qpa_count",
                    "Health Plan Offer % of QPA (Ratio)",
                ),
                (
                    "provider_offer_pct_of_qpa_median",
                    "valid_provider_offer_pct_of_qpa_count",
                    "suppressed_prevailing_offer_pct_of_qpa_count",
                    "invalid_or_unavailable_prevailing_offer_pct_of_qpa_count",
                    "Provider Offer % of QPA (Ratio)",
                ),
            ]

            for val_key, valid_key, supp_key, inv_key, label in ratio_configs:
                raw_val = puf_result.get(val_key)
                amount = _to_decimal(raw_val)
                if amount is None:
                    continue

                valid_n = int(puf_result.get(valid_key) or 0)
                supp_n = int(puf_result.get(supp_key) or 0)
                inv_n = int(puf_result.get(inv_key) or 0)

                ref_id = _generate_reference_id(
                    dataset_type=dataset_type,
                    metric_key=val_key,
                    service_code=effective_code,
                    place_of_service=clean_pos,
                    year=pub_year,
                    quarter=pub_quarter,
                )

                desc = _build_source_description(
                    dataset_type=dataset_type,
                    dataset_version=dataset_version,
                    metric_label=label,
                    metric_unit="RATIO_TO_QPA",
                    service_code=effective_code,
                    place_of_service=clean_pos,
                    actual_pos_scope=actual_pos_scope,
                    publication_release=pub_release,
                    reporting_year=pub_year,
                    reporting_quarter=pub_quarter,
                    total_records=total_sampled,
                    valid_observations=valid_n,
                    suppressed_count=supp_n,
                    invalid_count=inv_n,
                    row_validation_summary=validation_summary,
                    pending_record_count=pending_count,
                    valid_record_count=valid_count,
                    fallback_applied=fallback_applied,
                    fallback_reason=fallback_reason,
                    source_file_names=source_files,
                    source_file_ids=source_ids,
                    service_years=service_years,
                    limitations=limitations,
                )

                signal = BenchmarkReferenceSignal(
                    reference_id=ref_id,
                    reference_type=BenchmarkReferenceType.CMS_PUF,
                    service_code=effective_code,
                    geography=clean_pos,
                    currency=None,  # STRICT: Ratio datasets must never have a currency
                    reference_amount=amount,
                    reference_period_start=period_start,
                    reference_period_end=period_end,
                    source_description=desc,
                    is_authoritative_contractual_evidence=False,
                )
                signals.append(signal)

                if primary_only:
                    break

        return tuple(signals)


def convert_puf_benchmark(
    puf_result: Mapping[str, Any] | None,
    *,
    service_code: str | None = None,
    primary_only: bool = False,
) -> tuple[BenchmarkReferenceSignal, ...]:
    """Functional helper converting raw PUF benchmark results into BenchmarkReferenceSignal objects."""
    adapter = PUFReferenceAdapter()
    return adapter.convert(
        puf_result,
        service_code=service_code,
        primary_only=primary_only,
    )


def get_puf_reference_signals(
    db_session: Session,
    *,
    service_code: str,
    place_of_service: str | None = None,
    dataset_type: PUFDatasetSelection = "AUTO",
    reporting_year: int | None = None,
    reporting_quarter: int | None = None,
    max_samples: int = 256,
    primary_only: bool = False,
    puf_service: PUFBenchmarkService | None = None,
) -> tuple[BenchmarkReferenceSignal, ...]:
    """Functional helper querying PUFBenchmarkService and converting results into signals."""
    adapter = PUFReferenceAdapter(puf_service=puf_service)
    return adapter.get_reference_signals(
        db_session,
        service_code=service_code,
        place_of_service=place_of_service,
        dataset_type=dataset_type,
        reporting_year=reporting_year,
        reporting_quarter=reporting_quarter,
        max_samples=max_samples,
        primary_only=primary_only,
    )

