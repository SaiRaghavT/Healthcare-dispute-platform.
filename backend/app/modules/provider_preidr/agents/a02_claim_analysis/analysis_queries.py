"""Read-only persistence query and hydration helpers for Agent A02 retrieval APIs."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
import re
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.app.modules.provider_preidr.models.analysis import (
    ClaimAnalysis,
    ClaimLineAnalysis,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    AggregateStatus,
    ClaimConsistencyResult,
    ClaimFinancialAnalysis,
    LineAggregateSummary,
    LineFinancialAnalysis,
    RemittanceReconciliationResult,
)
from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyContributingFactor,
    AnomalyDecision,
    AnomalyDetectionResult,
    AnomalyEvaluationStatus,
    AnomalySeverity,
    LineAnomalyResult,
    PaymentAnomalyMLResult,
)
from backend.app.modules.provider_preidr.schemas.api import (
    ClaimAnalysisHistoryResponse,
    ClaimAnalysisResponse,
)
from backend.app.modules.provider_preidr.schemas.orchestration import SourceType
from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationResult,
)
from backend.app.modules.provider_preidr.schemas.warnings import AnalysisWarning
from backend.app.modules.provider_preidr.services.A01_claim_intake.fhir_pos_parser import (
    normalize_pos_code,
)


def _source_filters(source_type: SourceType, source_id: UUID) -> tuple[Any, ...]:
    if source_type == "STAGED":
        return (
            ClaimAnalysis.intake_id == source_id,
            ClaimAnalysis.dispute_claim_id.is_(None),
        )
    if source_type == "CANONICAL":
        return (
            ClaimAnalysis.dispute_claim_id == source_id,
            ClaimAnalysis.intake_id.is_(None),
        )
    raise ValueError(f"Unsupported source_type: {source_type!r}")


def _hydrate_line_aggregate(
    raw_agg: Any,
    lines: list[ClaimLineAnalysis],
    attr_name: str,
) -> LineAggregateSummary:
    if isinstance(raw_agg, dict):
        return LineAggregateSummary.model_validate(raw_agg)
    non_null = sum(1 for item in lines if getattr(item, attr_name) is not None)
    status: AggregateStatus = "UNAVAILABLE" if non_null == 0 else "PARTIAL"
    return LineAggregateSummary(
        amount=None,
        status=status,
        lines_with_values=non_null,
        total_lines=len(lines),
    )


FOUR_PLACES = Decimal("0.0001")


def _normalize_ratio(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    quantized = value.quantize(FOUR_PLACES)
    return quantized if quantized == value else value


def _hydrate_financial(
    row: ClaimAnalysis,
    source_id: UUID,
    details: dict[str, Any],
) -> ClaimFinancialAnalysis | None:
    if row.data_completeness is None:
        return None

    sorted_lines = sorted(row.lines, key=lambda line: line.line_number)
    line_models = [
        LineFinancialAnalysis(
            line_number=line.line_number,
            billed_amount=line.billed_amount,
            allowed_amount=line.allowed_amount,
            paid_amount=line.paid_amount,
            currency=line.currency,
            disallowed_amount=line.disallowed_amount,
            disputed_amount=line.disputed_amount,
            payment_ratio_billed=_normalize_ratio(line.payment_ratio_billed),
            payment_ratio_allowed=_normalize_ratio(line.payment_ratio_allowed),
            warnings=list((line.line_details or {}).get("warnings", [])),
        )
        for line in sorted_lines
    ]

    line_aggs = details.get("line_aggregates")
    aggs_dict = line_aggs if isinstance(line_aggs, dict) else {}

    return ClaimFinancialAnalysis(
        claim_id=str(source_id),
        currency=row.currency,
        total_billed_header=row.header_billed_amount,
        total_allowed_header=row.header_allowed_amount,
        total_paid_header=row.header_paid_amount,
        total_billed_lines=row.line_total_billed_amount,
        total_allowed_lines=row.line_total_allowed_amount,
        total_paid_lines=row.line_total_paid_amount,
        line_billed_aggregate=_hydrate_line_aggregate(
            aggs_dict.get("billed"), sorted_lines, "billed_amount"
        ),
        line_allowed_aggregate=_hydrate_line_aggregate(
            aggs_dict.get("allowed"), sorted_lines, "allowed_amount"
        ),
        line_paid_aggregate=_hydrate_line_aggregate(
            aggs_dict.get("paid"), sorted_lines, "paid_amount"
        ),
        billed_amount_effective=row.effective_billed_amount,
        billed_amount_source=row.effective_billed_source,  # type: ignore[arg-type]
        allowed_amount_effective=row.effective_allowed_amount,
        allowed_amount_source=row.effective_allowed_source,  # type: ignore[arg-type]
        paid_amount_effective=row.effective_paid_amount,
        paid_amount_source=row.effective_paid_source,  # type: ignore[arg-type]
        total_disallowed_calculated=row.total_disallowed_amount,
        total_disputed_calculated=row.total_disputed_amount,
        billed_minus_allowed=(
            row.effective_billed_amount - row.effective_allowed_amount
            if row.effective_billed_amount is not None and row.effective_allowed_amount is not None
            else None
        ),
        allowed_minus_paid=(
            row.effective_allowed_amount - row.effective_paid_amount
            if row.effective_allowed_amount is not None and row.effective_paid_amount is not None
            else None
        ),
        billed_minus_paid=(
            row.effective_billed_amount - row.effective_paid_amount
            if row.effective_billed_amount is not None and row.effective_paid_amount is not None
            else None
        ),
        payment_ratio_billed=_normalize_ratio(row.payment_ratio_billed),
        payment_ratio_allowed=_normalize_ratio(row.payment_ratio_allowed),
        data_completeness=row.data_completeness,  # type: ignore[arg-type]
        lines=line_models,
        warnings=list(details.get("financial_warnings", [])),
    )


def _hydrate_consistency(
    row: ClaimAnalysis,
    details: dict[str, Any],
) -> ClaimConsistencyResult | None:
    raw_consistency = details.get("consistency")
    if isinstance(raw_consistency, dict):
        return ClaimConsistencyResult.model_validate(raw_consistency)
    if row.consistency_status is None:
        return None
    return ClaimConsistencyResult(
        is_consistent=row.consistency_status in ("PERFECT_MATCH", "ROUNDING_VARIANCE"),
        status=row.consistency_status,  # type: ignore[arg-type]
        currency_consistent=row.currency_consistent,
        currencies_found=[row.currency] if row.currency else [],
        issues=[],
    )


def _hydrate_remittance(
    row: ClaimAnalysis,
    source_id: UUID,
    details: dict[str, Any],
) -> RemittanceReconciliationResult | None:
    raw_remittance = details.get("claim_record_adjustment_comparison")
    if not isinstance(raw_remittance, dict):
        raw_remittance = details.get("remittance")
    if isinstance(raw_remittance, dict):
        return RemittanceReconciliationResult.model_validate(raw_remittance)
    if row.remittance_status is None:
        return None
    billed = row.effective_billed_amount
    paid = row.effective_paid_amount
    net_reduction = (
        billed - paid if billed is not None and paid is not None else None
    )
    return RemittanceReconciliationResult(
        claim_id=str(source_id),
        billed_amount=billed,
        paid_amount=paid,
        net_reduction=net_reduction,
        total_adjustments=(
            row.remittance_total_adjustments
            if row.remittance_total_adjustments is not None
            else None
        ),
        unreconciled_delta=row.remittance_unreconciled_delta,
        status=row.remittance_status,  # type: ignore[arg-type]
        is_reconciled=row.is_remittance_reconciled,
    )


def _extract_legacy_sample_size(warnings: list[str], prefix: str) -> int | None:
    for msg in warnings:
        if prefix.lower() in msg.lower():
            m = re.search(r"sample size\s*\((\d+)\)", msg, re.IGNORECASE)
            if m:
                return int(m.group(1))
    return None


def _hydrate_segmentation(
    row: ClaimAnalysis,
    source_id: UUID,
    details: dict[str, Any],
    line_count_fallback: int,
) -> ClaimSegmentationResult | None:
    if (
        row.assigned_segment is None
        or row.segmentation_confidence is None
        or row.segmentation_model_version is None
    ):
        return None
    raw_seg = details.get("segmentation")
    seg_details = raw_seg if isinstance(raw_seg, dict) else {}

    primary_code = seg_details.get("primary_service_code")
    primary_pos = seg_details.get("primary_place_of_service")
    line_count = int(seg_details.get("line_count", line_count_fallback))

    pos_status = seg_details.get("pos_status")
    pos_raw = seg_details.get("pos_raw")
    if pos_status is None:
        if primary_pos:
            norm_pos, derived_st = normalize_pos_code(primary_pos)
            primary_pos = norm_pos
            pos_status = derived_st
            pos_raw = pos_raw or primary_pos
        else:
            pos_status = "MISSING"

    evidence_used = list(seg_details.get("evidence_used", []))
    if not evidence_used:
        if primary_pos:
            evidence_used.append(f"Normalized POS {primary_pos}")
        if primary_code:
            evidence_used.append(f"Primary procedure code {primary_code}")
        if line_count > 0:
            evidence_used.append(f"{line_count} service line{'s' if line_count != 1 else ''}")

    limitations = list(seg_details.get("limitations", []))
    if not limitations and pos_status == "MISSING":
        limitations.append(
            "Place of Service (POS) was not supplied; segmentation relies on CPT/service-code taxonomy."
        )

    matched_rules = [
        str(rule).replace("POS (None)", "POS not supplied").replace("POS: None", "POS not supplied")
        for rule in seg_details.get("matched_rules", [])
    ]
    segment_rationale = (
        str(seg_details.get("segment_rationale", ""))
        .replace("POS: None", "POS not supplied")
        .replace("POS (None)", "POS not supplied")
    )

    return ClaimSegmentationResult(
        claim_id=str(source_id),
        assigned_segment=row.assigned_segment,  # type: ignore[arg-type]
        confidence=row.segmentation_confidence,
        matched_rules=matched_rules,
        segment_rationale=segment_rationale,
        line_count=line_count,
        primary_service_code=primary_code,
        primary_place_of_service=primary_pos,
        pos_status=pos_status,
        pos_raw=pos_raw,
        evidence_used=evidence_used,
        limitations=limitations,
        warnings=list(seg_details.get("warnings", [])),
        model_version=row.segmentation_model_version,
        service_category=seg_details.get("service_category", "UNKNOWN"),
        service_category_status=seg_details.get("service_category_status", "LEGACY_UNCLASSIFIED"),
        taxonomy_version=seg_details.get("taxonomy_version", "legacy-unknown"),
        mapping_provenance=list(seg_details.get("mapping_provenance", [])),
        care_setting=seg_details.get("care_setting", "UNKNOWN"),
        pos_values=list(seg_details.get("pos_values", [])),
        pos_raw_values=list(seg_details.get("pos_raw_values", [])),
        financial_value_category=seg_details.get("financial_value_category", "NOT_CLASSIFIED"),
        financial_value_threshold=seg_details.get("financial_value_threshold"),
        confidence_interpretation=seg_details.get(
            "confidence_interpretation", "LEGACY_UNCALIBRATED_HEURISTIC"
        ),
    )


def _hydrate_anomaly(
    row: ClaimAnalysis,
    source_id: UUID,
    details: dict[str, Any],
) -> AnomalyDetectionResult | None:
    if (
        row.anomaly_severity is None
        or row.detection_method is None
        or (row.anomaly_score is None and row.anomaly_severity != "INSUFFICIENT_DATA")
        or row.anomaly_model_version is None
    ):
        return None
    raw_anom = details.get("anomaly")
    anom_details = raw_anom if isinstance(raw_anom, dict) else {}
    features = dict(anom_details.get("features_evaluated", {}))
    warnings = list(anom_details.get("warnings", []))
    factors = [
        AnomalyContributingFactor.model_validate(factor)
        for factor in anom_details.get("contributing_factors", [])
    ]
    puf_comparison = anom_details.get("puf_benchmark_comparison")

    paid_missing = (
        ("paid_amount" in features and features.get("paid_amount") is None)
        or (row.effective_paid_amount is None)
    )
    payment_data_available = bool(anom_details.get("payment_data_available", not paid_missing))

    explicit_eval_status = anom_details.get("evaluation_status")
    if explicit_eval_status in ("EVALUATED", "NOT_EVALUATED"):
        eval_status: AnomalyEvaluationStatus = explicit_eval_status
    elif (
        row.anomaly_severity == "INSUFFICIENT_DATA"
        or row.anomaly_score is None
        or (paid_missing and len(factors) == 0)
    ):
        # Legacy snapshot compatibility: missing paid amount, NULL SQL score, or INSUFFICIENT_DATA means not evaluated
        eval_status = "NOT_EVALUATED"
    else:
        eval_status = "EVALUATED"

    if eval_status == "NOT_EVALUATED":
        score: float | None = None
        decision: AnomalyDecision = "NOT_EVALUATED"
        severity: AnomalySeverity = "INSUFFICIENT_DATA"
        is_anomaly = False
        not_eval_reason = anom_details.get("not_evaluated_reason") or (
            "Missing paid amount"
            if not payment_data_available
            else "Insufficient internal cohort and external CMS PUF benchmark data"
        )
    else:
        raw_score = anom_details.get("anomaly_score", row.anomaly_score)
        score = float(raw_score) if raw_score is not None else None
        decision = anom_details.get("anomaly_decision") or (
            "ANOMALY_DETECTED" if row.is_anomaly else "NO_ANOMALY_DETECTED"
        )
        severity = row.anomaly_severity  # type: ignore[assignment]
        is_anomaly = bool(row.is_anomaly)
        not_eval_reason = None

    # Separate internal cohort vs external CMS PUF metrics cleanly (including legacy records)
    if "internal_cohort_available" in anom_details:
        internal_available = bool(anom_details["internal_cohort_available"])
        internal_size = int(anom_details.get("internal_cohort_size", 0))
    elif row.detection_method in ("ROBUST_MAD_PAYER", "ROBUST_MAD_SERVICE_CODE", "ISOLATION_FOREST"):
        internal_available = True
        internal_size = row.anomaly_cohort_size if row.anomaly_cohort_size is not None else 0
    else:
        internal_available = False
        svc_sample = _extract_legacy_sample_size(warnings, "service code cohort")
        payer_sample = _extract_legacy_sample_size(warnings, "payer cohort")
        internal_size = svc_sample if svc_sample is not None else (payer_sample or 0)

    if "external_benchmark_available" in anom_details:
        external_available = bool(anom_details["external_benchmark_available"])
        external_count = int(anom_details.get("external_benchmark_sample_count", 0))
    elif row.detection_method == "CMS_PUF_BENCHMARK" and isinstance(puf_comparison, dict):
        external_available = True
        external_count = int(
            puf_comparison.get("valid_initial_paid_count")
            or row.anomaly_cohort_size
            or 0
        )
    else:
        external_available = False
        external_count = 0

    if "internal_payer_cohort_size" in anom_details:
        internal_payer_size = int(anom_details.get("internal_payer_cohort_size", 0))
    else:
        payer_sample = _extract_legacy_sample_size(warnings, "payer cohort")
        internal_payer_size = (
            payer_sample
            if payer_sample is not None
            else (internal_size if row.detection_method == "ROBUST_MAD_PAYER" else 0)
        )

    if "internal_service_code_cohort_size" in anom_details:
        internal_svc_size = int(anom_details.get("internal_service_code_cohort_size", 0))
    else:
        svc_sample = _extract_legacy_sample_size(warnings, "service code cohort")
        internal_svc_size = (
            svc_sample
            if svc_sample is not None
            else (internal_size if row.detection_method == "ROBUST_MAD_SERVICE_CODE" else 0)
        )

    internal_comparison_used = bool(
        anom_details.get(
            "internal_comparison_used",
            row.detection_method in ("ROBUST_MAD_PAYER", "ROBUST_MAD_SERVICE_CODE"),
        )
    )

    if "actual_benchmark_source" in anom_details:
        actual_benchmark_source = anom_details["actual_benchmark_source"]
    elif eval_status != "EVALUATED":
        actual_benchmark_source = "NONE"
    elif row.detection_method == "ROBUST_MAD_PAYER":
        actual_benchmark_source = "INTERNAL_PAYER_COHORT"
    elif row.detection_method == "ROBUST_MAD_SERVICE_CODE":
        actual_benchmark_source = "INTERNAL_SERVICE_CODE_COHORT"
    elif row.detection_method == "CMS_PUF_BENCHMARK":
        actual_benchmark_source = "EXTERNAL_CMS_PUF"
    else:
        actual_benchmark_source = "NONE"

    external_selection = anom_details.get("external_benchmark_selection")
    if external_selection is None and isinstance(puf_comparison, dict):
        dt = puf_comparison.get("dataset_type")
        pos_scope = puf_comparison.get("actual_pos_scope") or puf_comparison.get("place_of_service") or "ALL"
        if dt:
            external_selection = f"{dt} (POS: {pos_scope})"

    fallback_reason = anom_details.get("fallback_reason")

    line_results = [
        LineAnomalyResult.model_validate(lr)
        for lr in anom_details.get("line_results", [])
    ]
    ml_results = [
        PaymentAnomalyMLResult.model_validate(result)
        for result in anom_details.get("ml_results", [])
    ]
    default_scope = "NOT_EVALUATED" if eval_status == "NOT_EVALUATED" else "SINGLE_LINE"
    default_attr = "NO_PAYMENT_DATA" if not payment_data_available else "SINGLE_LINE_ATTRIBUTED"

    return AnomalyDetectionResult(
        claim_id=str(source_id),
        is_anomaly=is_anomaly,
        anomaly_score=score,
        severity=severity,
        evaluation_status=eval_status,
        anomaly_decision=decision,
        not_evaluated_reason=not_eval_reason,
        evaluation_scope=anom_details.get("evaluation_scope", default_scope),
        line_attribution_status=anom_details.get("line_attribution_status", default_attr),
        methodology_summary=anom_details.get("methodology_summary"),
        evaluated_line_count=int(
            anom_details.get(
                "evaluated_line_count",
                len([lr for lr in line_results if lr.evaluation_status == "EVALUATED"]),
            )
        ),
        total_line_count=int(anom_details.get("total_line_count", len(line_results))),
        payment_data_available=payment_data_available,
        internal_cohort_available=internal_available,
        internal_cohort_size=internal_size,
        internal_payer_cohort_size=internal_payer_size,
        internal_service_code_cohort_size=internal_svc_size,
        internal_cohort_min_threshold=int(anom_details.get("internal_cohort_min_threshold", 15)),
        internal_comparison_used=internal_comparison_used,
        external_benchmark_available=external_available,
        external_benchmark_sample_count=external_count,
        external_benchmark_selection=external_selection,
        actual_benchmark_source=actual_benchmark_source,
        fallback_reason=fallback_reason,
        evaluated_metrics=list(anom_details.get("evaluated_metrics", [])),
        unevaluated_metrics=list(anom_details.get("unevaluated_metrics", [])),
        detection_method=row.detection_method,  # type: ignore[arg-type]
        cohort_key=row.anomaly_cohort_key or "UNSPECIFIED",
        cohort_size=row.anomaly_cohort_size if row.anomaly_cohort_size is not None else 0,
        model_version=row.anomaly_model_version,
        features_evaluated=features,
        contributing_factors=factors,
        line_results=line_results,
        puf_benchmark_comparison=puf_comparison,
        ml_results=ml_results,
        limitations=list(anom_details.get("limitations", [])),
        warnings=warnings,
        metric_baselines=dict(anom_details.get("metric_baselines", {})),
        cohort_policy_notes=list(anom_details.get(
            "cohort_policy_notes",
            ["No approved peer-cohort time-window or claim-status eligibility policy is configured."],
        )),
        cohort_reproducibility=dict(anom_details.get("cohort_reproducibility", {})),
        payment_evidence_provenance=dict(anom_details.get("payment_evidence_provenance", {})),
    )


def serialize_claim_analysis(row: ClaimAnalysis) -> ClaimAnalysisResponse:
    """Hydrate a persisted ClaimAnalysis ORM snapshot into a ClaimAnalysisResponse."""
    if row.intake_id is not None and row.dispute_claim_id is None:
        source_type: SourceType = "STAGED"
        source_id = row.intake_id
    elif row.dispute_claim_id is not None and row.intake_id is None:
        source_type = "CANONICAL"
        source_id = row.dispute_claim_id
    else:
        raise ValueError(
            f"ClaimAnalysis {row.analysis_id} violates source parent exclusivity."
        )

    details: dict[str, Any] = dict(row.analysis_details or {})
    financial = _hydrate_financial(row, source_id, details)
    consistency = _hydrate_consistency(row, details)
    remittance = _hydrate_remittance(row, source_id, details)
    segmentation = _hydrate_segmentation(row, source_id, details, len(row.lines))
    anomaly = _hydrate_anomaly(row, source_id, details)

    warnings: list[str] = []
    if financial is not None:
        warnings.extend(financial.warnings)
        for line_item in financial.lines:
            warnings.extend(line_item.warnings)
    if consistency is not None:
        warnings.extend(consistency.issues)
    if remittance is not None:
        warnings.extend(remittance.notes)
    if segmentation is not None:
        warnings.extend(segmentation.warnings)
    if anomaly is not None:
        warnings.extend(anomaly.warnings)
    failure_reason = details.get("failure_reason")
    if isinstance(failure_reason, str) and failure_reason:
        warnings.append(failure_reason)

    orchestration_meta = details.get("orchestration")
    orch_dict = orchestration_meta if isinstance(orchestration_meta, dict) else {}

    return ClaimAnalysisResponse(
        analysis_id=row.analysis_id,
        source_type=source_type,
        source_id=source_id,
        intake_id=row.intake_id,
        dispute_claim_id=row.dispute_claim_id,
        dispute_id=row.dispute_id,
        analysis_version=row.analysis_version,
        is_latest=row.is_latest,
        analysis_status=row.analysis_status,  # type: ignore[arg-type]
        source_snapshot_hash=row.source_snapshot_hash,
        currency_consistent=row.currency_consistent,
        financial=financial,
        consistency=consistency,
        remittance=remittance,
        claim_record_adjustment_comparison=remittance,
        segmentation=segmentation,
        anomaly=anomaly,
        warnings=warnings,
        structured_warnings=[
            AnalysisWarning.model_validate(item)
            for item in details.get("structured_warnings", [])
        ],
        stale_retries=int(orch_dict.get("stale_retries", 0)),
        deadlock_retries=int(orch_dict.get("deadlock_retries", 0)),
        details=details,
        created_at=row.created_at,
    )


def get_analysis_by_id(
    db: Session,
    analysis_id: UUID,
) -> ClaimAnalysisResponse | None:
    """Retrieve one persisted ClaimAnalysis by its primary key."""
    statement = (
        select(ClaimAnalysis)
        .options(selectinload(ClaimAnalysis.lines))
        .where(ClaimAnalysis.analysis_id == analysis_id)
    )
    row = db.scalars(statement).first()
    if row is None:
        return None
    return serialize_claim_analysis(row)


def get_latest_claim_analysis(
    db: Session,
    *,
    source_type: SourceType,
    source_id: UUID,
) -> ClaimAnalysisResponse | None:
    """Retrieve the latest persisted ClaimAnalysis for a staged or canonical claim."""
    filters = _source_filters(source_type, source_id)
    statement = (
        select(ClaimAnalysis)
        .options(selectinload(ClaimAnalysis.lines))
        .where(*filters, ClaimAnalysis.is_latest.is_(True))
        .order_by(ClaimAnalysis.analysis_version.desc())
    )
    row = db.scalars(statement).first()
    if row is None:
        return None
    return serialize_claim_analysis(row)


def list_claim_analysis_history(
    db: Session,
    *,
    source_type: SourceType,
    source_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> ClaimAnalysisHistoryResponse:
    """List persisted ClaimAnalysis versions for a staged or canonical claim, newest first."""
    filters = _source_filters(source_type, source_id)

    total_statement = (
        select(func.count())
        .select_from(ClaimAnalysis)
        .where(*filters)
    )
    total = int(db.scalar(total_statement) or 0)

    items_statement = (
        select(ClaimAnalysis)
        .options(selectinload(ClaimAnalysis.lines))
        .where(*filters)
        .order_by(
            ClaimAnalysis.analysis_version.desc(),
            ClaimAnalysis.created_at.desc(),
        )
        .offset(offset)
        .limit(limit)
    )
    rows = db.scalars(items_statement).all()

    return ClaimAnalysisHistoryResponse(
        source_type=source_type,
        source_id=source_id,
        items=[serialize_claim_analysis(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
