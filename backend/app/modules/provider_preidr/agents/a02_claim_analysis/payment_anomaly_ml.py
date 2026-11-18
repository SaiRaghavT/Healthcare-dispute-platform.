"""Versioned, evidence-gated unsupervised A02 payment anomaly modeling."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
import argparse
import csv
import hashlib
import json
from pathlib import Path
import pickle
import re
from typing import Any, Literal, Sequence

import numpy as np
import scipy
from scipy.stats import spearmanr
import sklearn
from pydantic import BaseModel, ConfigDict, Field
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import RobustScaler

MODEL_NAME = "A02_PAYMENT_ISOLATION_FOREST"
MODEL_VERSION = "a02-payment-iforest-v1.0"
FEATURE_SCHEMA_VERSION = "a02-payment-features-v1"
EVALUATION_REPORT_VERSION = "a02-unsupervised-evaluation-v1"
FEATURE_NAMES = (
    "paid_to_billed_ratio",
    "paid_to_allowed_ratio",
    "contractual_reduction_ratio",
)
CONTAMINATION = 0.05
N_ESTIMATORS = 200
MIN_TRAINING_ROWS_FOR_RELEASE = 500
MIN_HOLDOUT_ROWS_FOR_RELEASE = 100
MIN_STABILITY_FOR_RELEASE = 0.90
MIN_SENSITIVITY_FOR_RELEASE = 0.95
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


class ModelTrainingError(ValueError):
    """Raised when a training dataset violates the explicit evidence contract."""


class ModelArtifactError(ValueError):
    """Raised when a model artifact is missing, untrusted, or incompatible."""


class PaymentTrainingRecord(BaseModel):
    """One already-normalized claim or service-line peer observation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    record_id: str = Field(min_length=1)
    adjudication_date: date
    scope: Literal["CLAIM", "SERVICE_LINE"]
    currency: str = Field(min_length=3, max_length=3)
    cohort_key: str = Field(min_length=1)
    evidence_status: Literal["COMPLETE"]
    currency_consistent: bool
    attribution_status: Literal["EXACT", "CLAIM_LEVEL_COMPLETE"]
    correction_lineage_validated: bool
    is_active_leaf: bool
    billed_amount: Decimal
    allowed_amount: Decimal
    paid_amount: Decimal


@dataclass(frozen=True)
class PaymentFeatureExtraction:
    features: tuple[float, ...] | None
    reason: str | None = None


@dataclass(frozen=True)
class ModelManifest:
    artifact_id: str
    model_name: str
    model_version: str
    feature_schema_version: str
    feature_names: tuple[str, ...]
    dataset_fingerprint: str
    dataset_kind: str
    dataset_provenance: str
    training_timestamp: str
    evaluation_report_version: str
    evaluation_report: dict[str, Any]
    scope: str
    currency: str
    cohort_key: str
    random_seed: int
    contamination: float
    model_configuration: dict[str, Any]
    training_score_threshold: float
    sklearn_version: str
    numpy_version: str
    scipy_version: str
    release_status: str
    approval_reference: str | None = None
    artifact_sha256: str | None = None


@dataclass(frozen=True)
class PaymentAnomalyModel:
    estimator: Pipeline
    training_scores: tuple[float, ...]
    manifest: ModelManifest

    def score(self, features: Sequence[float]) -> tuple[float, float, bool]:
        if self.manifest.feature_schema_version != FEATURE_SCHEMA_VERSION:
            raise ModelArtifactError("Feature schema version mismatch.")
        if len(features) != len(self.manifest.feature_names):
            raise ModelArtifactError("Feature vector does not match the model schema.")
        raw_score = float(self.estimator.score_samples([list(features)])[0])
        percentile = sum(value <= raw_score for value in self.training_scores) / len(
            self.training_scores
        )
        anomaly_score = min(1.0, max(0.0, 1.0 - percentile))
        return (
            raw_score,
            anomaly_score,
            raw_score < self.manifest.training_score_threshold,
        )


def extract_payment_features(
    *,
    billed_amount: Decimal | None,
    allowed_amount: Decimal | None,
    paid_amount: Decimal | None,
    currency: str | None,
    scope: str,
    cohort_key: str | None,
    evidence_status: str,
    currency_consistent: bool,
    attribution_status: str,
    correction_lineage_validated: bool,
    is_active_leaf: bool = True,
) -> PaymentFeatureExtraction:
    """Derive exact Decimal ratios and reject evidence that is not ML-eligible."""
    if evidence_status not in {"COMPLETE", "ELIGIBLE"}:
        return PaymentFeatureExtraction(None, f"EVIDENCE_{evidence_status}")
    if not currency_consistent:
        return PaymentFeatureExtraction(None, "CURRENCY_CONFLICT")
    if not correction_lineage_validated or not is_active_leaf:
        return PaymentFeatureExtraction(None, "CORRECTION_LINEAGE_NOT_VALIDATED")
    if scope not in {"CLAIM", "SERVICE_LINE"}:
        return PaymentFeatureExtraction(None, "UNSUPPORTED_SCOPE")
    if not cohort_key or not cohort_key.strip():
        return PaymentFeatureExtraction(None, "MISSING_PEER_COHORT")
    if attribution_status not in {"EXACT", "CLAIM_LEVEL_COMPLETE"}:
        return PaymentFeatureExtraction(None, "PAYMENT_ATTRIBUTION_NOT_EXACT")
    normalized_currency = currency.strip().upper() if currency else ""
    if not _CURRENCY_PATTERN.fullmatch(normalized_currency):
        return PaymentFeatureExtraction(None, "MISSING_OR_INVALID_CURRENCY")
    amounts = (billed_amount, allowed_amount, paid_amount)
    if any(value is None for value in amounts):
        return PaymentFeatureExtraction(None, "MISSING_FINANCIAL_FEATURE")
    billed, allowed, paid = amounts
    assert billed is not None and allowed is not None and paid is not None
    if any(not value.is_finite() for value in amounts if value is not None):
        return PaymentFeatureExtraction(None, "NON_FINITE_FINANCIAL_FEATURE")
    if billed <= 0 or allowed <= 0:
        return PaymentFeatureExtraction(None, "NON_POSITIVE_DENOMINATOR")
    if paid < 0:
        return PaymentFeatureExtraction(None, "NEGATIVE_PAYMENT_CONTEXT_UNSUPPORTED")

    with localcontext() as context:
        context.prec = 28
        exact_features = (
            paid / billed,
            paid / allowed,
            (billed - allowed) / billed,
        )
    converted = tuple(float(value) for value in exact_features)
    if not all(np.isfinite(value) for value in converted):
        return PaymentFeatureExtraction(None, "NON_FINITE_MODEL_FEATURE")
    return PaymentFeatureExtraction(converted)


def _record_features(record: PaymentTrainingRecord) -> tuple[float, ...]:
    extraction = extract_payment_features(
        billed_amount=record.billed_amount,
        allowed_amount=record.allowed_amount,
        paid_amount=record.paid_amount,
        currency=record.currency,
        scope=record.scope,
        cohort_key=record.cohort_key,
        evidence_status=record.evidence_status,
        currency_consistent=record.currency_consistent,
        attribution_status=record.attribution_status,
        correction_lineage_validated=record.correction_lineage_validated,
        is_active_leaf=record.is_active_leaf,
    )
    if extraction.features is None:
        raise ModelTrainingError(f"Training record is ineligible: {extraction.reason}.")
    return extraction.features


def read_training_csv(path: str | Path) -> list[PaymentTrainingRecord]:
    """Load a strict CSV dataset; extra columns, including unapproved features, fail."""
    required = set(PaymentTrainingRecord.model_fields)
    records: list[PaymentTrainingRecord] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or set(reader.fieldnames) != required:
            raise ModelTrainingError(
                "Training CSV columns must exactly match the versioned training-record schema."
            )
        for row in reader:
            records.append(PaymentTrainingRecord.model_validate(row))
    return records


def _safe_spearman(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) < 2 or len(set(left)) < 2 or len(set(right)) < 2:
        return 0.0
    result = spearmanr(left, right).statistic
    return float(result) if np.isfinite(result) else 0.0


def _new_estimator(features: np.ndarray, seed: int) -> Pipeline:
    forest = IsolationForest(
        n_estimators=N_ESTIMATORS,
        max_samples=min(256, len(features)),
        contamination=CONTAMINATION,
        random_state=seed,
        n_jobs=1,
    )
    return Pipeline(
        [
            ("scale", RobustScaler(quantile_range=(25.0, 75.0))),
            ("isolation_forest", forest),
        ]
    )


def _mad_anomaly_ranking(
    train_features: np.ndarray,
    test_features: np.ndarray,
) -> list[float]:
    medians = np.median(train_features, axis=0)
    deviations = np.median(np.abs(train_features - medians), axis=0)
    scales = np.maximum(deviations, 0.02)
    modified_z_scores = 0.6745 * (test_features - medians) / scales
    return np.max(np.abs(modified_z_scores), axis=1).tolist()


