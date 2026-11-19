from dataclasses import replace
import csv
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import (
    PaymentAnomalyDetector,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.payment_anomaly_ml import (
    FEATURE_NAMES,
    ModelArtifactError,
    ModelTrainingError,
    PaymentTrainingRecord,
    extract_payment_features,
    load_approved_model,
    read_training_csv,
    save_model_artifact,
    train_payment_anomaly_model,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.payment_anomaly_benchmark import (
    evaluate_synthetic_payment_benchmark,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    _analysis_result_fingerprint,
    _build_analysis_details,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
    _hydrate_anomaly,
)
from backend.app.modules.provider_preidr.models.analysis import ClaimAnalysis
from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyDetectionResult,
    AnomalyInput,
    PaymentAnomalyMLResult,
)

COHORT = "PAYER:PAY-01|CPT:99285|POS:23"


def _records(count: int = 120) -> list[PaymentTrainingRecord]:
    start = date(2025, 1, 1)
    records = []
    for index in range(count):
        billed = Decimal("1000") + Decimal(index % 9) * Decimal("10")
        allowed = billed * Decimal("0.60")
        paid_ratio = Decimal("0.80") + Decimal(index % 7) * Decimal("0.01")
        if index >= int(count * 0.9):
            paid_ratio = Decimal("0.05")
        records.append(
            PaymentTrainingRecord(
                record_id=f"opaque-{index}",
                adjudication_date=start + timedelta(days=index),
                scope="CLAIM",
                currency="USD",
                cohort_key=COHORT,
                evidence_status="COMPLETE",
                currency_consistent=True,
                attribution_status="CLAIM_LEVEL_COMPLETE",
                correction_lineage_validated=True,
                is_active_leaf=True,
                billed_amount=billed,
                allowed_amount=allowed,
                paid_amount=allowed * paid_ratio,
            )
        )
    return records


def test_decimal_feature_extraction_and_missing_evidence_are_explicit():
    extracted = extract_payment_features(
        billed_amount=Decimal("100.00"),
        allowed_amount=Decimal("80.00"),
        paid_amount=Decimal("40.00"),
        currency="usd",
        scope="CLAIM",
        cohort_key=COHORT,
        evidence_status="ELIGIBLE",
        currency_consistent=True,
        attribution_status="CLAIM_LEVEL_COMPLETE",
        correction_lineage_validated=True,
    )

    assert extracted.features == (0.4, 0.5, 0.2)
    assert FEATURE_NAMES == (
        "paid_to_billed_ratio",
        "paid_to_allowed_ratio",
        "contractual_reduction_ratio",
    )
    incomplete = extract_payment_features(
        billed_amount=Decimal("100.00"),
        allowed_amount=None,
        paid_amount=Decimal("40.00"),
        currency="USD",
        scope="CLAIM",
        cohort_key=COHORT,
        evidence_status="ELIGIBLE",
        currency_consistent=True,
        attribution_status="CLAIM_LEVEL_COMPLETE",
        correction_lineage_validated=True,
    )
    assert incomplete.features is None
    assert incomplete.reason == "MISSING_FINANCIAL_FEATURE"


@pytest.mark.parametrize(
    ("updates", "expected_reason"),
    [
        ({"evidence_status": "AMBIGUOUS"}, "EVIDENCE_AMBIGUOUS"),
        ({"currency_consistent": False}, "CURRENCY_CONFLICT"),
        ({"paid_amount": Decimal("-10.00")}, "NEGATIVE_PAYMENT_CONTEXT_UNSUPPORTED"),
        ({"correction_lineage_validated": False}, "CORRECTION_LINEAGE_NOT_VALIDATED"),
        ({"attribution_status": "UNVERIFIED"}, "PAYMENT_ATTRIBUTION_NOT_EXACT"),
    ],
)
def test_unreliable_or_unsupported_payment_evidence_is_not_scored(
    updates, expected_reason
):
    kwargs = {
        "billed_amount": Decimal("100.00"),
        "allowed_amount": Decimal("80.00"),
        "paid_amount": Decimal("40.00"),
        "currency": "USD",
        "scope": "CLAIM",
        "cohort_key": COHORT,
        "evidence_status": "ELIGIBLE",
        "currency_consistent": True,
        "attribution_status": "CLAIM_LEVEL_COMPLETE",
        "correction_lineage_validated": True,
    }
    kwargs.update(updates)
    result = extract_payment_features(**kwargs)
    assert result.features is None
    assert result.reason == expected_reason


def test_temporal_training_is_reproducible_and_reports_unlabeled_evaluation():
    records = _records()
    model_a, report_a = train_payment_anomaly_model(
        records,
        dataset_kind="SYNTHETIC",
        dataset_provenance="synthetic-test-fixture-v1",
        random_seed=42,
    )
    model_b, report_b = train_payment_anomaly_model(
        records,
        dataset_kind="SYNTHETIC",
        dataset_provenance="synthetic-test-fixture-v1",
        random_seed=42,
    )

    assert model_a.manifest.dataset_fingerprint == model_b.manifest.dataset_fingerprint
    assert model_a.manifest.artifact_id == model_b.manifest.artifact_id
    assert model_a.training_scores == model_b.training_scores
    assert report_a == report_b
    assert report_a["train_end_date"] < report_a["holdout_start_date"]
    assert report_a["ground_truth_labels_available"] is False
    assert report_a["supervised_metrics"] is None
    assert report_a["dataset_kind"] == "SYNTHETIC"
    assert report_a["release_status"] == "BLOCKED_SYNTHETIC_DATA"
    assert report_a["release_gate_passed"] is False
    assert report_a["mad_comparison_scope"].startswith("A02 robust MAD")
    assert model_a.manifest.model_configuration["n_estimators"] == 200
    assert model_a.manifest.model_configuration["random_state"] == 42


def test_controlled_benchmark_is_reproducible_and_keeps_labels_out_of_training():
    first = evaluate_synthetic_payment_benchmark(seed=20261112)
    second = evaluate_synthetic_payment_benchmark(seed=20261112)

    assert first == second
    assert first["training"]["scenario_count"] == 400
    assert first["training"]["scenario_labels"] == "none; generated from normal-only synthetic profiles"
    assert first["holdout"]["eligible_scenario_count"] == 88
    assert first["holdout"]["normal_case_count"] == 40
    assert first["holdout"]["anomaly_case_count"] == 48
    assert first["training"]["date_range"][1] < first["holdout"]["date_range"][0]
    assert first["labels_used_for"].startswith("evaluation only")

    approaches = first["approaches"]
    assert set(approaches["isolation_forest"]["seeds"]) == {"42", "43", "44"}
    assert len(approaches["isolation_forest"]["threshold_sensitivity"]) == 4
    expected_categories = {
        "typical_payment",
        "legitimate_partial_payment",
        "legitimate_low_payment",
        "different_claim_size",
        "high_billed_to_allowed_reduction",
        "severe_underpayment",
        "unusually_low_paid_to_allowed",
        "unusually_low_paid_to_billed",
        "unexpected_zero_payment",
        "extreme_billed_to_allowed_reduction",
        "unusual_high_payment_ratio",
    }
    assert set(
        approaches["isolation_forest"]["seeds"]["42"][
            "detection_rate_by_category"
        ]
    ) == expected_categories
    assert [
        item["metrics"]["recall"]
        for item in approaches["isolation_forest"]["threshold_sensitivity"]
    ] == [0.0, 1 / 6, 1 / 3, 1 / 3]
    assert [
        item["metrics"]["false_positive_rate"]
        for item in approaches["isolation_forest"]["threshold_sensitivity"]
    ] == [0.0, 0.0, 0.2, 0.2]
    assert len(approaches["a02_mad"]["threshold_sensitivity"]) == 4
    assert len(approaches["deterministic_severe_payment_rule"]["threshold_sensitivity"]) == 3
    assert approaches["deterministic_severe_payment_rule"]["metrics"]["recall"] > 0
    assert approaches["deterministic_severe_payment_rule"]["metrics"]["false_positive_rate"] == 0
    assert all(
        result["eligible"] == "false"
        for result in first["holdout"]["ineligible_scenarios"].values()
    )


def test_benchmark_reports_detection_by_scenario_including_legitimate_low_payments():
    report = evaluate_synthetic_payment_benchmark(seed=7, model_seeds=(42,))
    for approach in report["approaches"].values():
        by_category = (
            approach["seeds"]["42"]["detection_rate_by_category"]
            if "seeds" in approach
            else approach["detection_rate_by_category"]
        )
        assert "legitimate_low_payment" in by_category
        assert "severe_underpayment" in by_category
        assert "unexpected_zero_payment" in by_category


def test_training_rejects_mixed_scope_duplicate_ids_and_small_data():
    with pytest.raises(ModelTrainingError, match="At least 20"):
        train_payment_anomaly_model(
            _records(19),
            dataset_kind="SYNTHETIC",
            dataset_provenance="synthetic-test-fixture-v1",
        )

    duplicate_id = _records()
    duplicate_id[1] = duplicate_id[1].model_copy(
        update={"record_id": duplicate_id[0].record_id}
    )
    with pytest.raises(ModelTrainingError, match="unique"):
        train_payment_anomaly_model(
            duplicate_id,
            dataset_kind="SYNTHETIC",
            dataset_provenance="synthetic-test-fixture-v1",
        )

    mixed_scope = _records()
    mixed_scope[0] = mixed_scope[0].model_copy(update={"scope": "SERVICE_LINE"})
    with pytest.raises(ModelTrainingError, match="one scope"):
        train_payment_anomaly_model(
            mixed_scope,
            dataset_kind="SYNTHETIC",
            dataset_provenance="synthetic-test-fixture-v1",
        )


def test_training_csv_requires_exact_versioned_columns(tmp_path):
    path = tmp_path / "cohort.csv"
    records = _records(20)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(PaymentTrainingRecord.model_fields)
        )
        writer.writeheader()
        for record in records:
            row = record.model_dump(mode="python")
            row["adjudication_date"] = record.adjudication_date.isoformat()
            for key in ("billed_amount", "allowed_amount", "paid_amount"):
                row[key] = str(row[key])
            writer.writerow(row)

    assert len(read_training_csv(path)) == 20
    bad_path = tmp_path / "bad-cohort.csv"
    with bad_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[*PaymentTrainingRecord.model_fields, "patient_identifier"],
        )
        writer.writeheader()
    with pytest.raises(ModelTrainingError, match="columns must exactly match"):
        read_training_csv(bad_path)


