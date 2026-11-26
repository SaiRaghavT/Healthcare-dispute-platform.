from collections.abc import Mapping
from decimal import DecimalException
from typing import Any

from backend.app.modules.payer_preidr.services.payment_validation_service import (
    validate_payment,
)


class PaymentValidationAgent:
    """Run deterministic PY-06 payment validation."""

    def validate(
        self,
        dispute: Mapping[str, Any],
        document_result: Mapping[str, Any],
        reconciliation_result: Mapping[str, Any],
        validation_result: Mapping[str, Any],
        config: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        inputs = (
            ("dispute", dispute),
            ("document_result", document_result),
            ("reconciliation_result", reconciliation_result),
            ("validation_result", validation_result),
        )
        for name, value in inputs:
            if not isinstance(value, Mapping):
                raise ValueError(f"A valid {name} mapping is required.")

        try:
            return validate_payment(
                dispute=dispute,
                document_result=document_result,
                reconciliation_result=reconciliation_result,
                validation_result=validation_result,
                config=config,
            )
        except (DecimalException, TypeError, ValueError):
            raise ValueError("Payment validation inputs could not be processed.") from None


payment_validation_agent = PaymentValidationAgent()
