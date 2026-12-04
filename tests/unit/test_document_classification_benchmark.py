import re
import unittest

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.metrics.pairwise import cosine_similarity

from backend.app.modules.payer_preidr.services.document_classification_service import (
    DOCUMENT_TRAINING_CORPUS,
    classify_document,
)


SYNTHETIC_DOCUMENT_BENCHMARK = (
    (
        "EOB",
        "Health benefits statement for a service: submitted charge $2,400; eligible "
        "plan amount $1,850; insurer paid $1,700; subscriber owes $150 after deductible.",
        "representative",
    ),
    (
        "EOB",
        "Coverage adjudication detail lists billed $730, recognized by the health "
        "plan at $510, member share $40, and payment to clinic $470.",
        "representative",
    ),
    (
        "EOB",
        "Patient cost notice: non-covered amount $60, co-insurance $20, carrier "
        "contribution $320 against $400 billed.",
        "representative",
    ),
    (
        "ERA",
        "Payer 835 transaction: CLP claim status, CARC 45 adjustment, RARC remark, "
        "and EFT trace 8820.",
        "representative",
    ),
    (
        "ERA",
        "Provider settlement advice lists adjudication codes, an adjustment segment, "
        "and ACH remittance trace 87731.",
        "representative",
    ),
    (
        "ERA",
        "Billing office received a batch payment transaction with reversal details, "
        "payer reference, and electronic transfer amount.",
        "representative",
    ),
    (
        "CLAIM_FORM",
        "HCFA professional insurance submission uses CMS-1500 boxes, service "
        "location POS 11, diagnosis pointer, charge, and rendering NPI.",
        "representative",
    ),
    (
        "CLAIM_FORM",
        "Facility billing record UB-04 lists revenue codes, admission type, "
        "attending clinician, and line-item charges.",
        "representative",
    ),
    (
        "CLAIM_FORM",
        "New patient insurance submission records subscriber, policy, service units, "
        "procedure, and total charge.",
        "representative",
    ),
    (
        "MEDICAL_RECORD",
        "Inpatient chart includes admission history, prior illnesses, allergies, "
        "examination, diagnostic imaging, and discharge diagnosis.",
        "representative",
    ),
    (
        "MEDICAL_RECORD",
        "Longitudinal patient chart contains operative history, medication list, "
        "laboratory findings, and discharge summary.",
        "representative",
    ),
    (
        "MEDICAL_RECORD",
        "Emergency department record documents symptoms, examination, test results, "
        "clinical course, and discharge instructions.",
        "representative",
    ),
    (
        "CLINICAL_NOTES",
        "Office visit SOAP entry: subjective complaint, objective findings, "
        "clinician impression, and follow-up treatment plan.",
        "representative",
    ),
    (
        "CLINICAL_NOTES",
        "Daily progress record describes interval symptoms, physical findings, "
        "assessment, next steps, and medication adjustment.",
        "representative",
    ),
    (
        "CLINICAL_NOTES",
        "Outpatient consultation note records presenting complaint, examination, "
        "clinical impression, and planned therapy.",
        "representative",
    ),
    (
        "APPEAL_LETTER",
        "We request second-level review of the adverse coverage determination and "
        "ask the plan to reverse nonpayment after considering the clinical justification.",
        "representative",
    ),
    (
        "APPEAL_LETTER",
        "Formal grievance challenges the insurer's denial of this billed service "
        "and seeks reconsideration under the coverage terms.",
        "representative",
    ),
    (
        "APPEAL_LETTER",
        "The provider submits a written dispute of the rejected claim and asks the "
        "payer to overturn the adverse decision.",
        "representative",
    ),
    (
        "UNKNOWN",
        "Quarterly facilities budget lists printer leases, office furniture "
        "purchases, and building maintenance expenses.",
        "unknown",
    ),
    (
        "UNKNOWN",
        "A payment and adjustment summary mentions a diagnosis and patient history "
        "but provides no document title or clear purpose.",
        "ambiguous",
    ),
    (
        "UNKNOWN",
        "Claim ID 44392; amount 700; account activity.",
        "incomplete",
    ),
    (
        "UNKNOWN",
        "Residential repair invoice for roof replacement, materials, labor, and "
        "municipal inspection fee.",
        "unknown",
    ),
    (
        "UNKNOWN",
        "Cafeteria weekly menu and staff parking schedule for the downtown office.",
        "unknown",
    ),
    (
        "UNKNOWN",
        "A brief note says 'review requested' without identifying a healthcare "
        "claim, document type, or payer action.",
        "incomplete",
    ),
)