def test_artifact_integrity_and_schema_version_are_checked(tmp_path):
    model, _ = train_payment_anomaly_model(
        _records(),
        dataset_kind="SYNTHETIC",
        dataset_provenance="synthetic-test-fixture-v1",
        random_seed=7,
    )
    blocked_path = tmp_path / "synthetic-model.pkl"
    save_model_artifact(model, blocked_path)
    with pytest.raises(ModelArtifactError, match="not been approved"):
        load_approved_model(blocked_path)

    test_only_model = replace(
        model,
        manifest=replace(
            model.manifest,
            dataset_kind="REAL",
            evaluation_report={
                **model.manifest.evaluation_report,
                "release_gate_passed": True,
            },
            release_status="APPROVED",
            approval_reference="TEST-ONLY",
        ),
    )
    path = tmp_path / "test-model.pkl"
    saved = save_model_artifact(test_only_model, path)
    loaded = load_approved_model(path)

    features = (0.5, 0.7, 0.4)
    assert loaded.score(features) == saved.score(features)
    assert loaded.manifest.artifact_sha256
    assert loaded.manifest.approval_reference == "TEST-ONLY"
    disabled_result = PaymentAnomalyDetector(ml_model=loaded).detect_anomaly(
        MagicMock(),
        AnomalyInput(
            claim_id="ml-disabled",
            payer_id="PAY-01",
            service_code="99285",
            place_of_service="23",
            billed_amount=Decimal("1000.00"),
            allowed_amount=Decimal("600.00"),
            paid_amount=Decimal("30.00"),
            currency="USD",
            ml_evidence_status="ELIGIBLE",
            ml_correction_lineage_validated=True,
            ml_attribution_status="CLAIM_LEVEL_COMPLETE",
        ),
    ).ml_results[0]
    assert disabled_result.result_status == "MODEL_UNAVAILABLE"
    assert "disabled" in disabled_result.reason

    manifest_path = path.with_suffix(path.suffix + ".manifest.json")
    manifest = manifest_path.read_text(encoding="utf-8")
    manifest_path.write_text(
        manifest.replace(
            '"model_version": "a02-payment-iforest-v1.0"',
            '"model_version": "a02-payment-iforest-v0.0"',
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModelArtifactError, match="version mismatch"):
        load_approved_model(path)


def test_a02_reports_ml_unavailable_separately_from_mad_baseline():
    result = PaymentAnomalyDetector().detect_anomaly(
        MagicMock(),
        AnomalyInput(
            claim_id="claim-1",
            billed_amount=Decimal("100.00"),
            allowed_amount=Decimal("80.00"),
            paid_amount=Decimal("40.00"),
            currency="USD",
            service_code=None,
            ml_evidence_status="ELIGIBLE",
            ml_correction_lineage_validated=True,
            ml_attribution_status="CLAIM_LEVEL_COMPLETE",
        ),
    )

    assert result.detection_method == "INSUFFICIENT_DATA"
    assert len(result.ml_results) == 1
    assert result.ml_results[0].result_status == "MODEL_UNAVAILABLE"
    assert result.ml_results[0].anomaly_score is None
    assert result.ml_results[0].model_version is None


def test_negative_payment_is_not_treated_as_a_mad_anomaly():
    db = MagicMock()
    result = PaymentAnomalyDetector().detect_anomaly(
        db,
        AnomalyInput(
            claim_id="negative-payment",
            service_code="99285",
            billed_amount=Decimal("1000.00"),
            allowed_amount=Decimal("600.00"),
            paid_amount=Decimal("-25.00"),
        ),
    )

    assert result.evaluation_status == "NOT_EVALUATED"
    assert result.anomaly_decision == "NOT_EVALUATED"
    assert result.is_anomaly is False
    assert result.anomaly_score is None
    assert "sign does not establish a reversal" in result.not_evaluated_reason
    db.execute.assert_not_called()


def test_a02_ml_inference_is_deterministic_for_an_approved_matching_model(tmp_path):
    model, _ = train_payment_anomaly_model(
        _records(),
        dataset_kind="SYNTHETIC",
        dataset_provenance="synthetic-test-fixture-v1",
        random_seed=11,
    )
    test_only_model = replace(
        model,
        manifest=replace(
            model.manifest,
            dataset_kind="REAL",
            evaluation_report={
                **model.manifest.evaluation_report,
                "release_gate_passed": True,
            },
            release_status="APPROVED",
            approval_reference="TEST-ONLY",
        ),
    )
    artifact_path = tmp_path / "approved-test-model.pkl"
    save_model_artifact(test_only_model, artifact_path)
    test_only_model = load_approved_model(artifact_path)
    detector = PaymentAnomalyDetector(
        ml_model=test_only_model,
        enable_experimental_ml=True,
    )
    claim = AnomalyInput(
        claim_id="claim-2",
        payer_id="PAY-01",
        service_code="99285",
        place_of_service="23",
        billed_amount=Decimal("1000.00"),
        allowed_amount=Decimal("600.00"),
        paid_amount=Decimal("30.00"),
        currency="usd",
        ml_evidence_status="ELIGIBLE",
        ml_correction_lineage_validated=True,
        ml_attribution_status="CLAIM_LEVEL_COMPLETE",
    )

    first = detector.detect_anomaly(MagicMock(), claim).ml_results[0]
    second = detector.detect_anomaly(MagicMock(), claim).ml_results[0]

    assert first.result_status == "EVALUATED"
    assert first.anomaly_score == second.anomaly_score
    assert first.raw_model_score == second.raw_model_score
    assert first.model_version == model.manifest.model_version
    assert first.training_dataset_fingerprint == model.manifest.dataset_fingerprint
    assert first.training_dataset_provenance == "synthetic-test-fixture-v1"
    assert first.inference_timestamp != second.inference_timestamp


def test_line_level_ml_keeps_line_payments_separate_from_claim_header_payment():
    result = PaymentAnomalyDetector().detect_anomaly(
        MagicMock(),
        AnomalyInput(
            claim_id="claim-3",
            billed_amount=Decimal("200.00"),
            allowed_amount=Decimal("150.00"),
            paid_amount=Decimal("100.00"),
            currency="USD",
            lines=[
                {
                    "line_number": 1,
                    "service_code": "99285",
                    "billed_amount": "100.00",
                    "allowed_amount": "75.00",
                    "paid_amount": "30.00",
                    "currency": "USD",
                    "ml_evidence_status": "ELIGIBLE",
                    "ml_correction_lineage_validated": True,
                    "ml_attribution_status": "EXACT",
                },
                {
                    "line_number": 2,
                    "service_code": "93000",
                    "billed_amount": "100.00",
                    "allowed_amount": "75.00",
                    "paid_amount": "70.00",
                    "currency": "USD",
                    "ml_evidence_status": "ELIGIBLE",
                    "ml_correction_lineage_validated": True,
                    "ml_attribution_status": "EXACT",
                },
            ],
        ),
    )

    assert [item.scope for item in result.ml_results] == [
        "SERVICE_LINE",
        "SERVICE_LINE",
    ]
    assert [item.line_number for item in result.ml_results] == [1, 2]
    assert [item.features_evaluated["paid_to_billed_ratio"] for item in result.ml_results] == [
        0.3,
        0.7,
    ]
    assert all(item.result_status == "MODEL_UNAVAILABLE" for item in result.ml_results)


def test_exact_service_line_payment_uses_a_line_scope_model_only(tmp_path):
    line_records = [
        record.model_copy(
            update={
                "scope": "SERVICE_LINE",
                "attribution_status": "EXACT",
            }
        )
        for record in _records()
    ]
    model, _ = train_payment_anomaly_model(
        line_records,
        dataset_kind="SYNTHETIC",
        dataset_provenance="synthetic-line-fixture-v1",
        random_seed=5,
    )
    test_only_model = replace(
        model,
        manifest=replace(
            model.manifest,
            dataset_kind="REAL",
            evaluation_report={
                **model.manifest.evaluation_report,
                "release_gate_passed": True,
            },
            release_status="APPROVED",
            approval_reference="TEST-ONLY",
        ),
    )
    artifact_path = tmp_path / "approved-line-test-model.pkl"
    save_model_artifact(test_only_model, artifact_path)
    test_only_model = load_approved_model(artifact_path)
    detector = PaymentAnomalyDetector(
        puf_service=MagicMock(get_benchmark=MagicMock(return_value=None)),
        ml_model=test_only_model,
        enable_experimental_ml=True,
    )
    result = detector.detect_anomaly(
        MagicMock(),
        AnomalyInput(
            claim_id="claim-line",
            payer_id="PAY-01",
            billed_amount=Decimal("1000.00"),
            allowed_amount=Decimal("600.00"),
            paid_amount=Decimal("600.00"),
            currency="USD",
            lines=[
                {
                    "line_number": 1,
                    "service_code": "99285",
                    "place_of_service": "23",
                    "billed_amount": "1000.00",
                    "allowed_amount": "600.00",
                    "paid_amount": "30.00",
                    "currency": "USD",
                    "ml_evidence_status": "ELIGIBLE",
                    "ml_correction_lineage_validated": True,
                    "ml_attribution_status": "EXACT",
                }
            ],
        ),
    )

    assert len(result.ml_results) == 1
    assert result.ml_results[0].scope == "SERVICE_LINE"
    assert result.ml_results[0].line_number == 1
    assert result.ml_results[0].result_status == "EVALUATED"
    assert result.ml_results[0].cohort_key == COHORT


def test_inference_timestamp_and_output_version_do_not_break_idempotency():
    source_id = uuid4()

    def analysis(timestamp: str, version: int, model_version: str = "model-v1"):
        return ClaimAnalysis(
            analysis_id=uuid4(),
            intake_id=source_id,
            analysis_version=version,
            is_latest=True,
            analysis_status="COMPLETED",
            source_snapshot={},
            source_snapshot_canonical="{}",
            source_snapshot_hash="a" * 64,
            analysis_details={
                "anomaly": {
                    "ml_results": [
                        {
                            "result_status": "EVALUATED",
                            "scope": "CLAIM",
                            "model_version": model_version,
                            "inference_timestamp": timestamp,
                            "input_analysis_version": version,
                        }
                    ]
                }
            },
        )

    original = analysis("2026-01-01T00:00:00+00:00", 1)
    retry = analysis("2026-01-01T00:01:00+00:00", 2)
    changed_model = analysis(
        "2026-01-01T00:01:00+00:00", 2, model_version="model-v2"
    )

    assert _analysis_result_fingerprint(original, line_values=[]) == (
        _analysis_result_fingerprint(retry, line_values=[])
    )
    assert _analysis_result_fingerprint(original, line_values=[]) != (
        _analysis_result_fingerprint(changed_model, line_values=[])
    )


def test_ml_provenance_round_trips_through_a02_analysis_details():
    ml_result = PaymentAnomalyMLResult(
        result_status="EVALUATED",
        scope="CLAIM",
        model_name="A02_PAYMENT_ISOLATION_FOREST",
        model_version="a02-payment-iforest-v1.0",
        artifact_id="abc",
        feature_schema_version="a02-payment-features-v1",
        training_dataset_fingerprint="f" * 64,
        training_timestamp="2026-01-01T00:00:00+00:00",
        evaluation_report_version="a02-unsupervised-evaluation-v1",
        inference_timestamp="2026-02-01T00:00:00+00:00",
        input_snapshot_hash="a" * 64,
        anomaly_score=0.99,
        is_anomaly=True,
    )
    anomaly = AnomalyDetectionResult(
        claim_id="claim-4",
        is_anomaly=False,
        severity="INSUFFICIENT_DATA",
        evaluation_status="NOT_EVALUATED",
        anomaly_decision="NOT_EVALUATED",
        detection_method="INSUFFICIENT_DATA",
        cohort_key="UNKNOWN",
        cohort_size=0,
        model_version="a02-mad-v1.3",
        features_evaluated={},
        ml_results=[ml_result],
    )
    details = _build_analysis_details(
        None, None, None, None, anomaly, None, analysis_version=4
    )
    hydrated = _hydrate_anomaly(
        SimpleNamespace(
            anomaly_severity="INSUFFICIENT_DATA",
            detection_method="INSUFFICIENT_DATA",
            anomaly_score=None,
            anomaly_model_version="a02-mad-v1.3",
            effective_paid_amount=None,
            is_anomaly=False,
            anomaly_cohort_size=0,
            anomaly_cohort_key="UNKNOWN",
        ),
        uuid4(),
        details,
    )

    assert hydrated is not None
    assert hydrated.ml_results[0].model_version == ml_result.model_version
    assert hydrated.ml_results[0].input_analysis_version == 4
    assert hydrated.ml_results[0].input_snapshot_hash == "a" * 64
