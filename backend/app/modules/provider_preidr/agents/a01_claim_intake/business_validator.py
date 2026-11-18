import re
from decimal import Decimal, InvalidOperation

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

    for issue in claim.normalization_issues:
        add_error(issue["code"], issue["field"], issue["message"])
    if claim.provenance.import_profile == "R4_A01_V1":
        if claim.identifier_selection_status == "AMBIGUOUS":
            add_error("AMBIGUOUS_BUSINESS_IDENTIFIER", "identifier", "Business identifier selection requires review")
        for name, concept in [("type", claim.type_concept), ("priority", claim.priority)] + [
            (f"lines[{i}].productOrService", line.product_or_service) for i, line in enumerate(claim.lines)
        ] + [(f"lines[{i}].modifier[{j}]", concept) for i, line in enumerate(claim.lines) for j, concept in enumerate(line.modifier_concepts)]:
            if concept is None or concept.selection_status != "SELECTED":
                add_error("UNRESOLVED_CODING_SELECTION", name, "A unique configured coding is required")
        for i, diagnosis in enumerate(claim.diagnoses):
            concept = diagnosis.diagnosis_codeable_concept
            if concept is not None and not any(c.get("system") and c.get("code") for c in concept.get("coding", [])):
                add_error("DIAGNOSIS_CODING_REQUIRED", f"diagnosis[{i}]", "A coded diagnosis requires system and code")
        def fits(value, precision, scale):
            if value is None:
                return True
            try:
                number = Decimal(str(value))
                return number.is_finite() and abs(number) < Decimal(10) ** (precision-scale) and number == number.quantize(Decimal(1).scaleb(-scale))
            except (InvalidOperation, ValueError):
                return False
        if not fits(claim.billed_amount, 18, 2):
            add_error("AMOUNT_OUT_OF_STORAGE_RANGE", "total", "Source amount cannot be stored exactly")
        for i, line in enumerate(claim.lines):
            for name, value, precision, scale in [("units", line.units, 12, 3), ("net", line.source_net_amount, 18, 2), ("unitPrice", line.source_unit_price, 18, 2)]:
                if not fits(value, precision, scale):
                    add_error("AMOUNT_OUT_OF_STORAGE_RANGE", f"lines[{i}].{name}", "Source value cannot be stored exactly")
            if line.source_unit_price is not None and (not line.source_unit_price.is_finite() or line.source_unit_price < 0):
                add_error("INVALID_UNIT_PRICE", f"lines[{i}].unitPrice", "Unit price must be finite and nonnegative")
            if line.unit_price_currency and not CURRENCY_PATTERN.fullmatch(line.unit_price_currency):
                add_error("INVALID_CURRENCY_FORMAT", f"lines[{i}].unitPrice.currency", "Invalid unit price currency")
            if line.unit_price_currency:
                # Include source unit price in currency consistency without deriving net.
                if claim.currency and line.unit_price_currency != claim.currency:
                    add_error("SOURCE_CURRENCY_CONFLICT", f"lines[{i}].unitPrice.currency", "Conflicting source currencies")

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

    currencies: set[str] = set()
    if claim.currency:
        if not CURRENCY_PATTERN.fullmatch(claim.currency):
            add_error(
                "INVALID_CURRENCY_FORMAT",
                "currency",
                "Header currency must be a three-letter uppercase code",
            )
        else:
            currencies.add(claim.currency)
    elif claim.billed_amount is not None:
        add_warning(
            "MISSING_HEADER_CURRENCY",
            "currency",
            "Claim header total was supplied without a currency code",
        )

    for amount_field, amount_val in (
        ("billed_amount", claim.billed_amount),
        ("allowed_amount", claim.allowed_amount),
        ("paid_amount", claim.paid_amount),
    ):
        if amount_val is not None:
            if hasattr(amount_val, "is_finite") and not amount_val.is_finite():
                add_error(
                    f"NON_FINITE_{amount_field.upper()}",
                    amount_field,
                    f"Claim {amount_field} must be a finite numeric value",
                )
            elif amount_val < 0:
                add_error(
                    f"NEGATIVE_{amount_field.upper()}",
                    amount_field,
                    f"Claim {amount_field} cannot be negative",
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

        pos_status = getattr(line, "place_of_service_status", "MISSING")
        pos_raw = getattr(line, "place_of_service_raw", None)
        if pos_status == "UNSUPPORTED":
            add_warning(
                "UNSUPPORTED_PLACE_OF_SERVICE",
                f"{field_prefix}.place_of_service",
                f"Unsupported place of service value '{pos_raw}' was not normalized",
            )
        elif pos_status == "CONFLICT":
            add_warning(
                "CONFLICTING_PLACE_OF_SERVICE",
                f"{field_prefix}.place_of_service",
                f"Conflicting place of service values ({pos_raw}) could not be resolved",
            )

        if line.units is None:
            add_warning(
                "MISSING_UNITS",
                f"{field_prefix}.units",
                "Service units were not supplied",
            )
        elif hasattr(line.units, "is_finite") and not line.units.is_finite():
            add_error(
                "INVALID_UNITS",
                f"{field_prefix}.units",
                "Service units must be a finite numeric value",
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
        elif hasattr(line.source_net_amount, "is_finite") and not line.source_net_amount.is_finite():
            add_error(
                "NON_FINITE_SOURCE_NET_AMOUNT",
                f"{field_prefix}.source_net_amount",
                "Source line net amount must be finite",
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
            "Claim contains conflicting currencies across header or service lines",
        )
        if claim.provenance.import_profile == "R4_A01_V1":
            add_error("SOURCE_CURRENCY_CONFLICT", "lines", "Conflicting source currencies require review")

    return BusinessValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )
