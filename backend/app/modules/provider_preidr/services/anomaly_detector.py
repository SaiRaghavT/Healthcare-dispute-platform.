import statistics
from decimal import Decimal
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyContributingFactor,
    AnomalyDetectionResult,
    AnomalyInput,
    AnomalySeverity,
    DetectionMethod,
)
from backend.app.modules.provider_preidr.services.puf_benchmark_service import PUFBenchmarkService

MODEL_VERSION = "a02-mad-v1.1"
MIN_COHORT_SIZE = 15
HIGH_ANOMALY_Z = 3.5
MEDIUM_ANOMALY_Z = 2.5
LOW_ANOMALY_Z = 2.0


def _get_feature_dispersion_scale(
    feature_name: str,
    median_val: float,
    mad: float,
) -> tuple[float, bool]:
    """
    Computes statistically robust dispersion scale with feature-specific floors.

    When cohort MAD is zero (e.g., constant fee schedule or identical seed records),
    an arbitrary epsilon like 1e-4 produces massive false Z-scores on trivial 1-cent differences.
    Instead, we apply feature-specific tolerance floors:
      - Monetary amounts: max($5.00, 5% of cohort median)
      - Ratios: 0.02 (2 percentage points)
    Returns: (scale, is_zero_mad_fallback)
    """
    is_monetary = "amount" in feature_name
    if is_monetary:
        min_floor = max(5.00, abs(median_val) * 0.05)
    else:
        min_floor = 0.02

    if mad > min_floor:
        return mad, False
    return min_floor, True


