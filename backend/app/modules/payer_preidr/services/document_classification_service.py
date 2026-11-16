from dataclasses import dataclass, field
from typing import Optional
import logging

try:
    import numpy as np
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False

logger = logging.getLogger(__name__)

# Configurable classification thresholds
DEFAULT_CONFIDENCE_THRESHOLD = 0.55
FALLBACK_REVIEW_THRESHOLD = 0.34
AMBIGUITY_MARGIN_THRESHOLD = 0.10
KEYWORD_OVERRIDE_THRESHOLD = 0.90

DOCUMENT_KEYWORDS = {
    "EOB": [
        "explanation of benefits",
        "allowed amount",
        "patient responsibility",
        "amount paid",
    ],
    "ERA": [
        "electronic remittance advice",
        "claim adjustment reason",
        "remittance advice",
        "payment information",
    ],
    "CLAIM_FORM": [
        "claim form",
        "claim number",
        "place of service",
        "billed amount",
    ],
    "MEDICAL_RECORD": [
        "medical record",
        "patient history",
        "clinical findings",
        "diagnosis",
    ],
    "CLINICAL_NOTES": [
        "clinical notes",
        "assessment and plan",
        "chief complaint",
        "progress notes",
    ],
    "APPEAL_LETTER": [
        "appeal",
        "request for reconsideration",
        "dispute the denial",
        "appeal decision",
    ],
}
DOCUMENT_TITLE_KEYWORDS = {
    "EOB": ("explanation of benefits",),
    "ERA": ("electronic remittance advice",),
    "CLAIM_FORM": ("claim form", "cms-1500", "ub-04", "hcfa"),
    "MEDICAL_RECORD": ("medical record",),
    "CLINICAL_NOTES": ("clinical notes", "soap note"),
    "APPEAL_LETTER": ("appeal letter", "grievance"),
}