def _dataset_fingerprint(
    records: Sequence[PaymentTrainingRecord],
    feature_rows: Sequence[Sequence[float]],
) -> str:
    fingerprint_rows = [
        {
            "date": record.adjudication_date.isoformat(),
            "scope": record.scope,
            "currency": record.currency.upper(),
            "cohort_key": record.cohort_key,
            "features": [format(value, ".17g") for value in features],
        }
        for record, features in zip(records, feature_rows)
    ]
    fingerprint_rows.sort(
        key=lambda row: json.dumps(row, sort_keys=True, separators=(",", ":"))
    )
    canonical = json.dumps(
        fingerprint_rows, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def train_payment_anomaly_model(
    records: Sequence[PaymentTrainingRecord],
    *,
    dataset_kind: Literal["REAL", "SYNTHETIC"],
    dataset_provenance: str,
    random_seed: int = 42,
) -> tuple[PaymentAnomalyModel, dict[str, Any]]:
    """Train and evaluate an unsupervised model using a chronological holdout."""
    if dataset_kind not in {"REAL", "SYNTHETIC"}:
        raise ModelTrainingError("dataset_kind must be REAL or SYNTHETIC.")
    if not dataset_provenance or not dataset_provenance.strip():
        raise ModelTrainingError("A non-empty dataset provenance reference is required.")
    if len(records) < 20:
        raise ModelTrainingError("At least 20 eligible records are required for evaluation.")
    record_ids = [record.record_id for record in records]
    if len(set(record_ids)) != len(record_ids):
        raise ModelTrainingError("Training record IDs must be unique.")

    metadata = {
        (record.scope, record.currency.upper(), record.cohort_key)
        for record in records
    }
    if len(metadata) != 1:
        raise ModelTrainingError(
            "Each model must use one scope, currency, and peer cohort; do not pool claims and lines."
        )
    for record in records:
        if not record.currency_consistent:
            raise ModelTrainingError("Currency-conflicted records are not trainable.")
        if not record.correction_lineage_validated or not record.is_active_leaf:
            raise ModelTrainingError("Only validated active correction-chain leaves are trainable.")

    rows = sorted(
        zip(records, (_record_features(record) for record in records)),
        key=lambda item: (item[0].adjudication_date, item[0].record_id),
    )
    ordered_records = [item[0] for item in rows]
    feature_rows = [item[1] for item in rows]
    unique_dates = sorted({record.adjudication_date for record in ordered_records})
    cutoff_index = int(len(unique_dates) * 0.8)
    if cutoff_index <= 0 or cutoff_index >= len(unique_dates):
        raise ModelTrainingError("At least two distinct dates are required for temporal holdout.")
    holdout_start = unique_dates[cutoff_index]
    train_indices = [
        index for index, record in enumerate(ordered_records)
        if record.adjudication_date < holdout_start
    ]
    test_indices = [
        index for index, record in enumerate(ordered_records)
        if record.adjudication_date >= holdout_start
    ]
    if len(train_indices) < 10 or len(test_indices) < 5:
        raise ModelTrainingError("Temporal split must contain at least 10 train and 5 holdout records.")

    train = np.asarray([feature_rows[index] for index in train_indices], dtype=float)
    test = np.asarray([feature_rows[index] for index in test_indices], dtype=float)
    estimator = _new_estimator(train, random_seed)
    estimator.fit(train)
    training_scores = tuple(
        float(value) for value in estimator.score_samples(train)
    )
    holdout_scores = [float(value) for value in estimator.score_samples(test)]
    threshold = float(np.quantile(training_scores, CONTAMINATION))
    model_configuration = {
        "estimator": "IsolationForest",
        "n_estimators": N_ESTIMATORS,
        "max_samples": min(256, len(train)),
        "contamination": CONTAMINATION,
        "random_state": random_seed,
        "n_jobs": 1,
        "preprocessing": {
            "scaler": "RobustScaler",
            "quantile_range": [25.0, 75.0],
        },
        "training_score_quantile": CONTAMINATION,
    }

    seed_rankings = []
    for seed in (random_seed, random_seed + 1, random_seed + 2):
        seed_model = _new_estimator(train, seed)
        seed_model.fit(train)
        seed_rankings.append(
            [-float(value) for value in seed_model.score_samples(test)]
        )
    stability_scores = [
        _safe_spearman(seed_rankings[left], seed_rankings[right])
        for left in range(len(seed_rankings))
        for right in range(left + 1, len(seed_rankings))
    ]
    stability = float(np.mean(stability_scores))

    mad_scores = _mad_anomaly_ranking(train, test)
    model_ranking = [-score for score in holdout_scores]
    mad_correlation = _safe_spearman(model_ranking, mad_scores)
    top_k = max(1, int(np.ceil(len(test) * CONTAMINATION)))
    model_top = set(np.argsort(model_ranking)[-top_k:].tolist())
    mad_top = set(np.argsort(mad_scores)[-top_k:].tolist())
    mad_top_overlap = len(model_top & mad_top) / top_k

    perturbed = test.copy()
    direction = np.asarray(
        [1.01 if index % 2 == 0 else 0.99 for index in range(test.shape[1])]
    )
    perturbed *= direction
    perturbed_scores = estimator.score_samples(perturbed)
    original_decisions = np.asarray(holdout_scores) < threshold
    perturbed_decisions = perturbed_scores < threshold
    perturbation_agreement = float(np.mean(original_decisions == perturbed_decisions))

    dates = [record.adjudication_date for record in ordered_records]
    fingerprint = _dataset_fingerprint(ordered_records, feature_rows)
    release_gate_passed = (
        len(train_indices) >= MIN_TRAINING_ROWS_FOR_RELEASE
        and len(test_indices) >= MIN_HOLDOUT_ROWS_FOR_RELEASE
        and stability >= MIN_STABILITY_FOR_RELEASE
        and perturbation_agreement >= MIN_SENSITIVITY_FOR_RELEASE
    )
    if dataset_kind == "SYNTHETIC":
        release_status = "BLOCKED_SYNTHETIC_DATA"
    elif release_gate_passed:
        release_status = "PENDING_REVIEW"
    else:
        release_status = "BLOCKED_RELEASE_GATES"

    report: dict[str, Any] = {
        "report_version": EVALUATION_REPORT_VERSION,
        "dataset_kind": dataset_kind,
        "dataset_provenance": dataset_provenance.strip(),
        "model_configuration": model_configuration,
        "dataset_fingerprint": fingerprint,
        "ground_truth_labels_available": False,
        "supervised_metrics": None,
        "training_count": len(train_indices),
        "holdout_count": len(test_indices),
        "train_end_date": max(dates[index] for index in train_indices).isoformat(),
        "holdout_start_date": holdout_start.isoformat(),
        "holdout_anomaly_rate": float(np.mean(original_decisions)),
        "seed_rank_stability_spearman": stability,
        "mad_rank_correlation_spearman": mad_correlation,
        "mad_top_5_percent_overlap": mad_top_overlap,
        "mad_comparison_scope": (
            "A02 robust MAD max modified-Z ranking across the three shared ratio "
            "features; paid_amount is excluded because it is not an ML feature."
        ),
        "one_percent_perturbation_decision_agreement": perturbation_agreement,
        "release_gate_passed": release_gate_passed,
        "release_status": release_status,
        "release_gate_requirements": {
            "minimum_train_count": MIN_TRAINING_ROWS_FOR_RELEASE,
            "minimum_holdout_count": MIN_HOLDOUT_ROWS_FOR_RELEASE,
            "minimum_seed_rank_stability": MIN_STABILITY_FOR_RELEASE,
            "minimum_perturbation_agreement": MIN_SENSITIVITY_FOR_RELEASE,
            "manual_review_required": True,
        },
        "limitations": [
            "Unsupervised rankings are not precision, recall, F1, false-positive, or fraud metrics.",
            "Synthetic data cannot establish real-world model performance.",
        ],
        "software_versions": {
            "scikit_learn": sklearn.__version__,
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
    }
    scope, currency, cohort_key = next(iter(metadata))
    artifact_id = hashlib.sha256(
        (
            f"{MODEL_VERSION}|{FEATURE_SCHEMA_VERSION}|{fingerprint}|"
            f"{dataset_provenance.strip()}|{random_seed}|{sklearn.__version__}|"
            f"{np.__version__}|{scipy.__version__}"
        ).encode("utf-8")
    ).hexdigest()
    manifest = ModelManifest(
        artifact_id=artifact_id,
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
        feature_schema_version=FEATURE_SCHEMA_VERSION,
        feature_names=FEATURE_NAMES,
        dataset_fingerprint=fingerprint,
        dataset_kind=dataset_kind,
        dataset_provenance=dataset_provenance.strip(),
        training_timestamp=datetime.now(timezone.utc).isoformat(),
        evaluation_report_version=EVALUATION_REPORT_VERSION,
        evaluation_report=report,
        scope=scope,
        currency=currency,
        cohort_key=cohort_key,
        random_seed=random_seed,
        contamination=CONTAMINATION,
        model_configuration=model_configuration,
        training_score_threshold=threshold,
        sklearn_version=sklearn.__version__,
        numpy_version=np.__version__,
        scipy_version=scipy.__version__,
        release_status=release_status,
    )
    return PaymentAnomalyModel(estimator, training_scores, manifest), report


def save_model_artifact(
    model: PaymentAnomalyModel, path: str | Path
) -> PaymentAnomalyModel:
    """Save a trusted Python model artifact and integrity-checked JSON manifest."""
    artifact_path = Path(path)
    artifact_bytes = pickle.dumps(
        {"estimator": model.estimator, "training_scores": model.training_scores},
        protocol=pickle.HIGHEST_PROTOCOL,
    )
    artifact_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_bytes(artifact_bytes)
    manifest = replace(model.manifest, artifact_sha256=artifact_sha256)
    manifest_path = artifact_path.with_suffix(artifact_path.suffix + ".manifest.json")
    manifest_path.write_text(
        json.dumps(asdict(manifest), sort_keys=True, indent=2),
        encoding="utf-8",
    )
    return replace(model, manifest=manifest)


def load_approved_model(path: str | Path) -> PaymentAnomalyModel:
    """Load only an approved, integrity-matching artifact from a trusted path."""
    artifact_path = Path(path)
    manifest_path = artifact_path.with_suffix(artifact_path.suffix + ".manifest.json")
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest_data.get("release_status") != "APPROVED":
        raise ModelArtifactError("Artifact has not been approved for inference.")
    if manifest_data.get("dataset_kind") != "REAL":
        raise ModelArtifactError("Only real, provenance-reviewed data can be loaded.")
    if not manifest_data.get("evaluation_report", {}).get("release_gate_passed"):
        raise ModelArtifactError("Artifact has not passed the minimum release gates.")
    if not str(manifest_data.get("approval_reference") or "").strip():
        raise ModelArtifactError("Artifact is missing its external approval reference.")
    if manifest_data.get("model_version") != MODEL_VERSION:
        raise ModelArtifactError("Model version mismatch.")
    if manifest_data.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
        raise ModelArtifactError("Feature schema version mismatch.")
    if tuple(manifest_data.get("feature_names", ())) != FEATURE_NAMES:
        raise ModelArtifactError("Feature names do not match the versioned schema.")
    if (
        manifest_data.get("sklearn_version") != sklearn.__version__
        or manifest_data.get("numpy_version") != np.__version__
        or manifest_data.get("scipy_version") != scipy.__version__
    ):
        raise ModelArtifactError("Model runtime dependency version mismatch.")
    artifact_bytes = artifact_path.read_bytes()
    actual_hash = hashlib.sha256(artifact_bytes).hexdigest()
    if actual_hash != manifest_data.get("artifact_sha256"):
        raise ModelArtifactError("Model artifact integrity check failed.")
    payload = pickle.loads(artifact_bytes)
    manifest = ModelManifest(
        **{
            **manifest_data,
            "feature_names": tuple(manifest_data["feature_names"]),
        }
    )
    return PaymentAnomalyModel(
        estimator=payload["estimator"],
        training_scores=tuple(float(value) for value in payload["training_scores"]),
        manifest=manifest,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train and evaluate an A02 Isolation Forest from a validated CSV cohort."
    )
    parser.add_argument("training_csv", type=Path)
    parser.add_argument("--dataset-kind", choices=("REAL", "SYNTHETIC"), required=True)
    parser.add_argument("--dataset-provenance", required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--random-seed", type=int, default=42)
    args = parser.parse_args()

    model, report = train_payment_anomaly_model(
        read_training_csv(args.training_csv),
        dataset_kind=args.dataset_kind,
        dataset_provenance=args.dataset_provenance,
        random_seed=args.random_seed,
    )
    if args.artifact is not None:
        model = save_model_artifact(model, args.artifact)
        report["artifact_id"] = model.manifest.artifact_id
    rendered = json.dumps(report, sort_keys=True, indent=2)
    if args.report is not None:
        args.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