class PaymentAnomalyDetector:
    """
    ML-D1-02 Payment Anomaly Detector.

    Uses a deterministic, statistically robust Median Absolute Deviation (MAD) baseline
    with Modified Z-Scores across hierarchical cohorts:
      1. Primary: Payer x Service Code (when N >= 15)
      2. Secondary: Service Code x Place of Service (when N >= 15)
      3. Tertiary Fallback: CMS Federal IDR PUF Benchmark (External Reference Indicator)
    """

    def __init__(self, puf_service: PUFBenchmarkService | None = None):
        self.puf_service = puf_service or PUFBenchmarkService()

    def detect_anomaly(
        self,
        db_session: Session,
        claim_input: AnomalyInput,
    ) -> AnomalyDetectionResult:
        warnings: list[str] = []

        # 1. Feature Extraction from input
        billed = float(claim_input.billed_amount) if claim_input.billed_amount is not None else None
        allowed = float(claim_input.allowed_amount) if claim_input.allowed_amount is not None else None
        paid = float(claim_input.paid_amount) if claim_input.paid_amount is not None else None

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

        # 2. Cohort Resolution Hierarchy
        service_code = claim_input.service_code.strip() if claim_input.service_code else None
        payer_id = claim_input.payer_id.strip() if claim_input.payer_id else None
        pos = claim_input.place_of_service.strip() if claim_input.place_of_service else None

        cohort_data: list[dict[str, float]] = []
        detection_method: DetectionMethod = "INSUFFICIENT_DATA"
        cohort_key = "UNKNOWN"

        # Tier 1: Payer x Service Code
        if payer_id and service_code:
            cohort_data = self._fetch_payer_cohort(db_session, payer_id, service_code)
            if len(cohort_data) >= MIN_COHORT_SIZE:
                detection_method = "ROBUST_MAD_PAYER"
                cohort_key = f"PAYER:{payer_id}|CPT:{service_code}"
            else:
                warnings.append(
                    f"Payer cohort sample size ({len(cohort_data)}) is below statistical reliability threshold ({MIN_COHORT_SIZE}); falling back."
                )

        # Tier 2: Service Code (and optional POS)
        if detection_method == "INSUFFICIENT_DATA" and service_code:
            cohort_data = self._fetch_service_code_cohort(db_session, service_code, pos)
            if len(cohort_data) >= MIN_COHORT_SIZE:
                detection_method = "ROBUST_MAD_SERVICE_CODE"
                cohort_key = f"CPT:{service_code}|POS:{pos or 'ALL'}"
            else:
                warnings.append(
                    f"Service code cohort sample size ({len(cohort_data)}) is below threshold ({MIN_COHORT_SIZE}); attempting CMS PUF external reference."
                )

        # 3. Anomaly Evaluation using MAD or PUF Fallback
        raw_factors: list[AnomalyContributingFactor] = []
        puf_comparison: dict[str, Any] | None = None
        max_primary_z = 0.0

        if detection_method in ("ROBUST_MAD_PAYER", "ROBUST_MAD_SERVICE_CODE") and cohort_data:
            # Evaluate ratios and amounts using Robust MAD
            feature_metrics = [
                ("paid_amount", paid, "PAYMENT_LEVEL"),
                ("paid_to_billed_ratio", ratio_billed, "PAYMENT_LEVEL"),
                ("paid_to_allowed_ratio", ratio_allowed, "PAYMENT_LEVEL"),
                ("contractual_reduction_ratio", contractual_red, "CONTRACTUAL_DISCOUNT"),
            ]

            for feat_name, obs_val, group_name in feature_metrics:
                if obs_val is None:
                    continue
                cohort_vals = [d[feat_name] for d in cohort_data if d.get(feat_name) is not None]
                if len(cohort_vals) < 5:
                    continue

                median_val = statistics.median(cohort_vals)
                deviations = [abs(v - median_val) for v in cohort_vals]
                mad = statistics.median(deviations)

                # Feature-specific dispersion scale
                scale, is_zero_mad = _get_feature_dispersion_scale(feat_name, median_val, mad)

                diff = obs_val - median_val
                if abs(diff) < 1e-4:
                    mod_z = 0.0
                else:
                    mod_z = 0.6745 * diff / scale

                abs_z = abs(mod_z)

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

        # Tier 3: CMS PUF Benchmark Fallback
        if detection_method == "INSUFFICIENT_DATA" and service_code:
            puf_bench = self.puf_service.get_benchmark(db_session, service_code, pos)
            if puf_bench and puf_bench.get("valid_initial_paid_count", 0) > 0:
                detection_method = "CMS_PUF_BENCHMARK"
                cohort_key = f"CMS_PUF:{service_code}"
                puf_comparison = puf_bench

                puf_median_paid = puf_bench.get("initial_paid_median")

                if paid is not None and puf_median_paid is not None and puf_median_paid > 0:
                    paid_ratio_to_bench = paid / puf_median_paid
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
            else:
                warnings.append(
                    f"No empirical CMS PUF external reference records found for service code {service_code}."
                )

        # 4. Handle Insufficient Data explicitly - NEVER report as NORMAL
        if detection_method == "INSUFFICIENT_DATA":
            warnings.append(
                "Claim payment could not be assessed: insufficient local cohort sample size and no empirical CMS PUF external reference available."
            )
            return AnomalyDetectionResult(
                claim_id=claim_input.claim_id,
                is_anomaly=False,
                anomaly_score=0.0,
                severity="INSUFFICIENT_DATA",
                detection_method="INSUFFICIENT_DATA",
                cohort_key=cohort_key,
                cohort_size=0,
                model_version=MODEL_VERSION,
                features_evaluated=features_evaluated,
                contributing_factors=[],
                puf_benchmark_comparison=None,
                warnings=warnings,
            )

        # 5. Deduplicate and Group Correlated Factors
        # Paid amount is the primary indicator of payment level;
        # paid_to_billed_ratio and paid_to_allowed_ratio are correlated indicators.
        final_factors: list[AnomalyContributingFactor] = []
        has_primary_paid = any(f.feature_name == "paid_amount" and f.factor_group == "PAYMENT_LEVEL" for f in raw_factors)

        for factor in raw_factors:
            if factor.factor_group == "PAYMENT_LEVEL":
                if factor.feature_name == "paid_amount":
                    factor_copy = factor.model_copy(update={"is_primary_indicator": True, "correlated_with": None})
                    final_factors.append(factor_copy)
                    if abs(factor.deviation_value) > max_primary_z:
                        max_primary_z = abs(factor.deviation_value)
                elif has_primary_paid:
                    # Mark ratios as correlated with paid_amount
                    factor_copy = factor.model_copy(update={"is_primary_indicator": False, "correlated_with": "paid_amount"})
                    final_factors.append(factor_copy)
                else:
                    # If paid_amount wasn't available/flagged, first ratio becomes primary
                    factor_copy = factor.model_copy(update={"is_primary_indicator": True, "correlated_with": None})
                    final_factors.append(factor_copy)
                    if abs(factor.deviation_value) > max_primary_z:
                        max_primary_z = abs(factor.deviation_value)
            else:
                # Contractual discount or PUF reference
                final_factors.append(factor)
                if abs(factor.deviation_value) > max_primary_z:
                    max_primary_z = abs(factor.deviation_value)

        # 6. Severity & Normalization Score based on Primary Signals
        score = min(1.0, max_primary_z / 4.5) if max_primary_z > 0 else 0.0
        is_anomaly = max_primary_z >= LOW_ANOMALY_Z

        severity: AnomalySeverity = "NORMAL"
        if max_primary_z >= HIGH_ANOMALY_Z:
            severity = "HIGH"
        elif max_primary_z >= MEDIUM_ANOMALY_Z:
            severity = "MEDIUM"
        elif max_primary_z >= LOW_ANOMALY_Z:
            severity = "LOW"

        return AnomalyDetectionResult(
            claim_id=claim_input.claim_id,
            is_anomaly=is_anomaly,
            anomaly_score=round(score, 4),
            severity=severity,
            detection_method=detection_method,
            cohort_key=cohort_key,
            cohort_size=len(cohort_data) if cohort_data else (puf_comparison.get("valid_initial_paid_count", 0) if puf_comparison else 0),
            model_version=MODEL_VERSION,
            features_evaluated=features_evaluated,
            contributing_factors=final_factors,
            puf_benchmark_comparison=puf_comparison,
            warnings=warnings,
        )

    def _fetch_payer_cohort(
        self, db_session: Session, payer_id: str, service_code: str
    ) -> list[dict[str, float]]:
        sql = """
            SELECT 
                l.billed_amount,
                l.allowed_amount,
                l.paid_amount
            FROM dispute_line_item l
            JOIN dispute_claim c ON l.dispute_claim_id = c.dispute_claim_id
            JOIN dispute_case dc ON c.dispute_id = dc.dispute_id
            WHERE dc.opposing_organization_id::text = :payer_id
              AND l.service_code = :code
              AND l.billed_amount IS NOT NULL
              AND l.billed_amount > 0
        """
        rows = db_session.execute(text(sql), {"payer_id": payer_id, "code": service_code}).fetchall()
        return self._format_cohort_rows(rows)

    def _fetch_service_code_cohort(
        self, db_session: Session, service_code: str, pos: str | None
    ) -> list[dict[str, float]]:
        sql = """
            SELECT 
                l.billed_amount,
                l.allowed_amount,
                l.paid_amount
            FROM dispute_line_item l
            WHERE l.service_code = :code
              AND l.billed_amount IS NOT NULL
              AND l.billed_amount > 0
        """
        params: dict[str, Any] = {"code": service_code}
        if pos:
            sql += " AND l.place_of_service = :pos"
            params["pos"] = pos

        rows = db_session.execute(text(sql), params).fetchall()

        # If POS filter resulted in fewer than 15, fall back to service code alone
        if len(rows) < MIN_COHORT_SIZE and pos:
            fallback_sql = """
                SELECT 
                    l.billed_amount,
                    l.allowed_amount,
                    l.paid_amount
                FROM dispute_line_item l
                WHERE l.service_code = :code
                  AND l.billed_amount IS NOT NULL
                  AND l.billed_amount > 0
            """
            rows = db_session.execute(text(fallback_sql), {"code": service_code}).fetchall()

        return self._format_cohort_rows(rows)

    def _format_cohort_rows(self, rows: list[Any]) -> list[dict[str, float]]:
        data = []
        for r in rows:
            billed = float(r[0]) if r[0] is not None else None
            allowed = float(r[1]) if r[1] is not None else None
            paid = float(r[2]) if r[2] is not None else None

            if billed and billed > 0:
                row_dict = {
                    "billed_amount": billed,
                    "allowed_amount": allowed if allowed is not None else 0.0,
                    "paid_amount": paid if paid is not None else 0.0,
                    "paid_to_billed_ratio": (paid / billed) if paid is not None else 0.0,
                    "paid_to_allowed_ratio": (paid / allowed) if (paid is not None and allowed and allowed > 0) else 0.0,
                    "contractual_reduction_ratio": ((billed - allowed) / billed) if allowed is not None else 0.0,
                }
                data.append(row_dict)
        return data