DOCUMENT_TRAINING_CORPUS = [
    # EOB: Explanation of Benefits
    ("Explanation of Benefits allowed amount patient responsibility amount paid deductible coinsurance copay", "EOB"),
    ("EOB statement total billed allowed fee schedule patient copay payment voucher member responsibility", "EOB"),
    ("Health plan explanation of benefits contractual allowance member liability non covered charges", "EOB"),
    ("EOB summary covered charges disallowed amount copayment insurer payment adjudication remark", "EOB"),
    ("Explanation of Benefits. Allowed amount and patient responsibility.", "EOB"),
    ("Explanation of Benefits claim adjudication details allowed amount and patient payment.", "EOB"),
    
    # ERA: Electronic Remittance Advice (835)
    ("Electronic Remittance Advice ERA claim adjustment reason code CARC 835 remittance advice remark code RARC", "ERA"),
    ("835 electronic remittance advice payment advice claim adjustment remark code RARC provider payment check", "ERA"),
    ("Remittance advice electronic remittance payment information check EFT detail payment advice", "ERA"),
    ("Electronic remittance notification payer claim control remittance voucher transaction handling code", "ERA"),
    ("Electronic Remittance Advice and claim adjustment reason.", "ERA"),
    ("ERA remittance voucher 835 transaction electronic remittance advice payment advice.", "ERA"),
    
    # CLAIM_FORM: CMS-1500, UB-04, general claim form
    ("Claim form with claim number and billed amount place of service CMS-1500 HCFA", "CLAIM_FORM"),
    ("Health insurance claim form CMS-1500 UB-04 diagnosis pointer charges billing provider NPI", "CLAIM_FORM"),
    ("Standard medical claim form claim number patient account provider NPI billed amount total charge", "CLAIM_FORM"),
    ("UB-04 hospital claim form revenue code bill type attending physician form locator", "CLAIM_FORM"),
    ("Claim form with claim number and billed amount.", "CLAIM_FORM"),
    ("CMS-1500 Health Insurance Claim Form claim number place of service billed amount.", "CLAIM_FORM"),
    
    # MEDICAL_RECORD: Inpatient/outpatient medical chart
    ("Medical record containing patient history and diagnosis physical examination admission history", "MEDICAL_RECORD"),
    ("Inpatient medical record discharge summary clinical findings admission diagnosis diagnostic imaging", "MEDICAL_RECORD"),
    ("Hospital medical record chart past medical history review of systems vital signs allergy list", "MEDICAL_RECORD"),
    ("Medical record documentation pathology report diagnostic evaluation past surgical history", "MEDICAL_RECORD"),
    ("Medical record containing patient history and diagnosis.", "MEDICAL_RECORD"),
    ("Hospital patient medical record discharge documentation diagnostic findings.", "MEDICAL_RECORD"),
    
    # CLINICAL_NOTES: Clinical progress notes, SOAP notes
    ("Clinical notes containing assessment and plan chief complaint progress notes subjective objective", "CLINICAL_NOTES"),
    ("Clinic SOAP note subjective objective assessment and plan progress note physical exam findings", "CLINICAL_NOTES"),
    ("Physician clinical notes progress notes vital signs treatment plan encounter physician signature", "CLINICAL_NOTES"),
    ("Clinical progress notes follow up evaluation patient consultation assessment therapeutic plan", "CLINICAL_NOTES"),
    ("Clinical notes containing assessment and plan.", "CLINICAL_NOTES"),
    ("Outpatient clinical notes chief complaint clinical impression assessment and plan.", "CLINICAL_NOTES"),
    
    # APPEAL_LETTER: Dispute / Reconsideration / Grievance letters
    ("Appeal letter requesting reconsideration of denial dispute the denial decision independent dispute resolution", "APPEAL_LETTER"),
    ("Formal dispute letter appeal of claim denial request for reconsideration IDR payer dispute notice", "APPEAL_LETTER"),
    ("Provider appeal notice disputing adverse benefit determination medical necessity overturn denial", "APPEAL_LETTER"),
    ("Grievance and appeal letter dispute non-payment under No Surprises Act certified IDR entity", "APPEAL_LETTER"),
    ("Appeal letter requesting reconsideration of denial.", "APPEAL_LETTER"),
    ("Notice of dispute and formal appeal request for reconsideration of denied claim.", "APPEAL_LETTER"),
    
    # UNKNOWN: Out-of-scope non-medical / unrelated documents
    ("General invoice for office supplies hardware purchase and printer cartridges commercial order", "UNKNOWN"),
    ("Employee handbook parking instructions cafeteria lunch schedule human resources policy", "UNKNOWN"),
    ("Corporate quarterly report earnings release dividend distribution shareholder meeting", "UNKNOWN"),
    ("General unrelated document.", "UNKNOWN"),
    ("General unrelated document containing random text with no claim details.", "UNKNOWN"),
    ("Website terms of service privacy policy cookie notice end user license agreement", "UNKNOWN"),
    ("Software development release notes bug fixes and deployment schedule.", "UNKNOWN"),
]


@dataclass(frozen=True)
class ClassificationResult:
    document_type: str
    confidence: float
    matched_keywords: tuple[str, ...]
    status: str
    method: str = "KEYWORD"
    class_probabilities: dict[str, float] = field(default_factory=dict)
    review_required: bool = False
    review_reasons: tuple[str, ...] = ()
    calibrated: bool = False


class MLDocumentClassifier:
    """
    TF-IDF n-gram and multinomial Logistic Regression document classifier.

    Logistic Regression probabilities are uncalibrated model scores.
    """

    def __init__(self):
        self._pipeline: Optional[Pipeline] = None
        self._is_trained: bool = False
        self._classes: list[str] = []
        self._train()

    def _train(self) -> None:
        if not SKLEARN_AVAILABLE:
            logger.warning("scikit-learn is not available; ML classifier disabled.")
            return

        try:
            texts, labels = zip(*DOCUMENT_TRAINING_CORPUS)
            pipeline = Pipeline([
                (
                    "tfidf",
                    TfidfVectorizer(
                        ngram_range=(1, 2),
                        sublinear_tf=True,
                        lowercase=True,
                        token_pattern=r"(?u)\b\w+\b",
                    ),
                ),
                (
                    "clf",
                    LogisticRegression(
                        C=5.0,
                        max_iter=300,
                        solver="lbfgs",
                    ),
                ),
            ])
            pipeline.fit(texts, labels)
            self._pipeline = pipeline
            self._classes = list(pipeline.classes_)
            self._is_trained = True
        except Exception as exc:
            logger.error("Failed to train ML document classifier: %s", exc)
            self._is_trained = False

    @property
    def is_available(self) -> bool:
        return self._is_trained and self._pipeline is not None

    def predict(self, text: str) -> tuple[str, float, dict[str, float]]:
        """
        Predict a document category and return uncalibrated model probabilities.
        """
        if not self.is_available:
            raise RuntimeError("ML Document Classifier is not available.")

        probabilities = self._pipeline.predict_proba([text])[0]
        prob_dict = {
            cls_name: round(float(prob), 4)
            for cls_name, prob in zip(self._classes, probabilities)
        }

        best_idx = int(np.argmax(probabilities))
        best_class = self._classes[best_idx]
        best_conf = round(float(probabilities[best_idx]), 2)

        return best_class, best_conf, prob_dict


