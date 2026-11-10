
import re

from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult,
    ReferenceIssue,
)


CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


def validate_claim_business_rules(
    claim: NormalizedClaim,
) -> BusinessValidationResult:
    """
    Validate business-level consistency and completeness.

    This validator does not calculate reimbursement, determine
    underpayment, or make federal IDR eligibility decisions.
    """

    errors: list[ReferenceIssue] = []
    warnings: list[ReferenceIssue] = []

    def add_error(code: str, field: str, message: str) -> None:
        errors.append(
            ReferenceIssue(
                code=code,
                field=field,
                message=message,
            )
        )

    def add_warning(code: str, field: str, message: str) -> None:
        warnings.append(
            ReferenceIssue(
                code=code,
                field=field,
                message=message,
            )
        )

    # Source identification
    if not claim.source_system.strip():
        add_error(
            "MISSING_SOURCE_SYSTEM",
            "source_system",
            "Source system cannot be blank",
        )

    if not claim.source_claim_id.strip():
        add_error(
            "MISSING_CLAIM_ID",
            "source_claim_id",
            "Source claim identifier cannot be blank",
        )

    # Claim-level completeness
    if not claim.claim_type:
        add_warning(
            "MISSING_CLAIM_TYPE",
            "claim_type",
            "Claim type was not supplied by the source",
        )

    if not claim.claim_status:
        add_warning(
            "MISSING_CLAIM_STATUS",
            "claim_status",
            "Claim status was not supplied by the source",
        )

    if claim.claim_created_date is None:
        add_warning(
            "MISSING_CLAIM_CREATED_DATE",
            "claim_created_date",
            "Claim creation date was not supplied",
        )

    # Line-level validation
    if not claim.lines:
        add_error(
            "EMPTY_CLAIM_LINES",
            "lines",
            "A claim must contain at least one line item",
        )

    line_numbers = [line.line_number for line in claim.lines]

    if len(line_numbers) != len(set(line_numbers)):
        add_error(
            "DUPLICATE_LINE_NUMBERS",
            "lines",
            "Claim line numbers must be unique",
        )

    currencies: set[str] = set()

    for index, line in enumerate(claim.lines):
        field_prefix = f"lines[{index}]"

        if line.line_number < 1:
            add_error(
                "INVALID_LINE_NUMBER",
                f"{field_prefix}.line_number",
                "Line number must be positive",
            )

        if not line.service_code:
            add_warning(
                "MISSING_SERVICE_CODE",
                f"{field_prefix}.service_code",
                "Procedure or service code was not supplied",
            )

        if line.units is None:
            add_warning(
                "MISSING_UNITS",
                f"{field_prefix}.units",
                "Service units were not supplied",
            )
        elif line.units <= 0:
            add_error(
                "INVALID_UNITS",
                f"{field_prefix}.units",
                "Service units must be greater than zero",
            )

        if line.source_net_amount is None:
            add_warning(
                "MISSING_SOURCE_NET_AMOUNT",
                f"{field_prefix}.source_net_amount",
                "Source line net amount was not supplied",
            )
        elif line.source_net_amount < 0:
            add_error(
                "NEGATIVE_SOURCE_NET_AMOUNT",
                f"{field_prefix}.source_net_amount",
                "Source line net amount cannot be negative",
            )

        if line.currency:
            if not CURRENCY_PATTERN.fullmatch(line.currency):
                add_error(
                    "INVALID_CURRENCY_FORMAT",
                    f"{field_prefix}.currency",
                    "Currency must be a three-letter uppercase code",
                )
            else:
                currencies.add(line.currency)
        else:
            add_warning(
                "MISSING_CURRENCY",
                f"{field_prefix}.currency",
                "Currency was not supplied for this line",
            )

        if line.service_date is None:
            add_warning(
                "MISSING_SERVICE_DATE",
                f"{field_prefix}.service_date",
                "Service date was not supplied by the source",
            )

    if len(currencies) > 1:
        add_warning(
            "MIXED_LINE_CURRENCIES",
            "lines",
            "Claim contains line items with different currencies",
        )

    return BusinessValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )
