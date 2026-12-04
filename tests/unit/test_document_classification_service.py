import unittest
from unittest.mock import patch

from sklearn.metrics import classification_report
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from backend.app.modules.payer_preidr.services.document_classification_service import (
    DOCUMENT_TRAINING_CORPUS,
    classify_document,
    classify_document_keywords,
    get_ml_classifier,
    MLDocumentClassifier,
)


class DocumentClassificationTests(unittest.TestCase):

    def test_classifies_eob(self):
        result = classify_document(
            "Explanation of Benefits. Allowed amount and patient responsibility."
        )

        self.assertEqual(result.document_type, "EOB")
        self.assertEqual(result.status, "CLASSIFIED")

    def test_classifies_era(self):
        result = classify_document(
            "Electronic Remittance Advice and claim adjustment reason."
        )

        self.assertEqual(result.document_type, "ERA")

    def test_classifies_claim_form(self):
        result = classify_document(
            "Claim form with claim number and billed amount."
        )

        self.assertEqual(result.document_type, "CLAIM_FORM")

    def test_classifies_medical_record(self):
        result = classify_document(
            "Medical record containing patient history and diagnosis."
        )

        self.assertEqual(result.document_type, "MEDICAL_RECORD")

    def test_classifies_clinical_notes(self):
        result = classify_document(
            "Clinical notes containing assessment and plan."
        )

        self.assertEqual(result.document_type, "CLINICAL_NOTES")

    def test_classifies_appeal_letter(self):
        result = classify_document(
            "Appeal letter requesting reconsideration of denial."
        )

        self.assertEqual(result.document_type, "APPEAL_LETTER")

    def test_unknown_document_needs_review(self):
        result = classify_document("General unrelated document.")

        self.assertEqual(result.document_type, "UNKNOWN")
        self.assertEqual(result.status, "NEEDS_REVIEW")

    def test_rejects_empty_text(self):
        with self.assertRaises(ValueError):
            classify_document("")

    # --- New ML & Fallback Tests ---

    def test_ml_classification_returns_uncalibrated_model_probabilities(self):
        result = classify_document(
            "Explanation of benefits statement showing allowed amount and patient responsibility."
        )

        self.assertEqual(result.document_type, "EOB")
        self.assertEqual(result.method, "ML")
        self.assertFalse(result.calibrated)
        self.assertGreaterEqual(result.confidence, 0.5)
        self.assertIsInstance(result.class_probabilities, dict)
        self.assertIn("EOB", result.class_probabilities)
        self.assertAlmostEqual(
            sum(result.class_probabilities.values()),
            1.0,
            delta=0.05,
        )

    def test_tfidf_logistic_regression_cross_validation_metrics(self):
        classifier = get_ml_classifier()
        if classifier is None or not classifier.is_available:
            self.skipTest("scikit-learn classifier is unavailable")

        texts, labels = zip(*DOCUMENT_TRAINING_CORPUS)
        predictions = cross_val_predict(
            classifier._pipeline,
            texts,
            labels,
            cv=StratifiedKFold(n_splits=3, shuffle=True, random_state=17),
        )
        report = classification_report(
            labels,
            predictions,
            output_dict=True,
            zero_division=0,
        )

        self.assertGreaterEqual(report["macro avg"]["precision"], 0.70)
        self.assertGreaterEqual(report["macro avg"]["recall"], 0.70)
        self.assertGreaterEqual(report["macro avg"]["f1-score"], 0.70)
        self.assertGreaterEqual(report["accuracy"], 0.70)

    def test_classification_confidence_threshold_routing(self):
        # Setting an impossible confidence threshold routes to manual review
        result = classify_document(
            "Explanation of benefits allowed amount",
            confidence_threshold=1.01,
        )

        self.assertTrue(result.review_required)
        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(any("confidence" in r.lower() for r in result.review_reasons))

    def test_force_fallback_to_keywords(self):
        result = classify_document(
            "Explanation of Benefits. Allowed amount and patient responsibility.",
            force_fallback=True,
        )

        self.assertEqual(result.document_type, "EOB")
        self.assertEqual(result.method, "KEYWORD_FALLBACK")
        self.assertFalse(result.calibrated)

    def test_model_unavailable_fallback(self):
        with patch(
            "backend.app.modules.payer_preidr.services.document_classification_service.get_ml_classifier",
            return_value=None,
        ):
            result = classify_document(
                "Electronic Remittance Advice and claim adjustment reason."
            )

            self.assertEqual(result.document_type, "ERA")
            self.assertEqual(result.method, "KEYWORD_FALLBACK")

    def test_unknown_document_manual_review_reasons(self):
        result = classify_document(
            "Random cafeteria menu items and parking permits."
        )

        self.assertEqual(result.document_type, "UNKNOWN")
        self.assertTrue(result.review_required)
        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(len(result.review_reasons) > 0)


if __name__ == "__main__":
    unittest.main()