# Singleton ML Classifier instance (loaded once and reused)
_classifier_instance: Optional[MLDocumentClassifier] = None


def get_ml_classifier() -> Optional[MLDocumentClassifier]:
    global _classifier_instance
    if _classifier_instance is None:
        _classifier_instance = MLDocumentClassifier()
    return _classifier_instance


def classify_document_keywords(text: str) -> ClassificationResult:
    """
    Keyword-based fallback classifier.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Document text cannot be empty.")

    normalized_text = text.casefold()
    scores: dict[str, list[str]] = {}

    for doc_type, keywords in DOCUMENT_KEYWORDS.items():
        matched = [kw for kw in keywords if kw in normalized_text]
        scores[doc_type] = matched

    weighted_scores = {
        doc_type: sum(
            2 if keyword in DOCUMENT_TITLE_KEYWORDS.get(doc_type, ()) else 1
            for keyword in matches
        )
        for doc_type, matches in scores.items()
    }
    best_count = max(weighted_scores.values())
    best_type = next(
        doc_type
        for doc_type, score in weighted_scores.items()
        if score == best_count
    )
    matched_keywords = scores[best_type]
    ambiguous = sum(score == best_count for score in weighted_scores.values()) > 1

    if not matched_keywords:
        return ClassificationResult(
            document_type="UNKNOWN",
            confidence=0.0,
            matched_keywords=(),
            status="NEEDS_REVIEW",
            method="KEYWORD_FALLBACK",
            review_required=True,
            review_reasons=("No matching document keywords detected",),
            calibrated=False,
        )

    confidence = min(best_count / 3, 1.0)
    status = (
        "CLASSIFIED"
        if confidence >= FALLBACK_REVIEW_THRESHOLD and not ambiguous
        else "NEEDS_REVIEW"
    )
    review_req = status == "NEEDS_REVIEW"
    review_reasons = []
    if confidence < FALLBACK_REVIEW_THRESHOLD:
        review_reasons.append("Low keyword match confidence")
    if ambiguous:
        review_reasons.append("Keyword matches are ambiguous across document types")

    return ClassificationResult(
        document_type=best_type,
        confidence=round(confidence, 2),
        matched_keywords=tuple(matched_keywords),
        status=status,
        method="KEYWORD_FALLBACK",
        review_required=review_req,
        review_reasons=tuple(review_reasons),
        calibrated=False,
    )


def classify_document(
    text: str,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    force_fallback: bool = False,
) -> ClassificationResult:
    """
    Intelligent Document Classification with ML model and deterministic keyword fallback.

    Args:
        text: Raw or preprocessed document text.
        confidence_threshold: Minimum confidence score to accept ML prediction.
        force_fallback: If True, bypasses ML and executes keyword classification.

    Returns:
        ClassificationResult with predicted document type, confidence, and metadata.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Document text cannot be empty.")

    # Calculate matched keywords for backward compatibility and transparency
    normalized_text = text.casefold()
    all_matched_keywords: list[str] = []
    for keywords in DOCUMENT_KEYWORDS.values():
        for kw in keywords:
            if kw in normalized_text:
                all_matched_keywords.append(kw)

    # 1. Attempt ML Classification
    if not force_fallback:
        try:
            classifier = get_ml_classifier()
            if classifier and classifier.is_available:
                predicted_type, confidence, prob_dict = classifier.predict(text)

                # Keywords specifically matching the predicted class
                class_keywords = tuple(
                    kw for kw in DOCUMENT_KEYWORDS.get(predicted_type, [])
                    if kw in normalized_text
                )

                # Route uncertain predictions or UNKNOWN to manual review
                is_unknown = predicted_type == "UNKNOWN"
                is_low_confidence = confidence < confidence_threshold
                top_probabilities = sorted(prob_dict.values(), reverse=True)
                is_ambiguous = (
                    len(top_probabilities) > 1
                    and top_probabilities[0] - top_probabilities[1]
                    < AMBIGUITY_MARGIN_THRESHOLD
                )

                if is_ambiguous:
                    keyword_result = classify_document_keywords(text)
                    keyword_match = keyword_result.document_type != "UNKNOWN"
                    if (
                        keyword_match
                        and not keyword_result.review_required
                        and keyword_result.confidence
                        >= max(KEYWORD_OVERRIDE_THRESHOLD, confidence_threshold)
                    ):
                        return ClassificationResult(
                            document_type=keyword_result.document_type,
                            confidence=keyword_result.confidence,
                            matched_keywords=keyword_result.matched_keywords,
                            status="CLASSIFIED",
                            method="KEYWORD_FALLBACK",
                            class_probabilities=prob_dict,
                            review_required=False,
                            review_reasons=(),
                            calibrated=False,
                        )
                    return ClassificationResult(
                        document_type=(
                            keyword_result.document_type
                            if keyword_match
                            else predicted_type
                        ),
                        confidence=(
                            keyword_result.confidence
                            if keyword_match
                            else confidence
                        ),
                        matched_keywords=(
                            keyword_result.matched_keywords
                            if keyword_match
                            else class_keywords or tuple(all_matched_keywords)
                        ),
                        status="NEEDS_REVIEW",
                        method=(
                            "KEYWORD_FALLBACK" if keyword_match else "ML"
                        ),
                        class_probabilities=prob_dict,
                        review_required=True,
                        review_reasons=(
                            "Top model classes have insufficient score separation",
                        ),
                        calibrated=False,
                    )

                if is_unknown or is_low_confidence:
                    # Check if keyword fallback has a strong signal
                    kw_result = classify_document_keywords(text)
                    if (
                        kw_result.document_type != "UNKNOWN"
                        and kw_result.confidence >= confidence_threshold
                        and not kw_result.review_required
                    ):
                        return ClassificationResult(
                            document_type=kw_result.document_type,
                            confidence=kw_result.confidence,
                            matched_keywords=kw_result.matched_keywords,
                            status="CLASSIFIED",
                            method="KEYWORD_FALLBACK",
                            class_probabilities=prob_dict,
                            review_required=False,
                            review_reasons=(),
                            calibrated=False,
                        )

                    # Otherwise route to manual review
                    review_reasons = []
                    if is_unknown:
                        review_reasons.append("Document classified as UNKNOWN category")
                    if is_low_confidence:
                        review_reasons.append(
                            f"Classification confidence ({confidence:.2f}) below threshold ({confidence_threshold:.2f})"
                        )

                    return ClassificationResult(
                        document_type=predicted_type,
                        confidence=confidence,
                        matched_keywords=class_keywords or tuple(all_matched_keywords),
                        status="NEEDS_REVIEW",
                        method="ML",
                        class_probabilities=prob_dict,
                        review_required=True,
                        review_reasons=tuple(review_reasons),
                        calibrated=False,
                    )

                return ClassificationResult(
                    document_type=predicted_type,
                    confidence=confidence,
                    matched_keywords=class_keywords or tuple(all_matched_keywords),
                    status="CLASSIFIED",
                    method="ML",
                    class_probabilities=prob_dict,
                    review_required=False,
                    review_reasons=(),
                    calibrated=False,
                )

        except Exception as exc:
            logger.warning(
                "ML classification failed (%s); invoking keyword fallback.", exc
            )

    # 2. Fallback to Keyword Classification
    return classify_document_keywords(text)
