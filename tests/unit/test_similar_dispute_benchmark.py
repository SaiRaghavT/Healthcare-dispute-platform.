import math
import unittest

from backend.app.modules.payer_preidr.schemas.agent_results import (
    SimilarDisputeResult,
)
from backend.app.modules.payer_preidr.services.similar_dispute_service import (
    find_similar_disputes,
)


def _current(
    dispute_id,
    reason,
    *,
    claim_type="professional",
    provider="North Clinic",
    service_date="2026-03-01",
    billed_amount="1200.00",
    allowed_amount="900.00",
    paid_amount="650.00",
    place_of_service="11",
    diagnosis_codes=("J18.9",),
    procedure_codes=("99213",),
    adjustments="CO-45",
):
    return {
        "id": dispute_id,
        "claimId": f"CLM-{dispute_id}",
        "claimType": claim_type,
        "provider": provider,
        "serviceDate": service_date,
        "billedAmount": billed_amount,
        "allowedAmount": allowed_amount,
        "paidAmount": paid_amount,
        "pos": place_of_service,
        "reason": reason,
        "adjustments": adjustments,
        "claim": {
            "diagnosisCodes": list(diagnosis_codes),
            "procedureCodes": list(procedure_codes),
        },
    }


def _historical(
    dispute_id,
    reason,
    *,
    claim_type="professional",
    provider="North Clinic",
    service_date="2026-02-11",
    billed_amount="1200.00",
    allowed_amount="900.00",
    paid_amount="650.00",
    place_of_service="11",
    diagnosis_codes=("J18.9",),
    procedure_codes=("99213",),
    adjustments="CO-45",
):
    return {
        "id": dispute_id,
        "claim_id": f"CLM-{dispute_id}",
        "claim_type": claim_type,
        "provider": provider,
        "service_date": service_date,
        "billed_amount": billed_amount,
        "allowed_amount": allowed_amount,
        "paid_amount": paid_amount,
        "place_of_service": place_of_service,
        "reason": reason,
        "adjustments": adjustments,
        "claim": {
            "diagnosisCodes": list(diagnosis_codes),
            "procedureCodes": list(procedure_codes),
        },
    }


