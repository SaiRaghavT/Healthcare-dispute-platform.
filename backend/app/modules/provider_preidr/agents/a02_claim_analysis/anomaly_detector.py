from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from collections import defaultdict
import hashlib
import json
import statistics
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyContributingFactor,
    AnomalyDetectionResult,
    AnomalyInput,
    AnomalyLineInput,
    AnomalySeverity,
    BenchmarkSourceType,
    DetectionMethod,
    LineAnomalyResult,
    LinePaidDataSource,
    PaymentAnomalyMLResult,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.payment_anomaly_ml import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    PaymentAnomalyModel,
    extract_payment_features,
)
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.puf_benchmark_service import PUFBenchmarkService

MODEL_VERSION = "a02-mad-v1.3"
BASELINE_CALCULATION_VERSION = "a02-mad-baseline-v1"
COHORT_ELIGIBILITY_RULES_VERSION = "internal-peer-eligibility-v1"
MIN_COHORT_SIZE = 15
HIGH_ANOMALY_Z = 3.5
MEDIUM_ANOMALY_Z = 2.5
LOW_ANOMALY_Z = 2.0

_SEVERITY_RANK: dict[AnomalySeverity, int] = {
    "INSUFFICIENT_DATA": 0,
    "NORMAL": 1,
    "LOW": 2,
    "MEDIUM": 3,
    "HIGH": 4,
}


