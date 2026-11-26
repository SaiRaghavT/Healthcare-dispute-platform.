
import re
from decimal import Decimal, InvalidOperation


class MetadataExtractor:

    # Patterns used to identify EOB fields
    PATTERNS = {
        "claim_number": (
            r"Claim\s*(?:Number|No\.?|#)\s*[:#]?\s*"
            r"([A-Z0-9-]+)"
        ),

        "date_of_service": (
            r"Date\s+of\s+Service\s*[:#]?\s*"
            r"(\d{4}-\d{2}-\d{2}|\d{2}[/-]\d{2}[/-]\d{4})"
        ),

        "billed_amount": (
            r"Billed\s+Amount\s*[:=]?\s*\$?\s*"
            r"([\d,]+(?:\.\d{1,2})?|\(\s*[\d,]+(?:\.\d{1,2})?\s*\))"
        ),

        "allowed_amount": (
            r"Allowed\s+Amount\s*[:=]?\s*\$?\s*"
            r"([\d,]+(?:\.\d{1,2})?|\(\s*[\d,]+(?:\.\d{1,2})?\s*\))"
        ),

        "paid_amount": (
            r"Paid\s+Amount\s*[:=]?\s*\$?\s*"
            r"([\d,]+(?:\.\d{1,2})?|\(\s*[\d,]+(?:\.\d{1,2})?\s*\))"
        ),

        "patient_responsibility": (
            r"Patient\s+Responsibility\s*[:=]?\s*\$?\s*"
            r"([\d,]+(?:\.\d{1,2})?|\(\s*[\d,]+(?:\.\d{1,2})?\s*\))"
        ),
    }

    FINANCIAL_FIELDS = {
        "billed_amount",
        "allowed_amount",
        "paid_amount",
        "patient_responsibility",
    }

    def extract_eob_metadata(self, text: str) -> dict:

        if not isinstance(text, str):
            raise TypeError("Document text must be a string.")

        metadata = {
            "claim_number": None,
            "date_of_service": None,
            "billed_amount": None,
            "allowed_amount": None,
            "paid_amount": None,
            "patient_responsibility": None,
        }

        extraction_details = {}

        for field, pattern in self.PATTERNS.items():

            match = re.search(
                pattern,
                text,
                re.IGNORECASE,
            )

            if not match:
                extraction_details[field] = {
                    "extracted": False,
                    "confidence": 0.0,
                }
                continue

            value = match.group(1).strip()

            if field in self.FINANCIAL_FIELDS:
                value = self._parse_amount(value)

            metadata[field] = value

            extraction_details[field] = {
                "extracted": True,
                "confidence": 1.0,
            }

        return {
            "document_type": "EOB",
            "metadata": metadata,
            "extraction_details": extraction_details,
            "requires_review": any(
                value is None for value in metadata.values()
            ),
        }

    @staticmethod
    def _parse_amount(value: str) -> Decimal:

        value = value.replace(",", "").strip()

        # Parentheses represent a negative financial amount.
        if value.startswith("(") and value.endswith(")"):
            value = "-" + value[1:-1].strip()

        try:
            return Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(
                f"Invalid financial amount: {value}"
            ) from exc