BENCHMARK_CASES = (
    {
        "case_id": "same_reason_different_circumstances",
        "dispute": _current(
            "PD-CURRENT-1",
            "Payment was denied because this outpatient service was not separately reimbursable.",
        ),
        "historical_disputes": [
            _historical(
                "PD-HIST-1A",
                "The outpatient service payment was denied as not separately reimbursable.",
            ),
            _historical(
                "PD-HIST-1B",
                "Payment was denied because this outpatient service was not separately reimbursable.",
                claim_type="institutional",
                provider="City Hospital",
                service_date="2025-11-08",
                billed_amount="18000.00",
                allowed_amount="0.00",
                paid_amount="0.00",
                place_of_service="21",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27447",),
                adjustments="CO-97",
            ),
            _historical(
                "PD-HIST-1C",
                "Payment was denied due to an overdue vendor balance.",
                claim_type="commercial",
                provider="Office Supply Company",
                service_date="2025-10-10",
                billed_amount="80.00",
                allowed_amount="0.00",
                paid_amount="0.00",
                place_of_service="",
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
            _historical(
                "PD-HIST-1D",
                "Office furniture delivery and return request.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
        ],
        "expected_matches": {"PD-HIST-1A"},
    },
    {
        "case_id": "partial_match_different_provider",
        "dispute": _current(
            "PD-CURRENT-2",
            "Service line denied because required prior authorization was absent.",
            provider="Eastside Clinic",
            diagnosis_codes=("M54.5",),
            billed_amount="800.00",
            allowed_amount="600.00",
            paid_amount="0.00",
        ),
        "historical_disputes": [
            _historical(
                "PD-HIST-2A",
                "Procedure service was not paid after required authorization was absent.",
                provider="West Medical Group",
                diagnosis_codes=("M54.5",),
                billed_amount="820.00",
                allowed_amount="610.00",
                paid_amount="0.00",
            ),
            _historical(
                "PD-HIST-2B",
                "Member coverage ended before the date of service.",
                provider="Eastside Clinic",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27130",),
                billed_amount="9000.00",
                allowed_amount="0.00",
                paid_amount="0.00",
            ),
            _historical(
                "PD-HIST-2C",
                "The office procedure claim failed the payer authorization check.",
                claim_type="institutional",
                provider="South Clinic",
                diagnosis_codes=("M54.5",),
                billed_amount="1500.00",
                allowed_amount="0.00",
                paid_amount="0.00",
            ),
            _historical(
                "PD-HIST-2D",
                "Cafeteria equipment maintenance invoice.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
        ],
        "expected_matches": {"PD-HIST-2A", "PD-HIST-2C"},
    },
    {
        "case_id": "similar_reason_different_claim_context",
        "dispute": _current(
            "PD-CURRENT-3",
            "Insufficient documentation supports medical necessity for the outpatient service.",
            diagnosis_codes=("R51",),
            procedure_codes=("93000",),
        ),
        "historical_disputes": [
            _historical(
                "PD-HIST-3A",
                "Records did not establish the need for this office service.",
                provider="Central Care",
                diagnosis_codes=("R51",),
                procedure_codes=("93000",),
            ),
            _historical(
                "PD-HIST-3B",
                "Insufficient documentation supports medical necessity for the outpatient service.",
                claim_type="institutional",
                provider="Regional Hospital",
                service_date="2025-08-19",
                billed_amount="22000.00",
                allowed_amount="0.00",
                paid_amount="0.00",
                place_of_service="21",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27447",),
            ),
            _historical(
                "PD-HIST-3C",
                "Medical necessity was not established for an inpatient admission.",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27447",),
                place_of_service="21",
            ),
            _historical(
                "PD-HIST-3D",
                "Building access card replacement request.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
        ],
        "expected_matches": {"PD-HIST-3A"},
    },
    {
        "case_id": "adjustment_information_distinguishes_outcome",
        "dispute": _current(
            "PD-CURRENT-4",
            "Payment adjusted by contractual obligation code CO-45 for this service.",
            provider="West Clinic",
            adjustments="CO-45",
        ),
        "historical_disputes": [
            _historical(
                "PD-HIST-4A",
                "Payment adjusted by contractual obligation code CO-45 for this service.",
                provider="West Clinic",
                adjustments="CO-45",
            ),
            _historical(
                "PD-HIST-4B",
                "Payment adjusted by contractual obligation code CO-97 for this service.",
                provider="West Clinic",
                adjustments="CO-97",
            ),
            _historical(
                "PD-HIST-4C",
                "Payment adjusted because an unrelated invoice was processed late.",
                provider="West Clinic",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27447",),
                billed_amount="22000.00",
                allowed_amount="0.00",
                paid_amount="0.00",
            ),
            _historical(
                "PD-HIST-4D",
                "Office renovation purchase order.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
        ],
        "expected_matches": {"PD-HIST-4A"},
    },
    {
        "case_id": "incomplete_current_claim",
        "dispute": {
            "id": "PD-CURRENT-5",
            "reason": "The claim was denied because the supporting operative report was missing from submitted records.",
        },
        "historical_disputes": [
            _historical(
                "PD-HIST-5A",
                "Payment was rejected because the operative report was absent from submitted records.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
            _historical(
                "PD-HIST-5B",
                "Vendor invoice was denied because the purchase order was missing from shipment paperwork.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
            _historical(
                "PD-HIST-5C",
                "Claim documentation did not arrive before adjudication.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
            _historical(
                "PD-HIST-5D",
                "",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
        ],
        "expected_matches": {"PD-HIST-5A", "PD-HIST-5C"},
    },
    {
        "case_id": "similar_wording_different_denial_reasons",
        "dispute": _current(
            "PD-CURRENT-6",
            "The plan denied the professional claim because prior authorization was not received.",
            provider="North Clinic",
        ),
        "historical_disputes": [
            _historical(
                "PD-HIST-6A",
                "The service was rejected because required preapproval was absent.",
                provider="South Clinic",
            ),
            _historical(
                "PD-HIST-6B",
                "The claim was denied because required clinical records were not received.",
                claim_type="institutional",
                provider="Regional Hospital",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27447",),
                billed_amount="18000.00",
                allowed_amount="0.00",
                paid_amount="0.00",
                place_of_service="21",
            ),
            _historical(
                "PD-HIST-6C",
                "Service was denied due to ineligible coverage.",
                provider="North Clinic",
                diagnosis_codes=("S72.001",),
                procedure_codes=("27447",),
                billed_amount="300.00",
                allowed_amount="0.00",
                paid_amount="0.00",
            ),
            _historical(
                "PD-HIST-6D",
                "Printer toner replacement request.",
                claim_type=None,
                provider=None,
                service_date=None,
                billed_amount=None,
                allowed_amount=None,
                paid_amount=None,
                place_of_service=None,
                diagnosis_codes=(),
                procedure_codes=(),
                adjustments=None,
            ),
        ],
        "expected_matches": {"PD-HIST-6A"},
    },
)


def _ranking_metrics(expected_ids, ranked_ids, k=3):
    expected = set(expected_ids)
    top_k = ranked_ids[:k]
    relevant_in_top_k = sum(dispute_id in expected for dispute_id in top_k)
    precision_at_k = relevant_in_top_k / k
    recall_at_k = relevant_in_top_k / len(expected) if expected else 0.0
    reciprocal_rank = next(
        (
            1.0 / rank
            for rank, dispute_id in enumerate(ranked_ids, start=1)
            if dispute_id in expected
        ),
        0.0,
    )
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, dispute_id in enumerate(top_k, start=1)
        if dispute_id in expected
    )
    ideal_hits = min(len(expected), k)
    ideal_dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank in range(1, ideal_hits + 1)
    )
    return (
        precision_at_k,
        recall_at_k,
        reciprocal_rank,
        dcg / ideal_dcg if ideal_dcg else 0.0,
    )


class SimilarDisputeBenchmarkTests(unittest.TestCase):
    def test_synthetic_retrieval_benchmark_and_ranking_metrics(self):
        true_positive = false_positive = false_negative = 0
        returned_count = 0
        precision_at_3 = []
        recall_at_3 = []
        reciprocal_ranks = []
        ndcg_at_3 = []

        for case in BENCHMARK_CASES:
            result = find_similar_disputes(
                {
                    "dispute": case["dispute"],
                    "historical_disputes": case["historical_disputes"],
                    "reconciliation_result": {"status": "REVIEW_REQUIRED"},
                    "payment_validation_result": {"status": "REVIEW_REQUIRED"},
                    "evidence_readiness_result": {
                        "readiness_status": "REVIEW_REQUIRED"
                    },
                }
            )
            SimilarDisputeResult.model_validate(result.model_dump())
            ranked_ids = [
                item["dispute_id"]
                for item in result.similar_disputes
            ]
            expected_ids = case["expected_matches"]
            returned_ids = set(ranked_ids)
            case_tp = len(returned_ids & expected_ids)
            true_positive += case_tp
            false_positive += len(returned_ids - expected_ids)
            false_negative += len(expected_ids - returned_ids)
            returned_count += len(returned_ids)

            p_at_k, r_at_k, reciprocal_rank, ndcg = _ranking_metrics(
                expected_ids,
                ranked_ids,
            )
            precision_at_3.append(p_at_k)
            recall_at_3.append(r_at_k)
            reciprocal_ranks.append(reciprocal_rank)
            ndcg_at_3.append(ndcg)
            print(
                case["case_id"],
                "expected=",
                sorted(expected_ids),
                "ranked=",
                ranked_ids,
            )

        precision = true_positive / returned_count if returned_count else 0.0
        recall = (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 0.0
        )
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        mean = lambda values: sum(values) / len(values)

        print(
            "pairwise precision/recall/F1:",
            round(float(precision), 4),
            round(float(recall), 4),
            round(float(f1), 4),
        )
        print("P@3:", round(mean(precision_at_3), 4))
        print("R@3:", round(mean(recall_at_3), 4))
        print("MRR:", round(mean(reciprocal_ranks), 4))
        print("nDCG@3:", round(mean(ndcg_at_3), 4))
        print(
            "TP/FP/FN:",
            true_positive,
            false_positive,
            false_negative,
        )

        self.assertEqual(len(BENCHMARK_CASES), 6)
        self.assertEqual(true_positive + false_negative, 8)
        self.assertEqual((true_positive, false_positive, false_negative), (8, 0, 0))
        self.assertAlmostEqual(precision, 1.0, places=4)
        self.assertAlmostEqual(recall, 1.0, places=4)
        self.assertAlmostEqual(f1, 1.0, places=4)
        self.assertAlmostEqual(mean(precision_at_3), 0.4444, places=4)
        self.assertAlmostEqual(mean(recall_at_3), 1.0, places=4)
        self.assertAlmostEqual(mean(reciprocal_ranks), 1.0, places=4)
        self.assertAlmostEqual(mean(ndcg_at_3), 1.0, places=4)


if __name__ == "__main__":
    unittest.main()
