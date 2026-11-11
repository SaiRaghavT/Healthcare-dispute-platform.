
from decimal import Decimal


class FinancialValidator:

    def validate_eob(self, metadata: dict) -> dict:

        issues = []

        billed = metadata.get("billed_amount")
        allowed = metadata.get("allowed_amount")
        paid = metadata.get("paid_amount")
        patient_responsibility = metadata.get(
            "patient_responsibility"
        )

        # Check for missing financial fields
        financial_fields = {
            "billed_amount": billed,
            "allowed_amount": allowed,
            "paid_amount": paid,
            "patient_responsibility": patient_responsibility,
        }

        for field, value in financial_fields.items():
            if value is None:
                issues.append({
                    "field": field,
                    "issue": "MISSING_VALUE",
                    "message": f"{field} is missing."
                })

        # Stop reconciliation if required values are missing
        if any(value is None for value in financial_fields.values()):
            return {
                "is_valid": False,
                "validation_status": "INCOMPLETE",
                "issues": issues,
                "reconciliation": None,
            }

        # Ensure financial values are Decimal
        for field, value in financial_fields.items():
            if not isinstance(value, Decimal):
                raise TypeError(
                    f"{field} must be a Decimal value."
                )

        # Check for negative amounts
        for field, value in financial_fields.items():
            if value < Decimal("0"):
                issues.append({
                    "field": field,
                    "issue": "NEGATIVE_AMOUNT",
                    "message": f"{field} cannot be negative."
                })

        # Check financial relationships
        if billed > 0 and allowed > billed:
            issues.append({
                "field": "allowed_amount",
                "issue": "ALLOWED_EXCEEDS_BILLED",
                "message": "Allowed amount exceeds billed amount."
            })

        if allowed >= 0:
            expected_total = paid + patient_responsibility

            difference = allowed - expected_total

            reconciliation = {
                "allowed_amount": allowed,
                "paid_plus_patient_responsibility": expected_total,
                "difference": difference,
                "reconciles": difference == Decimal("0"),
            }

            if difference != Decimal("0"):
                issues.append({
                    "field": "financial_reconciliation",
                    "issue": "RECONCILIATION_MISMATCH",
                    "message": (
                        "Paid amount plus patient responsibility "
                        "does not equal allowed amount."
                    )
                })
        else:
            reconciliation = None

        return {
            "is_valid": len(issues) == 0,
            "validation_status": (
                "VALID" if len(issues) == 0 else "REVIEW_REQUIRED"
            ),
            "issues": issues,
            "reconciliation": reconciliation,
        }
