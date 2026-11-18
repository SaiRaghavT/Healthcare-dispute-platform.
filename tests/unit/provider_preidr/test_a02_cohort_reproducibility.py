from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import MagicMock

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import (
    BASELINE_CALCULATION_VERSION,
    PaymentAnomalyDetector,
    _fingerprint_cohort,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    _build_analysis_details,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_orchestrator import (
    _payment_evidence_provenance,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
    _hydrate_anomaly,
)
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyDetectionResult


def _peer(claim_id, billed="100.00", allowed="70.00", paid="50.00", pos="11"):
    return {
        "claim_id": claim_id,
        "service_line_count": 1,
        "_fingerprint_evidence": [{
            "currency": "USD",
            "place_of_service": pos,
            "billed_amount": billed,
            "allowed_amount": allowed,
            "paid_amount": paid,
        }],
    }


def test_cohort_fingerprint_is_order_independent_and_changes_for_member_or_evidence():
    criteria = {"service_code": "99213", "currency": "USD", "pos_scope": "11"}
    peers = [_peer("peer-a"), _peer("peer-b", paid="48.00")]
    first = _fingerprint_cohort("PROCEDURE_POS", criteria, peers)
    reordered = _fingerprint_cohort("PROCEDURE_POS", criteria, list(reversed(peers)))
    changed_membership = _fingerprint_cohort("PROCEDURE_POS", criteria, [_peer("peer-a"), _peer("peer-c")])
    changed_evidence = _fingerprint_cohort("PROCEDURE_POS", criteria, [_peer("peer-a"), _peer("peer-b", paid="47.00")])
    changed_pos = _fingerprint_cohort("PROCEDURE_POS", criteria, [_peer("peer-a"), _peer("peer-b", pos="22")])

    assert first == reordered
    assert first != changed_membership
    assert first != changed_evidence
    assert first != changed_pos


def test_cohort_format_excludes_target_and_currency_mismatch_and_collapses_lines():
    rows = [
        ("target-claim", "USD", "100", "70", "50"),
        ("peer-a", "USD", "100", None, "50", "11"),
        ("peer-a", "USD", "120", "80", None, "22"),
        ("peer-b", "EUR", "100", "70", "50", "11"),
    ]
    peers = PaymentAnomalyDetector()._format_cohort_rows(
        rows, currency="USD", target_claim_id="target-claim"
    )

    assert len(peers) == 1
    assert peers[0]["claim_id"] == "peer-a"
    assert peers[0]["service_line_count"] == 2
    assert peers[0]["paid_amount"] == 50
    assert peers[0]["metric_line_counts"]["paid_amount"] == 1
    assert "target-claim" not in repr(peers)


def test_metric_baselines_keep_nulls_out_and_record_metric_specific_counts():
    detector = PaymentAnomalyDetector()
    rows = [
        (f"peer-{index}", "USD", "100", "70" if index < 5 else None, "50")
        for index in range(15)
    ]
    peers = detector._format_cohort_rows(rows, currency="USD", target_claim_id="target")
    detector._fetch_payer_cohort = lambda *_args: peers
    outcome = detector._evaluate_single_unit(
        SimpleNamespace(),
        service_code="99213",
        payer_id="payer-synthetic",
        place_of_service="11",
        billed=100.0,
        allowed=None,
        paid=50.0,
        currency="USD",
        target_claim_id="target",
    )

    assert outcome.cohort_reproducibility["unique_peer_claim_count"] == 15
    assert outcome.cohort_reproducibility["matching_service_line_count"] == 15
    assert outcome.cohort_reproducibility["target_claim_excluded"] is True
    assert outcome.cohort_reproducibility["eligibility_rules_version"]
    assert outcome.metric_baselines["paid_amount"]["valid_claim_count"] == 15
    assert outcome.metric_baselines["paid_to_allowed_ratio"]["valid_claim_count"] == 5
    assert outcome.metric_baselines["paid_to_allowed_ratio"]["baseline_median"] is None
    assert outcome.metric_baselines["paid_to_allowed_ratio"]["cohort_fingerprint"] == outcome.cohort_reproducibility["cohort_fingerprint"]


def test_normal_nonzero_deviation_remains_distinct_from_exact_baseline():
    detector = PaymentAnomalyDetector()
    peers = detector._format_cohort_rows(
        [(f"peer-{index}", "USD", "100", "70", "50") for index in range(15)],
        currency="USD",
        target_claim_id="target",
    )
    detector._fetch_payer_cohort = lambda *_args: peers
    outcome = detector._evaluate_single_unit(
        SimpleNamespace(), service_code="99213", payer_id="payer", place_of_service="11",
        billed=100.0, allowed=70.0, paid=51.0, currency="USD", target_claim_id="target",
    )
    exact = detector._evaluate_single_unit(
        SimpleNamespace(), service_code="99213", payer_id="payer", place_of_service="11",
        billed=100.0, allowed=70.0, paid=50.0, currency="USD", target_claim_id="target",
    )

    assert outcome.metric_baselines["paid_amount"]["modified_z_score"] != 0
    assert outcome.metric_baselines["paid_amount"]["decision"] == "NO_ANOMALY"
    assert exact.metric_baselines["paid_amount"]["modified_z_score"] == 0
    assert BASELINE_CALCULATION_VERSION == outcome.metric_baselines["paid_amount"]["baseline_calculation_version"]


def test_cohort_metadata_round_trips_and_prior_serialized_history_is_unchanged():
    provenance = {
        "selection_method": "PAYER_PROCEDURE",
        "cohort_type": "PAYER_PROCEDURE",
        "currency": "USD",
        "observation_unit": "UNIQUE_CLAIM",
        "unique_peer_claim_count": 15,
        "matching_service_line_count": 17,
        "target_claim_excluded": True,
        "metric_valid_observation_counts": {"paid_amount": 15},
        "cohort_selection_timestamp": "2026-01-02T03:04:05+00:00",
        "eligibility_rules_version": "internal-peer-eligibility-v1",
        "cohort_fingerprint": "a" * 64,
        "baseline_calculation_version": BASELINE_CALCULATION_VERSION,
    }
    anomaly = AnomalyDetectionResult(
        claim_id="synthetic-claim-801",
        is_anomaly=False,
        anomaly_score=None,
        severity="INSUFFICIENT_DATA",
        evaluation_status="NOT_EVALUATED",
        anomaly_decision="NOT_EVALUATED",
        detection_method="INSUFFICIENT_DATA",
        cohort_key="NONE",
        cohort_size=0,
        model_version="a02-mad-v1.3",
        features_evaluated={"paid_amount": None},
        warnings=[],
        cohort_reproducibility=provenance,
        payment_evidence_provenance={
            "selected_evidence_source": "CLAIM_SOURCE_ONLY",
            "calculation_reliability": "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
        },
    )
    old_details = _build_analysis_details(
        None, None, None, None, anomaly, None, analysis_version=1
    )
    _build_analysis_details(
        None, None, None, None,
        anomaly.model_copy(update={"cohort_reproducibility": {**provenance, "cohort_fingerprint": "b" * 64}}),
        None,
        analysis_version=2,
    )
    row = SimpleNamespace(
        anomaly_severity="INSUFFICIENT_DATA",
        detection_method="INSUFFICIENT_DATA",
        anomaly_score=None,
        anomaly_model_version="a02-mad-v1.3",
        effective_paid_amount=Decimal("50.00"),
        anomaly_cohort_size=0,
        anomaly_cohort_key="NONE",
        is_anomaly=False,
    )

    hydrated = _hydrate_anomaly(row, uuid4(), old_details)

    assert hydrated is not None
    assert hydrated.anomaly_score is None
    assert hydrated.cohort_reproducibility == provenance
    assert hydrated.payment_evidence_provenance["selected_evidence_source"] == "CLAIM_SOURCE_ONLY"
    assert old_details["anomaly"]["cohort_reproducibility"]["cohort_fingerprint"] == "a" * 64


def test_payment_provenance_distinguishes_source_only_and_verified_remittance():
    source_only = _payment_evidence_provenance(
        Decimal("75.00"), "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED", "HEADER",
        currency_consistent=True,
    )
    accepted = _payment_evidence_provenance(
        Decimal("72.00"), "REMITTANCE_VERIFIED", "HEADER",
        currency_consistent=True,
    )
    unavailable = _payment_evidence_provenance(
        None, "NOT_RELIABLE_CURRENCY_CONFLICT", "UNAVAILABLE",
        currency_consistent=False,
    )

    assert source_only["selected_evidence_source"] == "CLAIM_SOURCE_ONLY"
    assert accepted["selected_evidence_source"] == "ACCEPTED_REMITTANCE"
    assert unavailable["selected_evidence_source"] == "UNAVAILABLE_CURRENCY_CONFLICT"


def _synthetic_peer_rows(unique_claims: int, duplicate_first_claim: bool = True):
    rows = [
        (f"peer-{index}", "USD", "100.00", "70.00", str(40 + index), "11")
        for index in range(unique_claims)
    ]
    if duplicate_first_claim:
        rows.append(("peer-0", "USD", "110.00", "75.00", "41.00", "11"))
    return PaymentAnomalyDetector()._format_cohort_rows(
        rows, currency="USD", target_claim_id="target"
    )


def _evaluate_cohort_boundary(payer_count: int, service_count: int):
    puf = MagicMock()
    puf.get_benchmark.return_value = None
    detector = PaymentAnomalyDetector(puf_service=puf)
    payer_peers = _synthetic_peer_rows(payer_count)
    service_peers = _synthetic_peer_rows(service_count)
    detector._fetch_payer_cohort = lambda *_args: payer_peers
    detector._fetch_service_code_cohort = lambda *_args: service_peers
    outcome = detector._evaluate_single_unit(
        SimpleNamespace(),
        service_code="99213",
        payer_id="synthetic-payer",
        place_of_service="11",
        billed=100.0,
        allowed=70.0,
        paid=50.0,
        currency="USD",
        target_claim_id="target",
    )
    return outcome


def test_payer_cohort_boundary_falls_back_at_14_and_qualifies_at_15_unique_claims():
    below = _evaluate_cohort_boundary(payer_count=14, service_count=15)
    at_boundary = _evaluate_cohort_boundary(payer_count=15, service_count=15)

    assert below.detection_method == "ROBUST_MAD_SERVICE_CODE"
    assert below.cohort_reproducibility["unique_peer_claim_count"] == 15
    assert "payer cohort sample size (14)" in (below.fallback_reason or "")
    assert at_boundary.detection_method == "ROBUST_MAD_PAYER"
    assert at_boundary.cohort_reproducibility["unique_peer_claim_count"] == 15
    assert at_boundary.cohort_reproducibility["matching_service_line_count"] == 16
    assert at_boundary.metric_baselines["paid_amount"]["valid_claim_count"] == 15


def test_procedure_cohort_boundary_falls_back_at_14_and_qualifies_at_15_unique_claims():
    below = _evaluate_cohort_boundary(payer_count=0, service_count=14)
    at_boundary = _evaluate_cohort_boundary(payer_count=0, service_count=15)

    assert below.detection_method == "INSUFFICIENT_DATA"
    assert below.internal_service_code_cohort_size == 14
    service_attempt = next(
        item for item in below.cohort_reproducibility["attempted_cohorts"]
        if item["selection_method"] == "PROCEDURE_POS"
    )
    assert service_attempt["unique_peer_claim_count"] == 14
    assert at_boundary.detection_method == "ROBUST_MAD_SERVICE_CODE"
    assert at_boundary.cohort_reproducibility["unique_peer_claim_count"] == 15
    assert at_boundary.metric_baselines["paid_amount"]["valid_claim_count"] == 15