def _fingerprint_cohort(
    cohort_type: str,
    selection_criteria: dict[str, Any],
    cohort_data: list[dict[str, Any]],
) -> str:
    """Hash sorted pseudonymous membership and financial evidence, without storing peer IDs."""
    members = []
    for peer in cohort_data:
        peer_id = str(peer.get("claim_id", ""))
        peer_key = hashlib.sha256(peer_id.encode("utf-8")).hexdigest()
        evidence_lines = peer.get("_fingerprint_evidence") or []
        canonical_lines = sorted(
            json.dumps(line, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            for line in evidence_lines
        )
        members.append({"peer_key": peer_key, "evidence_lines": canonical_lines})
    payload = {
        "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
        "cohort_type": cohort_type,
        "eligibility_rules_version": COHORT_ELIGIBILITY_RULES_VERSION,
        "selection_criteria": selection_criteria,
        "members": sorted(members, key=lambda member: member["peer_key"]),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _fingerprint_external_benchmark(
    selection_criteria: dict[str, Any], benchmark: dict[str, Any] | None
) -> str | None:
    if benchmark is None:
        return None
    payload = {
        "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
        "cohort_type": "CMS_PUF_BENCHMARK",
        "selection_criteria": selection_criteria,
        "benchmark": benchmark,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _make_cohort_reproducibility(
    *,
    detection_method: str,
    payer_id: str | None,
    service_code: str | None,
    pos: str | None,
    currency: str | None,
    cohort_data: list[dict[str, Any]],
    payer_candidate: list[dict[str, Any]],
    service_candidate: list[dict[str, Any]],
    payer_candidate_attempted: bool,
    service_candidate_attempted: bool,
    puf_comparison: dict[str, Any] | None,
    selected_at: str,
) -> dict[str, Any]:
    payer_criteria = {
        "payer_id_sha256": hashlib.sha256(payer_id.encode("utf-8")).hexdigest() if payer_id else None,
        "service_code": service_code,
        "pos_scope": "NOT_FILTERED",
        "currency": currency.upper() if currency else None,
    }
    service_criteria = {
        "service_code": service_code,
        "pos_scope": "ALL_POS_FALLBACK" if any(peer.get("pos_fallback_applied") for peer in service_candidate) else (pos or "ALL_POS"),
        "currency": currency.upper() if currency else None,
    }
    attempts: list[dict[str, Any]] = []
    if payer_candidate_attempted:
        attempts.append({
            "selection_method": "PAYER_PROCEDURE",
            "criteria": payer_criteria,
            "unique_peer_claim_count": len(payer_candidate),
            "matching_service_line_count": sum(int(peer.get("service_line_count", 0)) for peer in payer_candidate),
            "metric_valid_observation_counts": {
                metric: sum(peer.get(metric) is not None for peer in payer_candidate)
                for metric in ("paid_amount", "paid_to_billed_ratio", "paid_to_allowed_ratio", "contractual_reduction_ratio")
            },
            "cohort_fingerprint": _fingerprint_cohort("PAYER_PROCEDURE", payer_criteria, payer_candidate),
        })
    if service_candidate_attempted:
        attempts.append({
            "selection_method": "PROCEDURE_POS",
            "criteria": service_criteria,
            "unique_peer_claim_count": len(service_candidate),
            "matching_service_line_count": sum(int(peer.get("service_line_count", 0)) for peer in service_candidate),
            "metric_valid_observation_counts": {
                metric: sum(peer.get(metric) is not None for peer in service_candidate)
                for metric in ("paid_amount", "paid_to_billed_ratio", "paid_to_allowed_ratio", "contractual_reduction_ratio")
            },
            "cohort_fingerprint": _fingerprint_cohort("PROCEDURE_POS", service_criteria, service_candidate),
        })

    internal_selected = detection_method in ("ROBUST_MAD_PAYER", "ROBUST_MAD_SERVICE_CODE")
    internal_attempted = payer_candidate_attempted or service_candidate_attempted
    external_selected = detection_method == "CMS_PUF_BENCHMARK"
    if detection_method == "ROBUST_MAD_PAYER":
        selected_type = "PAYER_PROCEDURE"
        selected_criteria = payer_criteria
        fingerprint = _fingerprint_cohort(selected_type, selected_criteria, cohort_data)
    elif detection_method == "ROBUST_MAD_SERVICE_CODE":
        selected_type = "PROCEDURE_POS"
        selected_criteria = service_criteria
        fingerprint = _fingerprint_cohort(selected_type, selected_criteria, cohort_data)
    elif external_selected:
        selected_type = "CMS_PUF_BENCHMARK"
        selected_criteria = {
            "service_code": service_code,
            "pos_scope": (puf_comparison or {}).get("actual_pos_scope") or (puf_comparison or {}).get("place_of_service") or "ALL_POS",
            "currency": currency.upper() if currency else None,
            "dataset_type": (puf_comparison or {}).get("dataset_type"),
            "dataset_version": (puf_comparison or {}).get("dataset_version") or (puf_comparison or {}).get("publication_release"),
        }
        fingerprint = _fingerprint_external_benchmark(selected_criteria, puf_comparison)
    else:
        selected_type = detection_method
        selected_criteria = {
            "payer_id_sha256": payer_criteria["payer_id_sha256"],
            "service_code": service_code,
            "pos_scope": pos or "ALL_POS",
            "currency": currency.upper() if currency else None,
        }
        fingerprint = None

    metric_counts = {
        metric: sum(peer.get(metric) is not None for peer in cohort_data)
        for metric in (
            "paid_amount", "paid_to_billed_ratio", "paid_to_allowed_ratio",
            "contractual_reduction_ratio",
        )
    }
    if external_selected:
        metric_counts["paid_amount"] = int((puf_comparison or {}).get("valid_initial_paid_count") or 0)
    return {
        "selection_method": selected_type,
        "cohort_type": selected_type,
        "selection_criteria": selected_criteria,
        "peer_financial_evidence_source": "CANONICAL_DISPUTE_LINE_ITEM",
        "currency": currency.upper() if currency else None,
        "observation_unit": "UNIQUE_CLAIM" if internal_selected or internal_attempted else "PUF_RECORD" if external_selected else "NONE",
        "unique_peer_claim_count": len(cohort_data) if internal_selected else 0 if internal_attempted else None,
        "matching_service_line_count": sum(int(peer.get("service_line_count", 0)) for peer in cohort_data) if internal_selected else 0 if internal_attempted else None,
        "target_claim_excluded": True if internal_selected or internal_attempted else None,
        "metric_valid_observation_counts": metric_counts,
        "cohort_selection_timestamp": selected_at,
        "eligibility_rules_version": COHORT_ELIGIBILITY_RULES_VERSION,
        "eligibility_rules": [
            "Exact service-code match; payer cohort additionally requires exact payer organization.",
            "Currency must match the analyzed claim; billed amount must be present and positive.",
            "Analyzed target claim is excluded; repeated service lines are collapsed to one claim observation.",
            "Missing feature values are excluded from that feature's baseline only.",
            "Peer financial values are read from canonical dispute_line_item source rows; accepted-remittance analysis snapshots are not joined.",
            "Staged intake records are not part of the canonical dispute_line_item peer query.",
            "No claim-status, remittance correction-state, or historical time-window filter is configured.",
        ],
        "cohort_fingerprint": fingerprint,
        "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
        "attempted_cohorts": attempts,
    }


def _get_feature_dispersion_scale(
    feature_name: str,
    median_val: float,
    mad: float,
) -> tuple[float, bool]:
    """
    Compute statistically robust dispersion scale with feature-specific floors.

    When cohort MAD is zero (e.g., constant fee schedule or identical seed records),
    apply feature-specific tolerance floors:
      - Monetary amounts: max($5.00, 5% of cohort median)
      - Ratios: 0.02 (2 percentage points)
    """
    is_monetary = "amount" in feature_name
    min_floor = max(5.00, abs(median_val) * 0.05) if is_monetary else 0.02
    if mad > min_floor:
        return mad, False
    return min_floor, True


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        clean = item.strip()
        if not clean:
            continue
        key = clean.lower()
        if key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def _build_single_unit_methodology(unit: "_UnitEvalOutcome", *, scope_noun: str) -> str:
    """Build an accurate methodology summary separating benchmark lookup from payment evaluation."""
    if unit.evaluation_status == "EVALUATED":
        if unit.internal_comparison_used:
            return (
                f"{scope_noun} claim evaluated directly against matching internal historical cohort benchmark "
                f"({unit.internal_cohort_size} claims)."
            )
        return (
            f"{scope_noun} claim evaluated directly against matching external CMS PUF reference benchmark "
            f"({unit.external_benchmark_sample_count} valid observations)."
        )

    if not unit.payment_data_available:
        if unit.external_benchmark_available or unit.internal_cohort_available:
            return (
                f"{scope_noun} benchmark lookup completed. "
                "Payment anomaly evaluation was skipped because the paid amount is unavailable."
            )
        return (
            f"{scope_noun} benchmark lookup found no usable comparison benchmark. "
            "Payment anomaly evaluation was skipped because the paid amount is unavailable."
        )

    if (
        unit.puf_benchmark_comparison is not None
        and not unit.puf_benchmark_comparison.get("supports_dollar_payment_scoring", True)
    ):
        return (
            f"{scope_noun} benchmark lookup completed using a ratio/outcome dataset; "
            "dollar payment anomaly scoring was not evaluated."
        )

    return (
        f"{scope_noun} benchmark lookup found insufficient internal cohort and no usable external scoring benchmark; "
        "payment anomaly evaluation was skipped."
    )


@dataclass
class _UnitEvalOutcome:
    is_anomaly: bool
    anomaly_score: float | None
    severity: AnomalySeverity
    evaluation_status: str
    anomaly_decision: str
    not_evaluated_reason: str | None
    payment_data_available: bool
    internal_cohort_available: bool
    internal_cohort_size: int
    internal_payer_cohort_size: int
    internal_service_code_cohort_size: int
    internal_comparison_used: bool
    external_benchmark_available: bool
    external_benchmark_sample_count: int
    external_benchmark_selection: str | None
    actual_benchmark_source: BenchmarkSourceType
    fallback_reason: str | None
    evaluated_metrics: list[str]
    unevaluated_metrics: list[str]
    detection_method: DetectionMethod
    cohort_key: str
    cohort_size: int
    features_evaluated: dict[str, float | None]
    contributing_factors: list[AnomalyContributingFactor]
    puf_benchmark_comparison: dict[str, Any] | None
    warnings: list[str]
    metric_baselines: dict[str, dict[str, Any]] = field(default_factory=dict)
    service_line_count: int = 0
    cohort_reproducibility: dict[str, Any] = field(default_factory=dict)


class PaymentAnomalyDetector:
    """
    ML-D1-02 Payment Anomaly Detector.

    Uses a deterministic, statistically robust Median Absolute Deviation (MAD) baseline
    with Modified Z-Scores across hierarchical cohorts:
      1. Primary: Payer x Service Code (when N >= 15)
      2. Secondary: Service Code x Place of Service (when N >= 15)
      3. Tertiary Fallback: CMS Federal IDR PUF Benchmark (External Reference Indicator)

    Multi-line & Attribution Rules:
      - Single-line claims evaluate directly against the line/claim financials.
      - Multi-line claims with line-level paid amounts evaluate each line independently
        without double-counting claim-level paid totals, then aggregate claim-level status.
      - Multi-line claims with ONLY claim-level paid amounts never arbitrarily attribute
        payment to the first line:
          * If all lines share an identical CPT code, normalize claim paid per unit/line
            against the benchmark while keeping line-level attribution marked NOT_EVALUATED.
          * If lines span heterogeneous CPT codes (or missing codes), mark both claim-level
            and line-level evaluations NOT_EVALUATED because lump-sum payment attribution is
            impossible, while still surfacing external PUF benchmarks per line.
      - Missing paid amount or missing/non-dollar benchmark always returns NOT_EVALUATED
        with anomaly_score = None (never fabricated 0.00 / NORMAL).
    """

    def __init__(
        self,
        puf_service: PUFBenchmarkService | None = None,
        ml_model: PaymentAnomalyModel | None = None,
        *,
        enable_experimental_ml: bool = False,
    ):
        self.puf_service = puf_service or PUFBenchmarkService()
        self.ml_model = ml_model
        self.enable_experimental_ml = enable_experimental_ml

    def detect_anomaly(
        self,
        db_session: Session,
        claim_input: AnomalyInput,
    ) -> AnomalyDetectionResult:
        statistical_result = self._detect_statistical_anomaly(
            db_session, claim_input
        )
        input_line_provenance = {
            line.line_number: line.payment_evidence_provenance
            for line in claim_input.lines
        }
        line_results = [
            line_result.model_copy(update={
                "payment_evidence_provenance": input_line_provenance.get(
                    line_result.line_number, {}
                )
            })
            for line_result in statistical_result.line_results
        ]
        if not statistical_result.cohort_reproducibility and line_results:
            cohort_reproducibility = {
                "selection_method": "LINE_LEVEL_AGGREGATION",
                "cohort_type": "LINE_LEVEL_AGGREGATION",
                "observation_unit": "UNIQUE_CLAIM_PER_SERVICE_LINE_COHORT",
                "cohort_selection_timestamp": datetime.now(timezone.utc).isoformat(),
                "eligibility_rules_version": COHORT_ELIGIBILITY_RULES_VERSION,
                "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
                "cohort_fingerprint": hashlib.sha256(
                    json.dumps(
                        [line.cohort_reproducibility.get("cohort_fingerprint") for line in line_results],
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest(),
                "unit_cohorts": [line.cohort_reproducibility for line in line_results],
            }
        else:
            cohort_reproducibility = dict(statistical_result.cohort_reproducibility)
        if statistical_result.line_attribution_status == "LINE_LEVEL_PAID" and line_results:
            sources = {
                item.get("selected_evidence_source", "UNKNOWN")
                for item in input_line_provenance.values()
            }
            selected_source = next(iter(sources)) if len(sources) == 1 else "MIXED_LINE_SOURCES"
            payment_provenance = {
                "selected_evidence_source": selected_source,
                "line_evidence": [
                    {"line_number": line.line_number, **line.payment_evidence_provenance}
                    for line in line_results
                ],
            }
        else:
            payment_provenance = dict(claim_input.payment_evidence_provenance)
        cohort_reproducibility["payment_evidence_provenance"] = payment_provenance
        return statistical_result.model_copy(update={
            "ml_results": self._evaluate_ml(claim_input),
            "line_results": line_results,
            "payment_evidence_provenance": payment_provenance,
            "cohort_reproducibility": cohort_reproducibility,
        })

    def _evaluate_ml(self, claim_input: AnomalyInput) -> list[PaymentAnomalyMLResult]:
        if not claim_input.lines:
            return [
                self._evaluate_ml_unit(
                    scope="CLAIM",
                    line_number=None,
                    billed=claim_input.billed_amount,
                    allowed=claim_input.allowed_amount,
                    paid=claim_input.paid_amount,
                    currency=claim_input.currency,
                    service_code=claim_input.service_code,
                    place_of_service=claim_input.place_of_service,
                    payer_id=claim_input.payer_id,
                    evidence_status=claim_input.ml_evidence_status,
                    correction_lineage_validated=(
                        claim_input.ml_correction_lineage_validated
                    ),
                    attribution_status=claim_input.ml_attribution_status,
                    input_snapshot_hash=claim_input.input_snapshot_hash,
                )
            ]

        if any(
            line.paid_amount is not None
            and line.ml_evidence_status == "ELIGIBLE"
            for line in claim_input.lines
        ):
            return [
                self._evaluate_ml_unit(
                    scope="SERVICE_LINE",
                    line_number=line.line_number,
                    billed=line.billed_amount,
                    allowed=line.allowed_amount,
                    paid=line.paid_amount,
                    currency=line.currency or claim_input.currency,
                    service_code=line.service_code,
                    place_of_service=line.place_of_service,
                    payer_id=claim_input.payer_id,
                    evidence_status=line.ml_evidence_status,
                    correction_lineage_validated=(
                        line.ml_correction_lineage_validated
                    ),
                    attribution_status=line.ml_attribution_status,
                    input_snapshot_hash=claim_input.input_snapshot_hash,
                )
                for line in claim_input.lines
            ]

        service_codes = {
            line.service_code.strip()
            for line in claim_input.lines
            if line.service_code and line.service_code.strip()
        }
        service_places = {line.place_of_service for line in claim_input.lines}
        if (
            len(service_codes) == 1
            and all(line.service_code for line in claim_input.lines)
            and len(service_places) == 1
        ):
            return [
                self._evaluate_ml_unit(
                    scope="CLAIM",
                    line_number=None,
                    billed=claim_input.billed_amount,
                    allowed=claim_input.allowed_amount,
                    paid=claim_input.paid_amount,
                    currency=claim_input.currency,
                    service_code=next(iter(service_codes)),
                    place_of_service=next(iter(service_places)),
                    payer_id=claim_input.payer_id,
                    evidence_status=claim_input.ml_evidence_status,
                    correction_lineage_validated=(
                        claim_input.ml_correction_lineage_validated
                    ),
                    attribution_status=claim_input.ml_attribution_status,
                    input_snapshot_hash=claim_input.input_snapshot_hash,
                )
            ]
        return [
            PaymentAnomalyMLResult(
                result_status="NOT_EVALUATED",
                scope="UNATTRIBUTABLE",
                input_snapshot_hash=claim_input.input_snapshot_hash,
                reason=(
                    "Claim-level payment cannot be assigned to a heterogeneous "
                    "service-line cohort."
                ),
            )
        ]

    def _evaluate_ml_unit(
        self,
        *,
        scope: str,
        line_number: int | None,
        billed: Decimal | None,
        allowed: Decimal | None,
        paid: Decimal | None,
        currency: str | None,
        service_code: str | None,
        place_of_service: str | None,
        payer_id: str | None,
        evidence_status: str,
        correction_lineage_validated: bool,
        attribution_status: str,
        input_snapshot_hash: str | None,
    ) -> PaymentAnomalyMLResult:
        normalized_currency = currency.strip().upper() if currency else None
        cohort_key = (
            f"PAYER:{payer_id.strip() if payer_id else 'UNKNOWN'}"
            f"|CPT:{service_code.strip() if service_code else 'UNKNOWN'}"
            f"|POS:{place_of_service.strip() if place_of_service else 'ALL'}"
        )
        extraction = extract_payment_features(
            billed_amount=billed,
            allowed_amount=allowed,
            paid_amount=paid,
            currency=currency,
            scope=scope,
            cohort_key=cohort_key,
            evidence_status=evidence_status,
            currency_consistent=evidence_status != "CURRENCY_CONFLICT",
            attribution_status=attribution_status,
            correction_lineage_validated=correction_lineage_validated,
        )
        if extraction.features is None:
            return PaymentAnomalyMLResult(
                result_status="INSUFFICIENT_EVIDENCE",
                scope=scope,  # type: ignore[arg-type]
                line_number=line_number,
                input_snapshot_hash=input_snapshot_hash,
                scope_currency=normalized_currency,
                cohort_key=cohort_key,
                reason=extraction.reason,
            )
        feature_values = dict(zip(FEATURE_NAMES, extraction.features))
        if not self.enable_experimental_ml:
            return PaymentAnomalyMLResult(
                result_status="MODEL_UNAVAILABLE",
                scope=scope,  # type: ignore[arg-type]
                line_number=line_number,
                feature_schema_version=FEATURE_SCHEMA_VERSION,
                input_snapshot_hash=input_snapshot_hash,
                scope_currency=normalized_currency,
                cohort_key=cohort_key,
                features_evaluated=feature_values,
                reason="Experimental ML inference is disabled; the A02 MAD baseline remains unchanged.",
            )
        if self.ml_model is None:
            return PaymentAnomalyMLResult(
                result_status="MODEL_UNAVAILABLE",
                scope=scope,  # type: ignore[arg-type]
                line_number=line_number,
                feature_schema_version=FEATURE_SCHEMA_VERSION,
                input_snapshot_hash=input_snapshot_hash,
                scope_currency=normalized_currency,
                cohort_key=cohort_key,
                features_evaluated=feature_values,
                reason="No approved A02 payment anomaly model artifact is configured.",
            )

        manifest = self.ml_model.manifest
        provenance = {
            "model_name": manifest.model_name,
            "model_version": manifest.model_version,
            "artifact_id": manifest.artifact_id,
            "artifact_sha256": manifest.artifact_sha256,
            "feature_schema_version": manifest.feature_schema_version,
            "training_dataset_fingerprint": manifest.dataset_fingerprint,
            "training_dataset_provenance": manifest.dataset_provenance,
            "training_timestamp": manifest.training_timestamp,
            "evaluation_report_version": manifest.evaluation_report_version,
            "input_snapshot_hash": input_snapshot_hash,
            "scope_currency": normalized_currency,
            "cohort_key": cohort_key,
            "features_evaluated": feature_values,
            "decision_configuration": {
                **manifest.model_configuration,
                "training_score_threshold_raw": (
                    manifest.training_score_threshold
                ),
                "anomaly_score_threshold": 1.0 - manifest.contamination,
                "anomaly_score_calibration": (
                    "one_minus_empirical_training_score_percentile"
                ),
            },
        }
        if (
            manifest.release_status != "APPROVED"
            or manifest.dataset_kind != "REAL"
            or not manifest.evaluation_report.get("release_gate_passed")
            or not manifest.approval_reference
            or not manifest.artifact_sha256
        ):
            return PaymentAnomalyMLResult(
                result_status="EVALUATION_GATE_FAILED",
                scope=scope,  # type: ignore[arg-type]
                line_number=line_number,
                **provenance,
                reason=(
                    "The model has not passed the required release review; "
                    f"artifact status is {manifest.release_status} or its approval "
                    "manifest is incomplete."
                ),
            )
        if (
            manifest.feature_schema_version != FEATURE_SCHEMA_VERSION
            or tuple(manifest.feature_names) != FEATURE_NAMES
            or manifest.scope != scope
            or manifest.currency != (normalized_currency or "")
            or manifest.cohort_key != cohort_key
        ):
            return PaymentAnomalyMLResult(
                result_status="MODEL_UNAVAILABLE",
                scope=scope,  # type: ignore[arg-type]
                line_number=line_number,
                **provenance,
                reason="Approved model does not match the input scope, cohort, currency, or feature schema.",
            )
        try:
            raw_score, anomaly_score, is_anomaly = self.ml_model.score(
                extraction.features
            )
        except (ValueError, TypeError, IndexError) as exc:
            return PaymentAnomalyMLResult(
                result_status="MODEL_UNAVAILABLE",
                scope=scope,  # type: ignore[arg-type]
                line_number=line_number,
                **provenance,
                reason=f"Model inference failed validation: {exc}",
            )
        return PaymentAnomalyMLResult(
            result_status="EVALUATED",
            scope=scope,  # type: ignore[arg-type]
            line_number=line_number,
            is_anomaly=is_anomaly,
            anomaly_score=anomaly_score,
            raw_model_score=raw_score,
            inference_timestamp=datetime.now(timezone.utc).isoformat(),
            decision_threshold=manifest.training_score_threshold,
            anomaly_score_threshold=1.0 - manifest.contamination,
            **provenance,
        )

    def _detect_statistical_anomaly(
        self,
        db_session: Session,
        claim_input: AnomalyInput,
    ) -> AnomalyDetectionResult:
        lines = list(claim_input.lines or [])

        # Legacy flat single-unit callers (no explicit lines array)
        if not lines:
            unit = self._evaluate_single_unit(
                db_session,
                service_code=claim_input.service_code,
                payer_id=claim_input.payer_id,
                place_of_service=claim_input.place_of_service,
                billed=float(claim_input.billed_amount) if claim_input.billed_amount is not None else None,
                allowed=float(claim_input.allowed_amount) if claim_input.allowed_amount is not None else None,
                paid=float(claim_input.paid_amount) if claim_input.paid_amount is not None else None,
                currency=claim_input.currency,
                target_claim_id=claim_input.claim_id,
            )
            return AnomalyDetectionResult(
                claim_id=claim_input.claim_id,
                is_anomaly=unit.is_anomaly,
                anomaly_score=unit.anomaly_score,
                severity=unit.severity,
                evaluation_status=unit.evaluation_status,  # type: ignore[arg-type]
                anomaly_decision=unit.anomaly_decision,  # type: ignore[arg-type]
                not_evaluated_reason=unit.not_evaluated_reason,
                evaluation_scope="SINGLE_LINE" if unit.evaluation_status == "EVALUATED" else "NOT_EVALUATED",
                line_attribution_status=(
                    "SINGLE_LINE_ATTRIBUTED" if unit.payment_data_available else "NO_PAYMENT_DATA"
                ),
                methodology_summary=_build_single_unit_methodology(unit, scope_noun="Single-unit"),
                evaluated_line_count=1 if unit.evaluation_status == "EVALUATED" else 0,
                total_line_count=1 if claim_input.service_code else 0,
                payment_data_available=unit.payment_data_available,
                internal_cohort_available=unit.internal_cohort_available,
                internal_cohort_size=unit.internal_cohort_size,
                internal_payer_cohort_size=unit.internal_payer_cohort_size,
                internal_service_code_cohort_size=unit.internal_service_code_cohort_size,
                internal_cohort_min_threshold=MIN_COHORT_SIZE,
                internal_comparison_used=unit.internal_comparison_used,
                external_benchmark_available=unit.external_benchmark_available,
                external_benchmark_sample_count=unit.external_benchmark_sample_count,
                external_benchmark_selection=unit.external_benchmark_selection,
                actual_benchmark_source=unit.actual_benchmark_source,
                fallback_reason=unit.fallback_reason,
                evaluated_metrics=unit.evaluated_metrics,
                unevaluated_metrics=unit.unevaluated_metrics,
                detection_method=unit.detection_method,
                cohort_key=unit.cohort_key,
                cohort_size=unit.cohort_size,
                model_version=MODEL_VERSION,
                features_evaluated=unit.features_evaluated,
                contributing_factors=unit.contributing_factors,
                line_results=[],
                puf_benchmark_comparison=unit.puf_benchmark_comparison,
                metric_baselines=unit.metric_baselines,
                cohort_reproducibility=unit.cohort_reproducibility,
                limitations=[],
                warnings=_dedupe_preserve_order(unit.warnings),
            )

        # Single service line: unambiguously map sole line code/POS to line or claim-level financials
        if len(lines) == 1:
            return self._detect_single_line_claim(db_session, claim_input, lines[0])

        # Multi-line claim (>= 2 lines)
        return self._detect_multi_line_claim(db_session, claim_input, lines)

    def _detect_single_line_claim(
        self,
        db_session: Session,
        claim_input: AnomalyInput,
        line: AnomalyLineInput,
    ) -> AnomalyDetectionResult:
        eff_svc = (line.service_code or claim_input.service_code or "").strip() or None
        eff_pos = (line.place_of_service or claim_input.place_of_service or "").strip() or None
        billed_dec = line.billed_amount if line.billed_amount is not None else claim_input.billed_amount
        allowed_dec = line.allowed_amount if line.allowed_amount is not None else claim_input.allowed_amount
        if line.paid_amount is not None:
            paid_dec = line.paid_amount
            paid_source: LinePaidDataSource = "LINE_PAID"
        elif claim_input.paid_amount is not None:
            paid_dec = claim_input.paid_amount
            paid_source = "CLAIM_SINGLE_LINE"
        else:
            paid_dec = None
            paid_source = "MISSING"

        unit = self._evaluate_single_unit(
            db_session,
            service_code=eff_svc,
            payer_id=claim_input.payer_id,
            place_of_service=eff_pos,
            billed=float(billed_dec) if billed_dec is not None else None,
            allowed=float(allowed_dec) if allowed_dec is not None else None,
            paid=float(paid_dec) if paid_dec is not None else None,
            currency=line.currency or claim_input.currency,
            target_claim_id=claim_input.claim_id,
        )
        line_res = self._build_line_result(line, unit, paid_source=paid_source)
        return AnomalyDetectionResult(
            claim_id=claim_input.claim_id,
            is_anomaly=unit.is_anomaly,
            anomaly_score=unit.anomaly_score,
            severity=unit.severity,
            evaluation_status=unit.evaluation_status,  # type: ignore[arg-type]
            anomaly_decision=unit.anomaly_decision,  # type: ignore[arg-type]
            not_evaluated_reason=unit.not_evaluated_reason,
            evaluation_scope="SINGLE_LINE" if unit.evaluation_status == "EVALUATED" else "NOT_EVALUATED",
            line_attribution_status=(
                "SINGLE_LINE_ATTRIBUTED" if unit.payment_data_available else "NO_PAYMENT_DATA"
            ),
            methodology_summary=_build_single_unit_methodology(unit, scope_noun="Single-line"),
            evaluated_line_count=1 if unit.evaluation_status == "EVALUATED" else 0,
            total_line_count=1,
            payment_data_available=unit.payment_data_available,
            internal_cohort_available=unit.internal_cohort_available,
            internal_cohort_size=unit.internal_cohort_size,
            internal_payer_cohort_size=unit.internal_payer_cohort_size,
            internal_service_code_cohort_size=unit.internal_service_code_cohort_size,
            internal_cohort_min_threshold=MIN_COHORT_SIZE,
            internal_comparison_used=unit.internal_comparison_used,
            external_benchmark_available=unit.external_benchmark_available,
            external_benchmark_sample_count=unit.external_benchmark_sample_count,
            external_benchmark_selection=unit.external_benchmark_selection,
            actual_benchmark_source=unit.actual_benchmark_source,
            fallback_reason=unit.fallback_reason,
            evaluated_metrics=unit.evaluated_metrics,
            unevaluated_metrics=unit.unevaluated_metrics,
            detection_method=unit.detection_method,
            cohort_key=unit.cohort_key,
            cohort_size=unit.cohort_size,
            model_version=MODEL_VERSION,
            features_evaluated=unit.features_evaluated,
            contributing_factors=unit.contributing_factors,
            line_results=[line_res],
            puf_benchmark_comparison=unit.puf_benchmark_comparison,
            metric_baselines=unit.metric_baselines,
            cohort_reproducibility=unit.cohort_reproducibility,
            limitations=[],
            warnings=_dedupe_preserve_order(unit.warnings),
        )

    def _detect_multi_line_claim(
        self,
        db_session: Session,
        claim_input: AnomalyInput,
        lines: list[AnomalyLineInput],
    ) -> AnomalyDetectionResult:
        claim_billed = float(claim_input.billed_amount) if claim_input.billed_amount is not None else None
        claim_allowed = float(claim_input.allowed_amount) if claim_input.allowed_amount is not None else None
        claim_paid = float(claim_input.paid_amount) if claim_input.paid_amount is not None else None

        claim_features = {
            "billed_amount": claim_billed,
            "allowed_amount": claim_allowed,
            "paid_amount": claim_paid,
            "paid_to_billed_ratio": (
                round(claim_paid / claim_billed, 4)
                if (claim_paid is not None and claim_billed is not None and claim_billed > 0)
                else None
            ),
            "paid_to_allowed_ratio": (
                round(claim_paid / claim_allowed, 4)
                if (claim_paid is not None and claim_allowed is not None and claim_allowed > 0)
                else None
            ),
            "contractual_reduction_ratio": (
                round((claim_billed - claim_allowed) / claim_billed, 4)
                if (claim_billed is not None and claim_allowed is not None and claim_billed > 0)
                else None
            ),
        }

        lines_with_paid = [l for l in lines if l.paid_amount is not None]

        # Path 1: At least one line has explicit line-level paid amount -> evaluate per line, NEVER double-count header paid
        if lines_with_paid:
            line_results: list[LineAnomalyResult] = []
            units_by_line: dict[int, _UnitEvalOutcome] = {}
            line_warnings: list[str] = []
            limitations: list[str] = []
            evaluated_lines: list[LineAnomalyResult] = []
            contributing_factors: list[AnomalyContributingFactor] = []

            for line in lines:
                paid_val = float(line.paid_amount) if line.paid_amount is not None else None
                paid_source: LinePaidDataSource = "LINE_PAID" if paid_val is not None else "MISSING"
                unit = self._evaluate_single_unit(
                    db_session,
                    service_code=line.service_code,
                    payer_id=claim_input.payer_id,
                    place_of_service=line.place_of_service,
                    billed=float(line.billed_amount) if line.billed_amount is not None else None,
                    allowed=float(line.allowed_amount) if line.allowed_amount is not None else None,
                    paid=paid_val,
                    currency=line.currency or claim_input.currency,
                    target_claim_id=claim_input.claim_id,
                )
                units_by_line[line.line_number] = unit
                lres = self._build_line_result(line, unit, paid_source=paid_source)
                line_results.append(lres)
                line_warnings.extend(unit.warnings)

                if lres.evaluation_status == "EVALUATED":
                    evaluated_lines.append(lres)
                    for fac in lres.contributing_factors:
                        tagged_explanation = (
                            f"[Line #{lres.line_number}"
                            f"{f' · CPT {lres.service_code}' if lres.service_code else ''}] "
                            f"{fac.explanation}"
                        )
                        contributing_factors.append(
                            fac.model_copy(update={"explanation": tagged_explanation})
                        )

            unevaluated_lines = [l for l in line_results if l.evaluation_status != "EVALUATED"]
            if unevaluated_lines:
                line_nums = ", ".join(f"#{l.line_number}" for l in unevaluated_lines)
                limitations.append(
                    f"{len(unevaluated_lines)} of {len(line_results)} service line(s) ({line_nums}) "
                    "could not be scored because line-level paid amount or benchmark data was unavailable."
                )

            if not evaluated_lines:
                rep_line = next(
                    (l for l in line_results if l.puf_benchmark_comparison is not None),
                    line_results[0],
                )
                rep_unit = units_by_line[rep_line.line_number]
                any_ext = any(l.external_benchmark_available for l in line_results)
                any_int = any(l.internal_cohort_available for l in line_results)
                return AnomalyDetectionResult(
                    claim_id=claim_input.claim_id,
                    is_anomaly=False,
                    anomaly_score=None,
                    severity="INSUFFICIENT_DATA",
                    evaluation_status="NOT_EVALUATED",
                    anomaly_decision="NOT_EVALUATED",
                    not_evaluated_reason=(
                        "None of the service lines had both line-level paid amounts and valid benchmarks"
                    ),
                    evaluation_scope="NOT_EVALUATED",
                    line_attribution_status="LINE_LEVEL_PAID",
                    methodology_summary=(
                        f"Per-line evaluation attempted across {len(lines)} service lines; "
                        "0 lines had sufficient paid data and dollar benchmarks to score."
                    ),
                    evaluated_line_count=0,
                    total_line_count=len(lines),
                    payment_data_available=True,
                    internal_cohort_available=any_int,
                    internal_cohort_size=rep_line.internal_cohort_size,
                    internal_payer_cohort_size=rep_unit.internal_payer_cohort_size,
                    internal_service_code_cohort_size=rep_unit.internal_service_code_cohort_size,
                    internal_cohort_min_threshold=MIN_COHORT_SIZE,
                    internal_comparison_used=rep_unit.internal_comparison_used,
                    external_benchmark_available=any_ext,
                    external_benchmark_sample_count=rep_line.external_benchmark_sample_count,
                    external_benchmark_selection=rep_unit.external_benchmark_selection,
                    actual_benchmark_source=rep_unit.actual_benchmark_source,
                    fallback_reason=rep_unit.fallback_reason,
                    evaluated_metrics=[],
                    unevaluated_metrics=_dedupe_preserve_order(
                        [m for l in line_results for m in l.unevaluated_metrics]
                    ),
                    detection_method=rep_line.detection_method,
                    cohort_key=f"MULTI_LINE:{len(lines)}_LINES",
                    cohort_size=rep_line.cohort_size,
                    model_version=MODEL_VERSION,
                    features_evaluated=claim_features,
                    contributing_factors=[],
                    line_results=line_results,
                    puf_benchmark_comparison=rep_line.puf_benchmark_comparison,
                    limitations=limitations,
                    warnings=_dedupe_preserve_order(line_warnings + limitations),
                )

            # Aggregate evaluated lines (max severity & score across evaluated lines; distinct per-line results kept)
            worst_line = max(
                evaluated_lines,
                key=lambda l: (
                    _SEVERITY_RANK.get(l.severity, 0),
                    l.anomaly_score if l.anomaly_score is not None else -1.0,
                    -l.line_number,
                ),
            )
            worst_unit = units_by_line[worst_line.line_number]
            claim_is_anomaly = any(l.is_anomaly for l in evaluated_lines)
            claim_score = max(
                float(l.anomaly_score)
                for l in evaluated_lines
                if l.anomaly_score is not None
            )
            claim_severity = worst_line.severity

            rep_puf_line = next(
                (l for l in [worst_line, *evaluated_lines, *line_results] if l.puf_benchmark_comparison is not None),
                worst_line,
            )

            methodology = (
                f"Independent per-line evaluation across {len(lines)} service lines using line-level paid amounts "
                f"({len(evaluated_lines)}/{len(lines)} lines scored without double-counting claim header paid totals; "
                "claim-level severity and score reflect the highest anomaly signal across evaluated lines)."
            )

            return AnomalyDetectionResult(
                claim_id=claim_input.claim_id,
                is_anomaly=claim_is_anomaly,
                anomaly_score=round(claim_score, 4),
                severity=claim_severity,
                evaluation_status="EVALUATED",
                anomaly_decision="ANOMALY_DETECTED" if claim_is_anomaly else "NO_ANOMALY_DETECTED",
                not_evaluated_reason=None,
                evaluation_scope="LINE_LEVEL_AGGREGATION",
                line_attribution_status="LINE_LEVEL_PAID",
                methodology_summary=methodology,
                evaluated_line_count=len(evaluated_lines),
                total_line_count=len(lines),
                payment_data_available=True,
                internal_cohort_available=any(l.internal_cohort_available for l in evaluated_lines),
                internal_cohort_size=worst_line.internal_cohort_size,
                internal_payer_cohort_size=worst_unit.internal_payer_cohort_size,
                internal_service_code_cohort_size=worst_unit.internal_service_code_cohort_size,
                internal_cohort_min_threshold=MIN_COHORT_SIZE,
                internal_comparison_used=any(units_by_line[l.line_number].internal_comparison_used for l in evaluated_lines),
                external_benchmark_available=any(l.external_benchmark_available for l in evaluated_lines),
                external_benchmark_sample_count=rep_puf_line.external_benchmark_sample_count,
                external_benchmark_selection=units_by_line[rep_puf_line.line_number].external_benchmark_selection,
                actual_benchmark_source=worst_unit.actual_benchmark_source,
                fallback_reason=worst_unit.fallback_reason,
                evaluated_metrics=_dedupe_preserve_order(
                    [m for l in evaluated_lines for m in l.evaluated_metrics]
                ),
                unevaluated_metrics=_dedupe_preserve_order(
                    [m for l in line_results for m in l.unevaluated_metrics]
                ),
                detection_method=worst_line.detection_method,
                cohort_key=(
                    worst_line.cohort_key
                    if len({l.cohort_key for l in evaluated_lines}) == 1
                    else f"MULTI_LINE:{len(evaluated_lines)}/{len(lines)}_LINES"
                ),
                cohort_size=worst_line.cohort_size,
                model_version=MODEL_VERSION,
                features_evaluated=claim_features,
                contributing_factors=contributing_factors,
                line_results=line_results,
                puf_benchmark_comparison=rep_puf_line.puf_benchmark_comparison,
                limitations=limitations,
                warnings=_dedupe_preserve_order(line_warnings + limitations),
            )

        # Path 2: No line-level paid amounts exist, ONLY claim-level paid exists (e.g., header-only remittance)
        if claim_paid is not None:
            # First gather benchmark context per line with paid=None so NO line attributes/double-counts claim paid
            line_results = []
            units_by_line = {}
            raw_warnings: list[str] = []
            for line in lines:
                unit_bench = self._evaluate_single_unit(
                    db_session,
                    service_code=line.service_code,
                    payer_id=claim_input.payer_id,
                    place_of_service=line.place_of_service,
                    billed=float(line.billed_amount) if line.billed_amount is not None else None,
                    allowed=float(line.allowed_amount) if line.allowed_amount is not None else None,
                    paid=None,
                    currency=line.currency or claim_input.currency,
                    target_claim_id=claim_input.claim_id,
                )
                units_by_line[line.line_number] = unit_bench
                lres = self._build_line_result(
                    line,
                    unit_bench,
                    paid_source="CLAIM_HEADER_UNATTRIBUTABLE",
                    not_evaluated_reason_override=(
                        "Line-level paid amount unavailable; claim-level payment cannot be reliably "
                        "attributed to individual service lines."
                    ),
                )
                line_results.append(lres)
                raw_warnings.extend(
                    w for w in unit_bench.warnings if "paid amount is missing" not in w.lower()
                )

            cleaned_codes = [
                (l.service_code or "").strip()
                for l in lines
            ]
            non_empty_codes = {c for c in cleaned_codes if c}
            is_homogeneous_cpt = (
                len(non_empty_codes) == 1 and all(bool(c) for c in cleaned_codes)
            )

            # Subcase 2a: Homogeneous CPT -> documented claim-level per-unit normalization
            if is_homogeneous_cpt:
                shared_code = next(iter(non_empty_codes))
                pos_values = {
                    (l.place_of_service or "").strip()
                    for l in lines
                    if l.place_of_service and l.place_of_service.strip()
                }
                if len(pos_values) == 1 and all(
                    l.place_of_service and l.place_of_service.strip() == next(iter(pos_values))
                    for l in lines
                ):
                    shared_pos: str | None = next(iter(pos_values))
                    pos_limitation: str | None = None
                else:
                    shared_pos = None
                    pos_limitation = (
                        f"Place of Service differs or is partially missing across homogeneous CPT {shared_code} "
                        "lines; claim-level evaluation broadened to all POS settings."
                        if pos_values
                        else None
                    )

                all_have_valid_units = all(l.units is not None and l.units > 0 for l in lines)
                denom_dec = (
                    sum((l.units for l in lines if l.units is not None), Decimal("0"))
                    if all_have_valid_units
                    else Decimal(len(lines))
                )
                denom = float(denom_dec) if denom_dec > 0 else float(len(lines))
                unit_label = "reported units" if all_have_valid_units else "service lines"

                per_unit_paid = claim_paid / denom
                per_unit_billed = (claim_billed / denom) if claim_billed is not None else None
                per_unit_allowed = (claim_allowed / denom) if claim_allowed is not None else None

                claim_unit = self._evaluate_single_unit(
                    db_session,
                    service_code=shared_code,
                    payer_id=claim_input.payer_id,
                    place_of_service=shared_pos,
                    billed=per_unit_billed,
                    allowed=per_unit_allowed,
                    paid=per_unit_paid,
                    currency=claim_input.currency,
                    target_claim_id=claim_input.claim_id,
                )

                limitations = [
                    "Line-level attribution unavailable: only a claim-level paid total was supplied, "
                    "so individual lines remain NOT_EVALUATED to avoid fabricating line payments."
                ]
                if pos_limitation:
                    limitations.append(pos_limitation)

                if claim_unit.evaluation_status == "EVALUATED":
                    methodology = (
                        f"Claim-level homogeneous-CPT methodology: all {len(lines)} lines report CPT {shared_code}. "
                        f"Normalized claim paid (${claim_paid:.2f} / {denom:g} {unit_label} = ${per_unit_paid:.2f} per unit) "
                        "scored against single-service benchmarks without attributing or double-counting line payments."
                    )
                else:
                    methodology = (
                        f"Claim-level homogeneous-CPT benchmark lookup completed across {len(lines)} lines reporting CPT {shared_code}; "
                        f"payment anomaly scoring was not evaluated ({claim_unit.not_evaluated_reason or 'no usable scoring benchmark'})."
                    )

                return AnomalyDetectionResult(
                    claim_id=claim_input.claim_id,
                    is_anomaly=claim_unit.is_anomaly,
                    anomaly_score=claim_unit.anomaly_score,
                    severity=claim_unit.severity,
                    evaluation_status=claim_unit.evaluation_status,  # type: ignore[arg-type]
                    anomaly_decision=claim_unit.anomaly_decision,  # type: ignore[arg-type]
                    not_evaluated_reason=claim_unit.not_evaluated_reason,
                    evaluation_scope=(
                        "CLAIM_LEVEL_HOMOGENEOUS"
                        if claim_unit.evaluation_status == "EVALUATED"
                        else "NOT_EVALUATED"
                    ),
                    line_attribution_status="CLAIM_LEVEL_ONLY_HOMOGENEOUS",
                    methodology_summary=methodology,
                    evaluated_line_count=0,
                    total_line_count=len(lines),
                    payment_data_available=True,
                    internal_cohort_available=claim_unit.internal_cohort_available,
                    internal_cohort_size=claim_unit.internal_cohort_size,
                    internal_payer_cohort_size=claim_unit.internal_payer_cohort_size,
                    internal_service_code_cohort_size=claim_unit.internal_service_code_cohort_size,
                    internal_cohort_min_threshold=MIN_COHORT_SIZE,
                    internal_comparison_used=claim_unit.internal_comparison_used,
                    external_benchmark_available=claim_unit.external_benchmark_available,
                    external_benchmark_sample_count=claim_unit.external_benchmark_sample_count,
                    external_benchmark_selection=claim_unit.external_benchmark_selection,
                    actual_benchmark_source=claim_unit.actual_benchmark_source,
                    fallback_reason=claim_unit.fallback_reason,
                    evaluated_metrics=claim_unit.evaluated_metrics,
                    unevaluated_metrics=claim_unit.unevaluated_metrics,
                    detection_method=claim_unit.detection_method,
                    cohort_key=claim_unit.cohort_key,
                    cohort_size=claim_unit.cohort_size,
                    model_version=MODEL_VERSION,
                    features_evaluated={
                        **claim_features,
                        "normalized_per_unit_paid_amount": round(per_unit_paid, 4),
                    },
                    contributing_factors=claim_unit.contributing_factors,
                    line_results=line_results,
                    puf_benchmark_comparison=claim_unit.puf_benchmark_comparison,
                    limitations=limitations,
                    warnings=_dedupe_preserve_order(claim_unit.warnings + limitations),
                )

            # Subcase 2b: Heterogeneous CPTs + claim-only lump-sum paid -> Unattributable -> NOT_EVALUATED
            rep_line = next(
                (l for l in line_results if l.puf_benchmark_comparison is not None),
                line_results[0],
            )
            rep_unit = units_by_line[rep_line.line_number]
            cpt_summary = ", ".join(sorted(non_empty_codes)) if non_empty_codes else "unspecified CPTs"
            unattributable_reason = (
                f"Claim-level paid amount (${claim_paid:.2f}) cannot be reliably attributed across "
                f"heterogeneous service lines ({len(lines)} lines: {cpt_summary}) without line-level payment amounts"
            )
            limitations = [
                unattributable_reason,
                "All service lines retain NOT_EVALUATED status; line-0 CPT attribution is prohibited for multi-line claims.",
            ]
            return AnomalyDetectionResult(
                claim_id=claim_input.claim_id,
                is_anomaly=False,
                anomaly_score=None,
                severity="INSUFFICIENT_DATA",
                evaluation_status="NOT_EVALUATED",
                anomaly_decision="NOT_EVALUATED",
                not_evaluated_reason=unattributable_reason,
                evaluation_scope="UNATTRIBUTABLE_CLAIM_LEVEL",
                line_attribution_status="UNATTRIBUTABLE_MIXED_CLAIM_PAYMENT",
                methodology_summary=(
                    "Multi-line heterogeneous claim with claim-level paid total only: anomaly scoring withheld "
                    "to prevent arbitrary attribution to line 1; per-line external CMS PUF references retained."
                ),
                evaluated_line_count=0,
                total_line_count=len(lines),
                payment_data_available=True,
                internal_cohort_available=any(l.internal_cohort_available for l in line_results),
                internal_cohort_size=rep_line.internal_cohort_size,
                internal_payer_cohort_size=rep_unit.internal_payer_cohort_size,
                internal_service_code_cohort_size=rep_unit.internal_service_code_cohort_size,
                internal_cohort_min_threshold=MIN_COHORT_SIZE,
                internal_comparison_used=False,
                external_benchmark_available=any(l.external_benchmark_available for l in line_results),
                external_benchmark_sample_count=rep_line.external_benchmark_sample_count,
                external_benchmark_selection=rep_unit.external_benchmark_selection,
                actual_benchmark_source="NONE",
                fallback_reason=rep_unit.fallback_reason,
                evaluated_metrics=[],
                unevaluated_metrics=["line_level_paid_amounts_required_for_heterogeneous_lines"],
                detection_method=rep_line.detection_method,
                cohort_key=f"MULTI_LINE_HETEROGENEOUS:{len(lines)}_LINES",
                cohort_size=rep_line.cohort_size,
                model_version=MODEL_VERSION,
                features_evaluated=claim_features,
                contributing_factors=[],
                line_results=line_results,
                puf_benchmark_comparison=rep_line.puf_benchmark_comparison,
                limitations=limitations,
                warnings=_dedupe_preserve_order(raw_warnings + limitations),
            )

        # Path 3: Multi-line claim with NO paid data anywhere (claim or line)
        line_results = []
        units_by_line = {}
        raw_warnings = []
        for line in lines:
            unit_bench = self._evaluate_single_unit(
                db_session,
                service_code=line.service_code,
                payer_id=claim_input.payer_id,
                place_of_service=line.place_of_service,
                billed=float(line.billed_amount) if line.billed_amount is not None else None,
                allowed=float(line.allowed_amount) if line.allowed_amount is not None else None,
                paid=None,
                currency=line.currency or claim_input.currency,
                target_claim_id=claim_input.claim_id,
            )
            units_by_line[line.line_number] = unit_bench
            line_results.append(self._build_line_result(line, unit_bench, paid_source="MISSING"))
            raw_warnings.extend(unit_bench.warnings)

        rep_line = next(
            (l for l in line_results if l.puf_benchmark_comparison is not None),
            line_results[0],
        )
        rep_unit = units_by_line[rep_line.line_number]
        return AnomalyDetectionResult(
            claim_id=claim_input.claim_id,
            is_anomaly=False,
            anomaly_score=None,
            severity="INSUFFICIENT_DATA",
            evaluation_status="NOT_EVALUATED",
            anomaly_decision="NOT_EVALUATED",
            not_evaluated_reason="Missing paid amount",
            evaluation_scope="NOT_EVALUATED",
            line_attribution_status="NO_PAYMENT_DATA",
            methodology_summary=(
                f"Multi-line claim ({len(lines)} lines) lacks both line-level and claim-level paid amounts; "
                "external benchmarks resolved per line without anomaly scoring."
            ),
            evaluated_line_count=0,
            total_line_count=len(lines),
            payment_data_available=False,
            internal_cohort_available=any(l.internal_cohort_available for l in line_results),
            internal_cohort_size=rep_line.internal_cohort_size,
            internal_payer_cohort_size=rep_unit.internal_payer_cohort_size,
            internal_service_code_cohort_size=rep_unit.internal_service_code_cohort_size,
            internal_cohort_min_threshold=MIN_COHORT_SIZE,
            internal_comparison_used=False,
            external_benchmark_available=any(l.external_benchmark_available for l in line_results),
            external_benchmark_sample_count=rep_line.external_benchmark_sample_count,
            external_benchmark_selection=rep_unit.external_benchmark_selection,
            actual_benchmark_source="NONE",
            fallback_reason=rep_unit.fallback_reason,
            evaluated_metrics=[],
            unevaluated_metrics=["paid_amount", "paid_to_billed_ratio", "paid_to_allowed_ratio"],
            detection_method=rep_line.detection_method,
            cohort_key=rep_line.cohort_key if len({l.cohort_key for l in line_results}) == 1 else f"MULTI_LINE:{len(lines)}_LINES",
            cohort_size=rep_line.cohort_size,
            model_version=MODEL_VERSION,
            features_evaluated=claim_features,
            contributing_factors=[],
            line_results=line_results,
            puf_benchmark_comparison=rep_line.puf_benchmark_comparison,
            limitations=[],
            warnings=_dedupe_preserve_order(raw_warnings),
        )

    def _build_line_result(
        self,
        line: AnomalyLineInput,
        unit: _UnitEvalOutcome,
        *,
        paid_source: LinePaidDataSource,
        not_evaluated_reason_override: str | None = None,
    ) -> LineAnomalyResult:
        is_unattributable = not_evaluated_reason_override is not None
        return LineAnomalyResult(
            line_number=line.line_number,
            service_code=line.service_code.strip() if line.service_code else None,
            place_of_service=line.place_of_service.strip() if line.place_of_service else None,
            billed_amount=float(line.billed_amount) if line.billed_amount is not None else None,
            allowed_amount=float(line.allowed_amount) if line.allowed_amount is not None else None,
            paid_amount=float(line.paid_amount) if line.paid_amount is not None else None,
            paid_data_source=paid_source,
            is_anomaly=False if is_unattributable else unit.is_anomaly,
            anomaly_score=None if is_unattributable else unit.anomaly_score,
            severity="INSUFFICIENT_DATA" if is_unattributable else unit.severity,
            evaluation_status="NOT_EVALUATED" if is_unattributable else unit.evaluation_status,  # type: ignore[arg-type]
            anomaly_decision="NOT_EVALUATED" if is_unattributable else unit.anomaly_decision,  # type: ignore[arg-type]
            not_evaluated_reason=not_evaluated_reason_override or unit.not_evaluated_reason,
            internal_cohort_available=unit.internal_cohort_available,
            internal_cohort_size=unit.internal_cohort_size,
            external_benchmark_available=unit.external_benchmark_available,
            external_benchmark_sample_count=unit.external_benchmark_sample_count,
            detection_method=unit.detection_method,
            cohort_key=unit.cohort_key,
            cohort_size=unit.cohort_size,
            evaluated_metrics=[] if is_unattributable else unit.evaluated_metrics,
            unevaluated_metrics=unit.unevaluated_metrics,
            contributing_factors=[] if is_unattributable else unit.contributing_factors,
            puf_benchmark_comparison=unit.puf_benchmark_comparison,
            warnings=unit.warnings,
            metric_baselines=unit.metric_baselines,
            cohort_reproducibility=unit.cohort_reproducibility,
        )

    def _evaluate_single_unit(
        self,
        db_session: Session,
        *,
        service_code: str | None,
        payer_id: str | None,
        place_of_service: str | None,
        billed: float | None,
        allowed: float | None,
        paid: float | None,
        currency: str | None,
        target_claim_id: str,
    ) -> _UnitEvalOutcome:
        warnings: list[str] = []

        ratio_billed = (paid / billed) if (paid is not None and billed is not None and billed > 0) else None
        ratio_allowed = (paid / allowed) if (paid is not None and allowed is not None and allowed > 0) else None
        contractual_red = (
            ((billed - allowed) / billed)
            if (billed is not None and allowed is not None and billed > 0)
            else None
        )

        features_evaluated = {
            "billed_amount": billed,
            "allowed_amount": allowed,
            "paid_amount": paid,
            "paid_to_billed_ratio": round(ratio_billed, 4) if ratio_billed is not None else None,
            "paid_to_allowed_ratio": round(ratio_allowed, 4) if ratio_allowed is not None else None,
            "contractual_reduction_ratio": round(contractual_red, 4) if contractual_red is not None else None,
        }

        if paid is not None and paid < 0:
            reason = (
                "Signed negative payment evidence was retained but not anomaly-scored; "
                "the amount sign does not establish a reversal or recoupment."
            )
            return _UnitEvalOutcome(
                is_anomaly=False,
                anomaly_score=None,
                severity="INSUFFICIENT_DATA",
                evaluation_status="NOT_EVALUATED",
                anomaly_decision="NOT_EVALUATED",
                not_evaluated_reason=reason,
                payment_data_available=True,
                internal_cohort_available=False,
                internal_cohort_size=0,
                internal_payer_cohort_size=0,
                internal_service_code_cohort_size=0,
                internal_comparison_used=False,
                external_benchmark_available=False,
                external_benchmark_sample_count=0,
                external_benchmark_selection=None,
                actual_benchmark_source="NONE",
                fallback_reason=reason,
                evaluated_metrics=[],
                unevaluated_metrics=[
                    "paid_amount",
                    "paid_to_billed_ratio",
                    "paid_to_allowed_ratio",
                ],
                detection_method="INSUFFICIENT_DATA",
                cohort_key="SIGNED_NEGATIVE_PAYMENT",
                cohort_size=0,
                features_evaluated=features_evaluated,
                contributing_factors=[],
                puf_benchmark_comparison=None,
                warnings=[reason],
                cohort_reproducibility={
                    "selection_method": "NOT_EVALUATED_NEGATIVE_PAYMENT",
                    "cohort_type": "NONE",
                    "selection_criteria": {
                        "payer_id_sha256": hashlib.sha256(payer_id.strip().encode("utf-8")).hexdigest() if payer_id and payer_id.strip() else None,
                        "service_code": service_code.strip() if service_code and service_code.strip() else None,
                        "pos_scope": place_of_service.strip() if place_of_service and place_of_service.strip() else "ALL_POS",
                        "currency": currency.upper() if currency else None,
                    },
                    "currency": currency.upper() if currency else None,
                    "observation_unit": "NONE",
                    "unique_peer_claim_count": None,
                    "matching_service_line_count": None,
                    "target_claim_excluded": None,
                    "metric_valid_observation_counts": {},
                    "cohort_fingerprint": None,
                    "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
                    "eligibility_rules_version": COHORT_ELIGIBILITY_RULES_VERSION,
                    "peer_financial_evidence_source": "CANONICAL_DISPUTE_LINE_ITEM",
                    "cohort_selection_timestamp": datetime.now(timezone.utc).isoformat(),
                    "fallback_reason": reason,
                    "attempted_cohorts": [],
                },
            )

        clean_svc = service_code.strip() if service_code and service_code.strip() else None
        clean_payer = payer_id.strip() if payer_id and payer_id.strip() else None
        clean_pos = place_of_service.strip() if place_of_service and place_of_service.strip() else None

        cohort_data: list[dict[str, float]] = []
        detection_method: DetectionMethod = "INSUFFICIENT_DATA"
        cohort_key = "UNKNOWN"
        internal_cohort_available = False
        internal_cohort_size = 0
        internal_payer_cohort_size = 0
        internal_service_code_cohort_size = 0
        internal_comparison_used = False
        external_benchmark_available = False
        external_benchmark_sample_count = 0
        external_benchmark_selection: str | None = None
        actual_benchmark_source: BenchmarkSourceType = "NONE"
        puf_comparison: dict[str, Any] | None = None
        puf_pos_fallback_note: str | None = None
        puf_non_scoring_note: str | None = None
        metric_baselines: dict[str, dict[str, Any]] = {}
        payer_cohort: list[dict[str, Any]] = []
        svc_cohort: list[dict[str, Any]] = []
        payer_cohort_attempted = False
        service_cohort_attempted = False
        cohort_selection_timestamp = datetime.now(timezone.utc).isoformat()
        if not currency:
            warnings.append("CURRENCY_UNAVAILABLE: internal MAD comparison was skipped because payment currency is missing.")

        # Tier 1: Payer x Service Code
        if clean_payer and clean_svc and currency:
            payer_cohort_attempted = True
            payer_cohort = self._fetch_payer_cohort(
                db_session, clean_payer, clean_svc, target_claim_id, currency
            )
            internal_payer_cohort_size = len(payer_cohort)
            internal_cohort_size = internal_payer_cohort_size
            if len(payer_cohort) >= MIN_COHORT_SIZE:
                cohort_data = payer_cohort
                internal_cohort_available = True
                internal_comparison_used = True
                actual_benchmark_source = "INTERNAL_PAYER_COHORT"
                detection_method = "ROBUST_MAD_PAYER"
                cohort_key = f"PAYER:{clean_payer}|CPT:{clean_svc}"

        # Tier 2: Service Code (and optional POS)
        if detection_method == "INSUFFICIENT_DATA" and clean_svc and currency:
            service_cohort_attempted = True
            svc_cohort = self._fetch_service_code_cohort(
                db_session, clean_svc, clean_pos, target_claim_id, currency
            )
            internal_service_code_cohort_size = len(svc_cohort)
            internal_cohort_size = internal_service_code_cohort_size
            if len(svc_cohort) >= MIN_COHORT_SIZE:
                cohort_data = svc_cohort
                internal_cohort_available = True
                internal_comparison_used = True
                actual_benchmark_source = "INTERNAL_SERVICE_CODE_COHORT"
                detection_method = "ROBUST_MAD_SERVICE_CODE"
                cohort_key = f"CPT:{clean_svc}|POS:{clean_pos or 'ALL'}"
                if any(row.get("pos_fallback_applied") for row in cohort_data):
                    note = f"POS_TO_ALL_FALLBACK: POS-specific procedure cohort was below {MIN_COHORT_SIZE} unique claims; all POS values were included."
                    warnings.append(note)
                    puf_pos_fallback_note = note

        # Tier 3: CMS PUF Benchmark Reference / Fallback
        if detection_method == "INSUFFICIENT_DATA" and clean_svc:
            if not currency:
                puf_non_scoring_note = "Payment currency is unavailable; currency comparability cannot be established."
            puf_bench = self.puf_service.get_benchmark(db_session, clean_svc, clean_pos)
            if puf_bench is not None:
                puf_comparison = puf_bench
                supports_dollar = puf_bench.get("supports_dollar_payment_scoring", True)
                valid_init = int(puf_bench.get("valid_initial_paid_count") or 0)
                eff_n = int(puf_bench.get("effective_sample_size", valid_init) or 0)
                dataset_type = str(puf_bench.get("dataset_type", "QPA_OFFERS"))
                pos_scope = str(puf_bench.get("actual_pos_scope") or puf_bench.get("place_of_service") or "ALL")
                external_benchmark_selection = f"{dataset_type} (POS: {pos_scope})"

                puf_currency = str(puf_bench.get("currency") or "")
                currency_compatible = bool(currency and puf_currency and currency.upper() == puf_currency.upper())
                if supports_dollar and valid_init > 0 and currency_compatible:
                    detection_method = "CMS_PUF_BENCHMARK"
                    actual_benchmark_source = "EXTERNAL_CMS_PUF"
                    pos_used = puf_bench.get("place_of_service")
                    cohort_key = (
                        f"CMS_PUF:{clean_svc}|POS:{pos_used}"
                        if pos_used
                        else f"CMS_PUF:{clean_svc}"
                    )
                    external_benchmark_available = True
                    external_benchmark_sample_count = valid_init
                    if puf_bench.get("fallback_reason"):
                        puf_pos_fallback_note = str(puf_bench["fallback_reason"])
                    if puf_bench.get("is_low_sample") and puf_bench.get("reliability_explanation"):
                        warnings.append(str(puf_bench["reliability_explanation"]))
                elif not supports_dollar and eff_n > 0:
                    external_benchmark_available = True
                    external_benchmark_sample_count = eff_n
                    cohort_key = f"CMS_PUF:{dataset_type}:{clean_svc}"
                    puf_non_scoring_note = (
                        f"Selected CMS PUF dataset ({dataset_type}) reports ratio/outcome metrics "
                        "rather than dollar initial payments and cannot directly score dollar payment deviation."
                    )
                else:
                    puf_non_scoring_note = (
                        f"CMS PUF dataset ({dataset_type}) was not eligible for scoring: currency mismatch/unavailable or valid initial payments absent."
                    )
            else:
                puf_non_scoring_note = (
                    f"No empirical CMS PUF external reference records found for service code {clean_svc}."
                )

        cohort_selection_timestamp = datetime.now(timezone.utc).isoformat()
        cohort_reproducibility = _make_cohort_reproducibility(
            detection_method=detection_method,
            payer_id=clean_payer,
            service_code=clean_svc,
            pos=clean_pos,
            currency=currency,
            cohort_data=cohort_data,
            payer_candidate=payer_cohort,
            service_candidate=svc_cohort,
            payer_candidate_attempted=payer_cohort_attempted,
            service_candidate_attempted=service_cohort_attempted,
            puf_comparison=puf_comparison,
            selected_at=cohort_selection_timestamp,
        )

        # Build coherent, non-contradictory cohort/fallback explanation based on final evaluation state
        if paid is None:
            if internal_cohort_available:
                fallback_reason = (
                    f"Internal cohort ({internal_cohort_size} claims) is available for context, "
                    "but no scoring benchmark was applied because paid amount was unavailable."
                )
                warnings.append(fallback_reason)
            elif external_benchmark_available:
                fallback_reason = (
                    "Internal payer-specific and procedure-specific cohorts were below the minimum comparison threshold. "
                    "External CMS PUF reference data was retrieved for informational context. "
                    "No scoring benchmark was applied because payment evaluation could not be performed."
                )
                warnings.append(fallback_reason)
            else:
                fallback_reason = (
                    "Internal payer-specific and procedure-specific cohorts were below the minimum comparison threshold, "
                    "and no usable external CMS PUF reference matched. "
                    "No scoring benchmark was applied because payment evaluation could not be performed."
                )
                warnings.append(fallback_reason)
            if puf_pos_fallback_note:
                warnings.append(puf_pos_fallback_note)
            if puf_non_scoring_note and external_benchmark_available:
                warnings.append(puf_non_scoring_note)
            warnings.append(
                "Payment deviation not evaluated: paid amount is missing, so an anomaly score cannot be calculated."
            )
            unevaluated = ["paid_amount", "paid_to_billed_ratio", "paid_to_allowed_ratio"]
            if external_benchmark_available:
                unevaluated.append("puf_initial_paid_deviation")
            return _UnitEvalOutcome(
                is_anomaly=False,
                anomaly_score=None,
                severity="INSUFFICIENT_DATA",
                evaluation_status="NOT_EVALUATED",
                anomaly_decision="NOT_EVALUATED",
                not_evaluated_reason="Missing paid amount",
                payment_data_available=False,
                internal_cohort_available=internal_cohort_available,
                internal_cohort_size=internal_cohort_size,
                internal_payer_cohort_size=internal_payer_cohort_size,
                internal_service_code_cohort_size=internal_service_code_cohort_size,
                internal_comparison_used=False,
                external_benchmark_available=external_benchmark_available,
                external_benchmark_sample_count=external_benchmark_sample_count,
                external_benchmark_selection=external_benchmark_selection,
                actual_benchmark_source="NONE",
                fallback_reason=fallback_reason,
                evaluated_metrics=[],
                unevaluated_metrics=unevaluated,
                detection_method=detection_method,
                cohort_key=cohort_key,
                cohort_size=internal_cohort_size if internal_cohort_available else external_benchmark_sample_count,
                features_evaluated=features_evaluated,
                contributing_factors=[],
                puf_benchmark_comparison=puf_comparison,
                warnings=warnings,
                cohort_reproducibility={**cohort_reproducibility, "fallback_reason": fallback_reason},
            )

        # Insufficient benchmark data (paid is present, no usable scoring benchmark)
        if detection_method == "INSUFFICIENT_DATA":
            if clean_payer:
                cohort_gap = (
                    f"Internal payer cohort ({internal_payer_cohort_size}) and procedure cohort "
                    f"({internal_service_code_cohort_size}) were below the minimum statistical reliability threshold ({MIN_COHORT_SIZE})."
                )
            else:
                cohort_gap = (
                    f"Internal procedure cohort ({internal_service_code_cohort_size}) was below the "
                    f"minimum statistical reliability threshold ({MIN_COHORT_SIZE})."
                )
            if puf_non_scoring_note:
                fallback_reason = f"{cohort_gap} {puf_non_scoring_note} No scoring benchmark was applied."
                warnings.append(puf_non_scoring_note)
            else:
                fallback_reason = f"{cohort_gap} No scoring benchmark was applied."
            if puf_comparison is not None and not puf_comparison.get("supports_dollar_payment_scoring", True):
                reason = (
                    f"Selected CMS PUF dataset ({puf_comparison.get('dataset_type')}) provides "
                    "ratio/outcome metrics rather than dollar initial payment disclosures"
                )
            else:
                reason = "Insufficient internal cohort and no usable dollar CMS PUF benchmark available"
            warnings.append(fallback_reason)
            warnings.append(
                "Claim payment could not be assessed: insufficient local cohort sample size and no empirical CMS PUF external reference available."
            )
            return _UnitEvalOutcome(
                is_anomaly=False,
                anomaly_score=None,
                severity="INSUFFICIENT_DATA",
                evaluation_status="NOT_EVALUATED",
                anomaly_decision="NOT_EVALUATED",
                not_evaluated_reason=reason,
                payment_data_available=True,
                internal_cohort_available=False,
                internal_cohort_size=internal_cohort_size,
                internal_payer_cohort_size=internal_payer_cohort_size,
                internal_service_code_cohort_size=internal_service_code_cohort_size,
                internal_comparison_used=False,
                external_benchmark_available=external_benchmark_available,
                external_benchmark_sample_count=external_benchmark_sample_count,
                external_benchmark_selection=external_benchmark_selection,
                actual_benchmark_source="NONE",
                fallback_reason=fallback_reason,
                evaluated_metrics=[],
                unevaluated_metrics=["paid_amount", "paid_to_billed_ratio", "paid_to_allowed_ratio"],
                detection_method="INSUFFICIENT_DATA",
                cohort_key=cohort_key,
                cohort_size=external_benchmark_sample_count,
                features_evaluated=features_evaluated,
                contributing_factors=[],
                puf_benchmark_comparison=puf_comparison,
                warnings=warnings,
                cohort_reproducibility={**cohort_reproducibility, "fallback_reason": fallback_reason},
            )

        # Scoring benchmark was selected & will be evaluated (paid is present)
        if detection_method == "ROBUST_MAD_SERVICE_CODE":
            fallback_parts: list[str] = []
            if clean_payer:
                fallback_parts.append(
                    f"Internal payer cohort sample size ({internal_payer_cohort_size}) was below statistical reliability threshold ({MIN_COHORT_SIZE}); "
                    f"fell back to internal procedure cohort ({internal_service_code_cohort_size} claims)."
                )
            if puf_pos_fallback_note:
                fallback_parts.append(puf_pos_fallback_note)
            fallback_reason = " ".join(fallback_parts) or None
            if clean_payer and fallback_parts:
                warnings.append(fallback_parts[0])
        elif detection_method == "CMS_PUF_BENCHMARK":
            if clean_payer:
                msg = (
                    f"Internal payer cohort ({internal_payer_cohort_size}) and procedure cohort ({internal_service_code_cohort_size}) "
                    f"were below statistical reliability threshold ({MIN_COHORT_SIZE}); selected and applied CMS PUF external reference benchmark."
                )
            else:
                msg = (
                    f"Internal procedure cohort ({internal_service_code_cohort_size}) was below statistical reliability threshold ({MIN_COHORT_SIZE}); "
                    "selected and applied CMS PUF external reference benchmark."
                )
            fallback_reason = f"{msg} | {puf_pos_fallback_note}" if puf_pos_fallback_note else msg
            warnings.append(msg)
            if puf_pos_fallback_note:
                warnings.append(puf_pos_fallback_note)
        else:
            fallback_reason = None

        # Anomaly Evaluation using MAD or External PUF Reference
        raw_factors: list[AnomalyContributingFactor] = []
        max_primary_z = 0.0
        evaluated_metrics: list[str] = []
        unevaluated_metrics: list[str] = []

        if detection_method in ("ROBUST_MAD_PAYER", "ROBUST_MAD_SERVICE_CODE") and cohort_data:
            feature_metrics = [
                ("paid_amount", paid, "PAYMENT_LEVEL"),
                ("paid_to_billed_ratio", ratio_billed, "PAYMENT_LEVEL"),
                ("paid_to_allowed_ratio", ratio_allowed, "PAYMENT_LEVEL"),
                ("contractual_reduction_ratio", contractual_red, "CONTRACTUAL_DISCOUNT"),
            ]

            for feat_name, obs_val, group_name in feature_metrics:
                metric_rows = [d for d in cohort_data if d.get(feat_name) is not None]
                cohort_vals = [d[feat_name] for d in metric_rows]
                baseline_record: dict[str, Any] = {
                    "observed_value": obs_val,
                    "baseline_median": None,
                    "raw_mad": None,
                    "applied_scale": None,
                    "scale_floor": None,
                    "modified_z_score": None,
                    "decision_threshold": LOW_ANOMALY_Z,
                    "is_anomaly": None,
                    "decision": "NOT_EVALUATED",
                    "cohort_type": detection_method,
                    "valid_claim_count": len(metric_rows),
                    "valid_service_line_count": sum(
                        int(d.get("metric_line_counts", {}).get(feat_name, 0))
                        for d in metric_rows
                    ),
                    "currency": currency,
                    "cohort_fingerprint": cohort_reproducibility.get("cohort_fingerprint"),
                    "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
                }
                if obs_val is None:
                    metric_baselines[feat_name] = baseline_record
                    unevaluated_metrics.append(feat_name)
                    continue
                if len(cohort_vals) < MIN_COHORT_SIZE:
                    metric_baselines[feat_name] = baseline_record
                    unevaluated_metrics.append(feat_name)
                    continue

                evaluated_metrics.append(feat_name)
                median_val = statistics.median(cohort_vals)
                deviations = [abs(v - median_val) for v in cohort_vals]
                mad = statistics.median(deviations)

                scale, is_zero_mad = _get_feature_dispersion_scale(feat_name, median_val, mad)

                diff = obs_val - median_val
                mod_z = 0.0 if abs(diff) < 1e-4 else (0.6745 * diff / scale)
                abs_z = abs(mod_z)
                max_primary_z = max(max_primary_z, abs_z)
                baseline_record.update({
                    "baseline_median": median_val,
                    "raw_mad": mad,
                    "applied_scale": scale,
                    "scale_floor": max(5.0, abs(median_val) * 0.05) if "amount" in feat_name else 0.02,
                    "modified_z_score": mod_z,
                    "is_anomaly": abs_z >= LOW_ANOMALY_Z,
                    "decision": "ANOMALY" if abs_z >= LOW_ANOMALY_Z else "NO_ANOMALY",
                })
                metric_baselines[feat_name] = baseline_record

                direction = "NORMAL"
                if mod_z > LOW_ANOMALY_Z:
                    direction = "ABOVE_EXPECTED"
                elif mod_z < -LOW_ANOMALY_Z:
                    direction = "BELOW_EXPECTED"

                if abs_z > LOW_ANOMALY_Z:
                    explanation_note = (
                        f"{feat_name} ({obs_val:.4f}) deviates from cohort median "
                        f"({median_val:.4f}) with modified Z-score of {mod_z:+.2f}."
                    )
                    if is_zero_mad:
                        explanation_note += (
                            f" (Evaluated using minimum feature tolerance floor of {scale:.4f} due to zero cohort dispersion)."
                        )

                    raw_factors.append(
                        AnomalyContributingFactor(
                            feature_name=feat_name,
                            observed_value=round(obs_val, 4),
                            baseline_median=round(median_val, 4),
                            baseline_dispersion=round(scale, 4),
                            deviation_metric="modified_z_score",
                            deviation_value=round(mod_z, 2),
                            direction=direction,
                            explanation=explanation_note,
                            factor_group=group_name,
                            is_primary_indicator=True,
                            correlated_with=None,
                        )
                    )

        elif detection_method == "CMS_PUF_BENCHMARK" and puf_comparison is not None:
            puf_median_paid = puf_comparison.get("initial_paid_median")
            unevaluated_metrics.extend([
                "paid_to_billed_ratio (requires internal cohort)",
                "paid_to_allowed_ratio (requires internal cohort)",
                "contractual_reduction_ratio (requires internal cohort)",
            ])

            if puf_median_paid is None or puf_median_paid <= 0:
                warnings.append(
                    "CMS PUF benchmark lacked a positive initial paid median; payment deviation could not be scored."
                )
                return _UnitEvalOutcome(
                    is_anomaly=False,
                    anomaly_score=None,
                    severity="INSUFFICIENT_DATA",
                    evaluation_status="NOT_EVALUATED",
                    anomaly_decision="NOT_EVALUATED",
                    not_evaluated_reason="CMS PUF benchmark initial paid median unavailable or non-positive",
                    payment_data_available=True,
                    internal_cohort_available=False,
                    internal_cohort_size=internal_cohort_size,
                    external_benchmark_available=True,
                    external_benchmark_sample_count=external_benchmark_sample_count,
                    evaluated_metrics=[],
                    unevaluated_metrics=["puf_initial_paid_deviation", *unevaluated_metrics],
                    detection_method="CMS_PUF_BENCHMARK",
                    cohort_key=cohort_key,
                    cohort_size=external_benchmark_sample_count,
                    features_evaluated=features_evaluated,
                    contributing_factors=[],
                    puf_benchmark_comparison=puf_comparison,
                    warnings=warnings,
                    cohort_reproducibility={**cohort_reproducibility, "fallback_reason": fallback_reason},
                )

            evaluated_metrics.append("paid_amount (vs CMS PUF initial paid median)")
            paid_ratio_to_bench = paid / puf_median_paid
            puf_is_anomaly = paid_ratio_to_bench < 0.65 or paid_ratio_to_bench > 2.5
            metric_baselines["paid_amount"] = {
                "observed_value": paid,
                "baseline_median": puf_median_paid,
                "raw_mad": None,
                "applied_scale": round(puf_median_paid * 0.25, 2),
                "modified_z_score": None,
                "decision_threshold": {"below_ratio": 0.65, "above_ratio": 2.5},
                "is_anomaly": puf_is_anomaly,
                "decision": "ANOMALY" if puf_is_anomaly else "NO_ANOMALY",
                "cohort_type": "CMS_PUF_BENCHMARK",
                "valid_claim_count": int(puf_comparison.get("valid_initial_paid_count") or 0),
                "valid_service_line_count": None,
                "currency": puf_comparison.get("currency"),
                "cohort_fingerprint": cohort_reproducibility.get("cohort_fingerprint"),
                "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
                "scoring_metric": "paid_to_puf_median_ratio",
                "observed_to_median_ratio": paid_ratio_to_bench,
            }
            if paid_ratio_to_bench < 0.40:
                max_primary_z = 3.8
                raw_factors.append(
                    AnomalyContributingFactor(
                        feature_name="paid_amount",
                        observed_value=round(paid, 2),
                        baseline_median=round(puf_median_paid, 2),
                        baseline_dispersion=round(puf_median_paid * 0.25, 2),
                        deviation_metric="ratio_to_puf_initial_paid",
                        deviation_value=round(paid_ratio_to_bench, 2),
                        direction="BELOW_EXPECTED",
                        explanation=(
                            f"Paid amount (${paid:.2f}) is severely below CMS PUF external reference "
                            f"median initial payment (${puf_median_paid:.2f}, {paid_ratio_to_bench*100:.1f}% of reference)."
                        ),
                        factor_group="CMS_PUF_REFERENCE",
                        is_primary_indicator=True,
                        correlated_with=None,
                    )
                )
            elif paid_ratio_to_bench < 0.65:
                max_primary_z = 2.6
                raw_factors.append(
                    AnomalyContributingFactor(
                        feature_name="paid_amount",
                        observed_value=round(paid, 2),
                        baseline_median=round(puf_median_paid, 2),
                        baseline_dispersion=round(puf_median_paid * 0.25, 2),
                        deviation_metric="ratio_to_puf_initial_paid",
                        deviation_value=round(paid_ratio_to_bench, 2),
                        direction="BELOW_EXPECTED",
                        explanation=(
                            f"Paid amount (${paid:.2f}) is moderately below CMS PUF external reference "
                            f"median initial payment (${puf_median_paid:.2f}, {paid_ratio_to_bench*100:.1f}% of reference)."
                        ),
                        factor_group="CMS_PUF_REFERENCE",
                        is_primary_indicator=True,
                        correlated_with=None,
                    )
                )
            elif paid_ratio_to_bench > 2.5:
                max_primary_z = 3.2
                raw_factors.append(
                    AnomalyContributingFactor(
                        feature_name="paid_amount",
                        observed_value=round(paid, 2),
                        baseline_median=round(puf_median_paid, 2),
                        baseline_dispersion=round(puf_median_paid * 0.25, 2),
                        deviation_metric="ratio_to_puf_initial_paid",
                        deviation_value=round(paid_ratio_to_bench, 2),
                        direction="ABOVE_EXPECTED",
                        explanation=(
                            f"Paid amount (${paid:.2f}) is significantly higher than CMS PUF external reference "
                            f"median initial payment (${puf_median_paid:.2f})."
                        ),
                        factor_group="CMS_PUF_REFERENCE",
                        is_primary_indicator=True,
                        correlated_with=None,
                    )
                )

        if detection_method in ("ROBUST_MAD_PAYER", "ROBUST_MAD_SERVICE_CODE") and not evaluated_metrics:
            reason = "No feature met the minimum valid unique-claim sample size for scoring."
            warnings.append(reason)
            return _UnitEvalOutcome(
                is_anomaly=False, anomaly_score=None, severity="INSUFFICIENT_DATA",
                evaluation_status="NOT_EVALUATED", anomaly_decision="NOT_EVALUATED",
                not_evaluated_reason=reason, payment_data_available=True,
                internal_cohort_available=internal_cohort_available,
                internal_cohort_size=internal_cohort_size,
                internal_payer_cohort_size=internal_payer_cohort_size,
                internal_service_code_cohort_size=internal_service_code_cohort_size,
                internal_comparison_used=False,
                external_benchmark_available=external_benchmark_available,
                external_benchmark_sample_count=external_benchmark_sample_count,
                external_benchmark_selection=external_benchmark_selection,
                actual_benchmark_source=actual_benchmark_source,
                fallback_reason=fallback_reason, evaluated_metrics=[],
                unevaluated_metrics=_dedupe_preserve_order(unevaluated_metrics),
                detection_method=detection_method, cohort_key=cohort_key,
                cohort_size=internal_cohort_size, features_evaluated=features_evaluated,
                contributing_factors=[], puf_benchmark_comparison=puf_comparison,
                warnings=warnings, metric_baselines=metric_baselines,
                cohort_reproducibility={**cohort_reproducibility, "fallback_reason": fallback_reason},
            )

        # Deduplicate and Group Correlated Factors
        final_factors: list[AnomalyContributingFactor] = []
        has_primary_paid = any(
            f.feature_name == "paid_amount" and f.factor_group == "PAYMENT_LEVEL"
            for f in raw_factors
        )

        for factor in raw_factors:
            if factor.factor_group == "PAYMENT_LEVEL":
                if factor.feature_name == "paid_amount":
                    factor_copy = factor.model_copy(update={"is_primary_indicator": True, "correlated_with": None})
                    final_factors.append(factor_copy)
                    if abs(factor.deviation_value) > max_primary_z:
                        max_primary_z = abs(factor.deviation_value)
                elif has_primary_paid:
                    factor_copy = factor.model_copy(update={"is_primary_indicator": False, "correlated_with": "paid_amount"})
                    final_factors.append(factor_copy)
                else:
                    factor_copy = factor.model_copy(update={"is_primary_indicator": True, "correlated_with": None})
                    final_factors.append(factor_copy)
                    if abs(factor.deviation_value) > max_primary_z:
                        max_primary_z = abs(factor.deviation_value)
            else:
                final_factors.append(factor)
                if abs(factor.deviation_value) > max_primary_z:
                    max_primary_z = abs(factor.deviation_value)

        score = min(1.0, max_primary_z / 4.5) if max_primary_z > 0 else 0.0
        is_anomaly = max_primary_z >= LOW_ANOMALY_Z

        severity: AnomalySeverity = "NORMAL"
        if max_primary_z >= HIGH_ANOMALY_Z:
            severity = "HIGH"
        elif max_primary_z >= MEDIUM_ANOMALY_Z:
            severity = "MEDIUM"
        elif max_primary_z >= LOW_ANOMALY_Z:
            severity = "LOW"

        return _UnitEvalOutcome(
            is_anomaly=is_anomaly,
            anomaly_score=round(score, 4),
            severity=severity,
            evaluation_status="EVALUATED",
            anomaly_decision="ANOMALY_DETECTED" if is_anomaly else "NO_ANOMALY_DETECTED",
            not_evaluated_reason=None,
            payment_data_available=True,
            internal_cohort_available=internal_cohort_available,
            internal_cohort_size=internal_cohort_size,
            internal_payer_cohort_size=internal_payer_cohort_size,
            internal_service_code_cohort_size=internal_service_code_cohort_size,
            internal_comparison_used=internal_comparison_used,
            external_benchmark_available=external_benchmark_available,
            external_benchmark_sample_count=external_benchmark_sample_count,
            external_benchmark_selection=external_benchmark_selection,
            actual_benchmark_source=actual_benchmark_source,
            fallback_reason=fallback_reason,
            evaluated_metrics=evaluated_metrics,
            unevaluated_metrics=unevaluated_metrics,
            detection_method=detection_method,
            cohort_key=cohort_key,
            cohort_size=internal_cohort_size if internal_cohort_available else external_benchmark_sample_count,
            features_evaluated=features_evaluated,
            contributing_factors=final_factors,
            puf_benchmark_comparison=puf_comparison,
            warnings=warnings,
            metric_baselines=metric_baselines,
            service_line_count=sum(int(item.get("service_line_count", 1)) for item in cohort_data),
            cohort_reproducibility={
                **cohort_reproducibility,
                "fallback_reason": fallback_reason,
                "metric_valid_observation_counts": {
                    key: int(value.get("valid_claim_count", 0))
                    for key, value in metric_baselines.items()
                },
            },
        )

    def _fetch_payer_cohort(
        self, db_session: Session, payer_id: str, service_code: str,
        target_claim_id: str, currency: str,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT
                c.dispute_claim_id::text,
                l.currency,
                l.billed_amount,
                l.allowed_amount,
                l.paid_amount,
                l.place_of_service
            FROM dispute_line_item l
            JOIN dispute_claim c ON l.dispute_claim_id = c.dispute_claim_id
            JOIN dispute_case dc ON c.dispute_id = dc.dispute_id
            WHERE dc.opposing_organization_id::text = :payer_id
              AND l.service_code = :code
              AND c.dispute_claim_id::text <> :target_claim_id
              AND UPPER(l.currency) = UPPER(:currency)
              AND l.billed_amount IS NOT NULL
              AND l.billed_amount > 0
        """
        rows = db_session.execute(text(sql), {
            "payer_id": payer_id, "code": service_code,
            "target_claim_id": target_claim_id, "currency": currency,
        }).fetchall()
        return self._format_cohort_rows(
            rows, currency=currency, target_claim_id=target_claim_id
        )

    def _fetch_service_code_cohort(
        self, db_session: Session, service_code: str, pos: str | None,
        target_claim_id: str, currency: str,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT
                l.dispute_claim_id::text,
                l.currency,
                l.billed_amount,
                l.allowed_amount,
                l.paid_amount,
                l.place_of_service
            FROM dispute_line_item l
            WHERE l.service_code = :code
              AND l.dispute_claim_id::text <> :target_claim_id
              AND UPPER(l.currency) = UPPER(:currency)
              AND l.billed_amount IS NOT NULL
              AND l.billed_amount > 0
        """
        params: dict[str, Any] = {
            "code": service_code, "target_claim_id": target_claim_id,
            "currency": currency,
        }
        if pos:
            sql += " AND l.place_of_service = :pos"
            params["pos"] = pos

        rows = db_session.execute(text(sql), params).fetchall()
        formatted = self._format_cohort_rows(
            rows, currency=currency, target_claim_id=target_claim_id
        )

        if len(formatted) < MIN_COHORT_SIZE and pos:
            fallback_sql = """
                SELECT
                    l.dispute_claim_id::text,
                    l.currency,
                    l.billed_amount,
                    l.allowed_amount,
                    l.paid_amount,
                    l.place_of_service
                FROM dispute_line_item l
                WHERE l.service_code = :code
                  AND l.dispute_claim_id::text <> :target_claim_id
                  AND UPPER(l.currency) = UPPER(:currency)
                  AND l.billed_amount IS NOT NULL
                  AND l.billed_amount > 0
            """
            rows = db_session.execute(text(fallback_sql), {
                "code": service_code, "target_claim_id": target_claim_id,
                "currency": currency,
            }).fetchall()
            formatted = self._format_cohort_rows(
                rows, currency=currency, target_claim_id=target_claim_id
            )
            for item in formatted:
                item["pos_fallback_applied"] = True
        return formatted

    def _format_cohort_rows(
        self, rows: list[Any], *, currency: str, target_claim_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Build one peer observation per claim; unavailable feature values stay null."""
        by_claim: dict[str, list[dict[str, float | None]]] = defaultdict(list)
        evidence_by_claim: dict[str, list[dict[str, str | None]]] = defaultdict(list)
        for index, row in enumerate(rows):
            if len(row) >= 6:
                claim_id, row_currency, billed_raw, allowed_raw, paid_raw, row_pos = row[:6]
                if str(row_currency or "").upper() != currency.upper():
                    continue
            elif len(row) >= 5:
                claim_id, row_currency, billed_raw, allowed_raw, paid_raw = row[:5]
                row_pos = None
                if str(row_currency or "").upper() != currency.upper():
                    continue
            else:  # Keep existing DB-free tuple fixtures compatible.
                claim_id = f"fixture-row-{index}"
                billed_raw, allowed_raw, paid_raw = row[:3]
                row_currency = currency
                row_pos = None
            claim_key = str(claim_id)
            if target_claim_id is not None and claim_key == str(target_claim_id):
                continue
            billed = float(billed_raw) if billed_raw is not None and float(billed_raw) > 0 else None
            allowed = float(allowed_raw) if allowed_raw is not None else None
            paid = float(paid_raw) if paid_raw is not None else None
            by_claim[claim_key].append({
                "billed_amount": billed,
                "allowed_amount": allowed,
                "paid_amount": paid,
                "paid_to_billed_ratio": paid / billed if paid is not None and billed else None,
                "paid_to_allowed_ratio": paid / allowed if paid is not None and allowed and allowed > 0 else None,
                "contractual_reduction_ratio": (billed - allowed) / billed if billed and allowed is not None else None,
            })
            evidence_by_claim[claim_key].append({
                "currency": str(row_currency or "").upper(),
                "place_of_service": str(row_pos).strip() if row_pos is not None else None,
                "billed_amount": str(billed_raw) if billed_raw is not None else None,
                "allowed_amount": str(allowed_raw) if allowed_raw is not None else None,
                "paid_amount": str(paid_raw) if paid_raw is not None else None,
            })

        result: list[dict[str, Any]] = []
        for claim_id, line_values in by_claim.items():
            observation: dict[str, Any] = {
                "claim_id": claim_id,
                "service_line_count": len(line_values),
                "_fingerprint_evidence": evidence_by_claim[claim_id],
            }
            for metric in (
                "billed_amount", "allowed_amount", "paid_amount",
                "paid_to_billed_ratio", "paid_to_allowed_ratio", "contractual_reduction_ratio",
            ):
                valid = [row[metric] for row in line_values if row[metric] is not None]
                observation[metric] = statistics.median(valid) if valid else None
                observation.setdefault("metric_line_counts", {})[metric] = len(valid)
            result.append(observation)
        return result