BENCHMARK_LABELS = (
    "APPEAL_LETTER",
    "CLAIM_FORM",
    "CLINICAL_NOTES",
    "EOB",
    "ERA",
    "MEDICAL_RECORD",
    "UNKNOWN",
)

BASELINE_CONFUSION_MATRIX = (
    (3, 0, 0, 0, 0, 0, 0),
    (0, 2, 0, 0, 0, 0, 1),
    (0, 0, 3, 0, 0, 0, 0),
    (0, 0, 0, 3, 0, 0, 0),
    (0, 0, 0, 0, 2, 0, 1),
    (0, 0, 0, 0, 0, 3, 0),
    (0, 1, 0, 0, 0, 1, 4),
)


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


class DocumentClassificationBenchmarkTests(unittest.TestCase):
    def test_independent_synthetic_benchmark_metrics(self):
        benchmark_texts = [text for _, text, _ in SYNTHETIC_DOCUMENT_BENCHMARK]
        expected = [label for label, _, _ in SYNTHETIC_DOCUMENT_BENCHMARK]
        training_texts = [text for text, _ in DOCUMENT_TRAINING_CORPUS]
        training_normalized = {_normalize(text) for text in training_texts}

        self.assertEqual(len(SYNTHETIC_DOCUMENT_BENCHMARK), 24)
        self.assertEqual(set(expected), set(BENCHMARK_LABELS))
        self.assertFalse(
            any(_normalize(text) in training_normalized for text in benchmark_texts)
        )
        vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            sublinear_tf=True,
            lowercase=True,
            token_pattern=r"(?u)\b\w+\b",
        )
        training_matrix = vectorizer.fit_transform(training_texts)
        benchmark_matrix = vectorizer.transform(benchmark_texts)
        max_training_similarity = cosine_similarity(
            benchmark_matrix,
            training_matrix,
        ).max()
        self.assertLess(float(max_training_similarity), 0.70)

        results = [classify_document(text) for text in benchmark_texts]
        predicted = [result.document_type for result in results]
        matrix = confusion_matrix(expected, predicted, labels=BENCHMARK_LABELS)
        report = classification_report(
            expected,
            predicted,
            labels=BENCHMARK_LABELS,
            output_dict=True,
            zero_division=0,
        )

        self.assertEqual(
            tuple(tuple(int(value) for value in row) for row in matrix),
            BASELINE_CONFUSION_MATRIX,
        )
        self.assertAlmostEqual(report["macro avg"]["f1-score"], 0.8558, places=4)
        self.assertAlmostEqual(report["weighted avg"]["f1-score"], 0.8321, places=4)
        self.assertEqual(sum(result.review_required for result in results), 24)
        self.assertEqual(results[19].document_type, "MEDICAL_RECORD")
        self.assertTrue(results[19].review_required)

        print(
            classification_report(
                expected,
                predicted,
                labels=BENCHMARK_LABELS,
                zero_division=0,
                digits=4,
            )
        )
        print("Confusion matrix labels:", BENCHMARK_LABELS)
        print(matrix)
        print("Maximum benchmark-to-training TF-IDF cosine:", max_training_similarity)
        print("Documents requiring manual review:", sum(result.review_required for result in results))


if __name__ == "__main__":
    unittest.main()
