"""Reproducible, offline-only benchmark for experimental A02 payment scoring."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import argparse
import json
import random
import statistics
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import (
    LOW_ANOMALY_Z,
    _get_feature_dispersion_scale,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.payment_anomaly_ml import (
    FEATURE_NAMES,
    PaymentTrainingRecord,
    _record_features,
    extract_payment_features,
    train_payment_anomaly_model,
)

BENCHMARK_VERSION = "a02-payment-anomaly-benchmark-v1"
BENCHMARK_SEED = 20261112
MODEL_SEEDS = (42, 43, 44)
RULE_PAID_TO_ALLOWED_MAX = Decimal("0.05")
_COHORT = "PAYER:SYNTHETIC|CPT:99285|POS:23"
_TRAIN_START = date(2025, 1, 1)
_HOLDOUT_START = date(2027, 1, 1)


@dataclass(frozen=True)
class _Scenario:
    record: PaymentTrainingRecord
    category: str
    expected_anomaly: bool


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def _scenario_record(
    *,
    record_id: str,
    adjudication_date: date,
    billed: Decimal,
    allowed_ratio: Decimal,
    paid_to_allowed_ratio: Decimal,
) -> PaymentTrainingRecord:
    allowed = _money(billed * allowed_ratio)
    paid = _money(allowed * paid_to_allowed_ratio)
    return PaymentTrainingRecord(
        record_id=record_id,
        adjudication_date=adjudication_date,
        scope="CLAIM",
        currency="USD",
        cohort_key=_COHORT,
        evidence_status="COMPLETE",
        currency_consistent=True,
        attribution_status="CLAIM_LEVEL_COMPLETE",
        correction_lineage_validated=True,
        is_active_leaf=True,
        billed_amount=billed,
        allowed_amount=allowed,
        paid_amount=paid,
    )


def _training_scenarios(seed: int) -> list[PaymentTrainingRecord]:
    rng = random.Random(seed)
    payment_profiles = (
        ("typical", (Decimal("0.85"), Decimal("0.95"), Decimal("1.00"))),
        ("partial", (Decimal("0.25"), Decimal("0.50"), Decimal("0.75"))),
        ("legitimate_low", (Decimal("0.05"), Decimal("0.08"), Decimal("0.15"))),
    )
    billed_values = tuple(
        Decimal(value) for value in ("100", "250", "1000", "5000", "20000")
    )
    allowed_ratios = tuple(
        Decimal(value) for value in ("0.40", "0.60", "0.80", "0.95")
    )
    records: list[PaymentTrainingRecord] = []
    for index in range(400):
        _, payment_ratios = rng.choice(payment_profiles)
        records.append(
            _scenario_record(
                record_id=f"train-{index:04d}",
                adjudication_date=_TRAIN_START + timedelta(days=index),
                billed=rng.choice(billed_values),
                allowed_ratio=rng.choice(allowed_ratios),
                paid_to_allowed_ratio=rng.choice(payment_ratios),
            )
        )
    return records


def _holdout_scenarios(seed: int) -> list[_Scenario]:
    rng = random.Random(seed + 1)
    billed_values = tuple(
        Decimal(value) for value in ("100", "250", "1000", "5000", "20000")
    )
    cases: list[_Scenario] = []
    normal_categories = {
        "typical_payment": (Decimal("0.60"), Decimal("0.95"), False),
        "legitimate_partial_payment": (Decimal("0.80"), Decimal("0.50"), False),
        "legitimate_low_payment": (Decimal("0.70"), Decimal("0.08"), False),
        "different_claim_size": (Decimal("0.60"), Decimal("0.90"), False),
        "high_billed_to_allowed_reduction": (Decimal("0.10"), Decimal("0.80"), False),
    }
    anomaly_categories = {
        "severe_underpayment": (Decimal("0.80"), Decimal("0.02"), True),
        "unusually_low_paid_to_allowed": (Decimal("0.65"), Decimal("0.08"), True),
        "unusually_low_paid_to_billed": (Decimal("0.40"), Decimal("0.15"), True),
        "unexpected_zero_payment": (Decimal("0.75"), Decimal("0.00"), True),
        "extreme_billed_to_allowed_reduction": (Decimal("0.05"), Decimal("0.80"), True),
        "unusual_high_payment_ratio": (Decimal("0.70"), Decimal("1.60"), True),
    }
    for category, (allowed_ratio, paid_ratio, label) in (
        *normal_categories.items(),
        *anomaly_categories.items(),
    ):
        for index in range(8):
            # Billed size and ratio patterns vary independently of the labels.
            billed = rng.choice(billed_values)
            cases.append(
                _Scenario(
                    record=_scenario_record(
                        record_id=f"holdout-{category}-{index:02d}",
                        adjudication_date=_HOLDOUT_START
                        + timedelta(days=len(cases)),
                        billed=billed,
                        allowed_ratio=allowed_ratio,
                        paid_to_allowed_ratio=paid_ratio,
                    ),
                    category=category,
                    expected_anomaly=label,
                )
            )
    return cases


def _feature_vector(record: PaymentTrainingRecord) -> tuple[float, ...]:
    return _record_features(record)


def _mad_score(
    reference_records: Sequence[PaymentTrainingRecord],
    record: PaymentTrainingRecord,
) -> float:
    reference = [
        (*_feature_vector(item), float(item.paid_amount))
        for item in reference_records
    ]
    observed = (*_feature_vector(record), float(record.paid_amount))
    feature_names = (*FEATURE_NAMES, "paid_amount")
    max_modified_z = 0.0
    for index, name in enumerate(feature_names):
        values = [row[index] for row in reference]
        median = statistics.median(values)
        mad = statistics.median(abs(value - median) for value in values)
        scale, _ = _get_feature_dispersion_scale(name, median, mad)
        modified_z = 0.6745 * (observed[index] - median) / scale
        max_modified_z = max(max_modified_z, abs(modified_z))
    return max_modified_z


def _binary_metrics(
    expected: Sequence[bool],
    predicted: Sequence[bool],
) -> dict[str, float | int]:
    tp = sum(actual and prediction for actual, prediction in zip(expected, predicted))
    fp = sum(not actual and prediction for actual, prediction in zip(expected, predicted))
    fn = sum(actual and not prediction for actual, prediction in zip(expected, predicted))
    tn = sum(not actual and not prediction for actual, prediction in zip(expected, predicted))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "true_negative": tn,
        "precision": precision,
        "recall": recall,
        "f1": (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        ),
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0.0,
        "normal_detection_rate": fp / (fp + tn) if fp + tn else 0.0,
    }


def _category_detection_rates(
    cases: Sequence[_Scenario],
    predicted: Sequence[bool],
) -> dict[str, dict[str, float | int]]:
    result: dict[str, dict[str, float | int]] = {}
    for category in sorted({case.category for case in cases}):
        indices = [i for i, case in enumerate(cases) if case.category == category]
        detected = sum(predicted[index] for index in indices)
        result[category] = {
            "detected": detected,
            "count": len(indices),
            "detection_rate": detected / len(indices),
        }
    return result


def _distribution(values: Sequence[float]) -> dict[str, float]:
    return {
        "minimum": float(min(values)),
        "median": float(statistics.median(values)),
        "maximum": float(max(values)),
    }


def _ineligible_scenarios(
    reference: PaymentTrainingRecord,
) -> dict[str, dict[str, str | None]]:
    base = {
        "billed_amount": reference.billed_amount,
        "allowed_amount": reference.allowed_amount,
        "paid_amount": reference.paid_amount,
        "currency": reference.currency,
        "scope": reference.scope,
        "cohort_key": reference.cohort_key,
        "evidence_status": "COMPLETE",
        "currency_consistent": True,
        "attribution_status": "CLAIM_LEVEL_COMPLETE",
        "correction_lineage_validated": True,
        "is_active_leaf": True,
    }
    cases = {
        "missing_payment": {"paid_amount": None},
        "currency_mismatch": {"currency_consistent": False},
        "ambiguous_attribution": {"attribution_status": "AMBIGUOUS"},
        "incomplete_evidence": {"evidence_status": "INCOMPLETE"},
        "unsupported_negative_payment": {"paid_amount": Decimal("-10.00")},
    }
    result: dict[str, dict[str, str | None]] = {}
    for category, overrides in cases.items():
        extraction = extract_payment_features(**(base | overrides))
        result[category] = {
            "eligible": str(extraction.features is not None).lower(),
            "reason": extraction.reason,
        }
    return result


def evaluate_synthetic_payment_benchmark(
    *,
    seed: int = BENCHMARK_SEED,
    model_seeds: Sequence[int] = MODEL_SEEDS,
) -> dict[str, Any]:
    """Evaluate unsupervised scores and a fixed rule without label leakage."""
    if not model_seeds:
        raise ValueError("At least one deterministic model seed is required.")

    training = _training_scenarios(seed)
    cases = _holdout_scenarios(seed)
    eligible_cases = cases
    expected = [case.expected_anomaly for case in eligible_cases]
    feature_rows = [_feature_vector(case.record) for case in eligible_cases]
    model_runs: dict[str, Any] = {}
    primary_raw_scores: list[float] = []
    primary_training_scores: tuple[float, ...] = ()

    for model_seed in model_seeds:
        model, training_report = train_payment_anomaly_model(
            training,
            dataset_kind="SYNTHETIC",
            dataset_provenance=f"{BENCHMARK_VERSION}:seed={seed}",
            random_seed=model_seed,
        )
        raw_scores = [
            float(model.estimator.score_samples([list(row)])[0])
            for row in feature_rows
        ]
        predictions = [score < model.manifest.training_score_threshold for score in raw_scores]
        model_runs[str(model_seed)] = {
            "metrics": _binary_metrics(expected, predictions),
            "detection_rate_by_category": _category_detection_rates(
                eligible_cases, predictions
            ),
            "raw_score_distribution": _distribution(raw_scores),
            "fit_score_distribution": _distribution(model.training_scores),
            "threshold": model.manifest.training_score_threshold,
            "threshold_quantile": model.manifest.contamination,
            "threshold_source": "5th percentile of in-sample fit scores",
            "unsupervised_training_report": {
                "training_count": training_report["training_count"],
                "holdout_count": training_report["holdout_count"],
                "train_end_date": training_report["train_end_date"],
                "holdout_start_date": training_report["holdout_start_date"],
            },
        }
        if model_seed == model_seeds[0]:
            primary_raw_scores = raw_scores
            primary_training_scores = model.training_scores

    # All baselines use the same fit portion selected by the chronological split.
    first_report = model_runs[str(model_seeds[0])]["unsupervised_training_report"]
    fit_records = [
        record
        for record in training
        if record.adjudication_date.isoformat() <= first_report["train_end_date"]
    ]
    mad_scores = [_mad_score(fit_records, case.record) for case in eligible_cases]
    mad_predictions = [score > LOW_ANOMALY_Z for score in mad_scores]

    rule_scores = [
        float(
            case.record.paid_amount == 0
            or case.record.paid_amount / case.record.allowed_amount
            <= RULE_PAID_TO_ALLOWED_MAX
        )
        for case in eligible_cases
    ]
    rule_predictions = [bool(score) for score in rule_scores]

    thresholds = (0.01, 0.05, 0.10, 0.20)
    threshold_sensitivity = []
    for quantile in thresholds:
        cutoff = float(np.quantile(primary_training_scores, quantile))
        threshold_predictions = [score < cutoff for score in primary_raw_scores]
        threshold_sensitivity.append(
            {
                "training_score_quantile": quantile,
                "raw_score_threshold": cutoff,
                "metrics": _binary_metrics(expected, threshold_predictions),
                "detection_rate_by_category": _category_detection_rates(
                    eligible_cases, threshold_predictions
                ),
            }
        )

    mad_threshold_sensitivity = []
    for threshold in (1.5, LOW_ANOMALY_Z, 2.5, 3.0):
        predictions = [score > threshold for score in mad_scores]
        mad_threshold_sensitivity.append(
            {
                "modified_z_threshold": threshold,
                "metrics": _binary_metrics(expected, predictions),
            }
        )

    rule_threshold_sensitivity = []
    for threshold in (Decimal("0.02"), RULE_PAID_TO_ALLOWED_MAX, Decimal("0.10")):
        predictions = [
            case.record.paid_amount == 0
            or case.record.paid_amount / case.record.allowed_amount <= threshold
            for case in eligible_cases
        ]
        rule_threshold_sensitivity.append(
            {
                "paid_to_allowed_max": str(threshold),
                "metrics": _binary_metrics(expected, predictions),
            }
        )

    category_counts: dict[str, int] = {}
    for case in cases:
        category_counts[case.category] = category_counts.get(case.category, 0) + 1

    normal_eligible = [case for case in cases if not case.expected_anomaly]
    normal_indices = [
        index for index, case in enumerate(cases) if not case.expected_anomaly
    ]
    anomaly_indices = [
        index for index, case in enumerate(cases) if case.expected_anomaly
    ]
    mean_metric_names = (
        "precision",
        "recall",
        "f1",
        "false_positive_rate",
    )
    mean_metrics = {
        name: statistics.mean(
            run["metrics"][name] for run in model_runs.values()
        )
        for name in mean_metric_names
    }
    normal_fp_by_method = {
        "isolation_forest_by_seed": {
            seed_key: run["metrics"]["false_positive_rate"]
            for seed_key, run in model_runs.items()
        },
        "mad": sum(mad_predictions[index] for index in normal_indices)
        / len(normal_indices),
        "deterministic_rule": sum(rule_predictions[index] for index in normal_indices)
        / len(normal_indices),
    }

    return {
        "benchmark_version": BENCHMARK_VERSION,
        "benchmark_seed": seed,
        "labels_used_for": "evaluation only; not included in records, features, fitting, or threshold selection",
        "training": {
            "scenario_count": len(training),
            "scenario_labels": "none; generated from normal-only synthetic profiles",
            "date_range": [
                min(record.adjudication_date for record in training).isoformat(),
                max(record.adjudication_date for record in training).isoformat(),
            ],
        },
        "holdout": {
            "eligible_scenario_count": len(cases),
            "scenario_counts": category_counts,
            "date_range": [
                min(case.record.adjudication_date for case in cases).isoformat(),
                max(case.record.adjudication_date for case in cases).isoformat(),
            ],
            "normal_case_count": len(normal_eligible),
            "anomaly_case_count": sum(expected),
            "ineligible_scenarios": _ineligible_scenarios(training[0]),
        },
        "approaches": {
            "isolation_forest": {
                "thresholding": (
                    "Fit on the earlier 80% of unlabeled training records; "
                    "the existing implementation flags raw scores below the "
                    "5th percentile of in-sample fit scores."
                ),
                "seeds": model_runs,
                "threshold_sensitivity": threshold_sensitivity,
                "primary_seed_score_distribution": _distribution(primary_raw_scores),
                "score_distribution_by_label": {
                    "normal": _distribution(
                        [primary_raw_scores[index] for index in normal_indices]
                    ),
                    "anomaly": _distribution(
                        [primary_raw_scores[index] for index in anomaly_indices]
                    ),
                },
                "mean_metrics_across_seeds": mean_metrics,
            },
            "a02_mad": {
                "threshold": LOW_ANOMALY_Z,
                "threshold_basis": "existing A02 strict modified-Z threshold using the shared fit records",
                "metrics": _binary_metrics(expected, mad_predictions),
                "detection_rate_by_category": _category_detection_rates(
                    eligible_cases, mad_predictions
                ),
                "score_distribution": _distribution(mad_scores),
                "score_distribution_by_label": {
                    "normal": _distribution(
                        [mad_scores[index] for index in normal_indices]
                    ),
                    "anomaly": _distribution(
                        [mad_scores[index] for index in anomaly_indices]
                    ),
                },
                "threshold_sensitivity": mad_threshold_sensitivity,
            },
            "deterministic_severe_payment_rule": {
                "rule": (
                    "complete eligible evidence and (paid == 0 or "
                    "paid / allowed <= 0.05)"
                ),
                "threshold_basis": (
                    "fixed before evaluation as a synthetic benchmark rule; "
                    "not an A02 contract or payer policy"
                ),
                "metrics": _binary_metrics(expected, rule_predictions),
                "detection_rate_by_category": _category_detection_rates(
                    eligible_cases, rule_predictions
                ),
                "score_distribution": _distribution(rule_scores),
                "score_distribution_by_label": {
                    "normal": _distribution(
                        [rule_scores[index] for index in normal_indices]
                    ),
                    "anomaly": _distribution(
                        [rule_scores[index] for index in anomaly_indices]
                    ),
                },
                "threshold_sensitivity": rule_threshold_sensitivity,
            },
        },
        "normal_false_positive_rates": normal_fp_by_method,
        "limitations": [
            "Synthetic labels describe benchmark construction only, not payment correctness or real-world underpayment.",
            "Legitimate low payments overlap feature values labeled anomalous in other scenarios.",
            "CAS and PLB values are intentionally absent from model features and are not allocated or reinterpreted.",
            "The model has no ground-truth, calibration, or production approval evidence.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the offline-only synthetic A02 payment anomaly benchmark."
    )
    parser.add_argument("--seed", type=int, default=BENCHMARK_SEED)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate_synthetic_payment_benchmark(seed=args.seed)
    rendered = json.dumps(report, sort_keys=True, indent=2)
    if args.output is not None:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
