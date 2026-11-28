import re

from langchain_core.documents import Document


class DocumentClassifier:

    DOCUMENT_PATTERNS = {

        "EOB": [
            "explanation of benefits",
            "patient responsibility",
            "claim summary",
            "benefits statement",
            "amount you may owe",
        ],

        "ERA": [
            "electronic remittance advice",
            "payer remittance advice",
            "remittance advice",
            "835",
            "claim adjustment reason code",
            "provider level adjustment",
            "service payment information",
            "claim-level service adjudication",
            "payer control",
        ],

        "MEDICAL_RECORD": [
            "history of present illness",
            "physical examination",
            "assessment and plan",
            "clinical notes",
            "diagnosis",
            "treatment plan",
            "medication history",
        ],

        "CONTRACT": [
            "provider agreement",
            "reimbursement rate",
            "fee schedule",
            "contract effective date",
            "contract termination",
            "participating provider",
        ],

        "IDR_NOTICE": [
            "federal independent dispute resolution",
            "independent dispute resolution",
            "notice of initiation",
            "open negotiation period",
            "certified idr entity",
            "qualifying payment amount",
        ],

        "CLAIM_FORM": [
            "cms-1500",
            "ub-04",
            "type of bill",
            "place of service",
            "rendering provider",
            "billing provider",
        ],

        "CORRESPONDENCE": [
            "dear provider",
            "regarding your claim",
            "payer correspondence",
            "notice of determination",
            "appeal determination",
        ],
    }

    def classify(self, documents: list[Document]) -> dict:
        if not documents:
            raise ValueError("No document content provided.")

        full_text = "\n".join(
            document.page_content
            for document in documents
        )
        normalized_text = re.sub(r"\s+", " ", full_text.lower())

        if not normalized_text.strip():
            return self._unknown_result()

        scores = {}
        matched_keywords = {}

        for category, keywords in self.DOCUMENT_PATTERNS.items():
            matches = [
                keyword
                for keyword in keywords
                if re.search(
                    r"(?<!\w)" + re.escape(keyword.lower()) + r"(?!\w)",
                    normalized_text,
                )
            ]

            scores[category] = len(matches)
            matched_keywords[category] = matches

        best_score = max(scores.values())

        if best_score == 0:
            return self._unknown_result()

        top_candidates = [
            category
            for category, score in scores.items()
            if score == best_score
        ]

        # Handle ambiguous classifications
        if len(top_candidates) > 1:
            return {
                "document_type": "OTHER",
                "confidence": 0.0,
                "classification_method": "RULE_BASED",
                "matched_keywords": [],
                "scores": scores,
                "top_candidates": top_candidates,
                "requires_review": True,
            }

        best_category = top_candidates[0]

        confidence = min(best_score / 4, 1.0)

        return {
            "document_type": best_category,
            "confidence": round(confidence, 2),
            "classification_method": "RULE_BASED",
            "matched_keywords": matched_keywords[best_category],
            "scores": scores,
            "top_candidates": top_candidates,
            "requires_review": confidence < 0.5,
        }

    def _unknown_result(self) -> dict:

        return {
            "document_type": "OTHER",
            "confidence": 0.0,
            "classification_method": "RULE_BASED",
            "matched_keywords": [],
            "scores": {},
            "requires_review": True,
        }