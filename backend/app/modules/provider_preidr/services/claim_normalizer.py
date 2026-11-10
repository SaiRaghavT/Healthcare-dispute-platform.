
from typing import Any

from backend.app.modules.provider_preidr.schemas.claim import (
    FHIRClaimInput,
    NormalizedClaim,
    NormalizedClaimLine,
)


def _clean_reference(reference: str | None) -> str | None:
    """Remove surrounding whitespace without changing the identifier."""
    if reference is None:
        return None

    cleaned = reference.strip()
    return cleaned or None


def _clean_text(value: str | None) -> str | None:
    """Normalize optional text values."""
    if value is None:
        return None

    cleaned = value.strip()
    return cleaned or None


def normalize_fhir_claim(
    payload: dict[str, Any],
    source_system: str,
) -> NormalizedClaim:
    """
    Convert an incoming FHIR Claim into A01's canonical representation.

    Does not infer billed amounts, service dates, or payment values
    from unrelated FHIR fields.
    """

    source_system = source_system.strip()

    if not source_system:
        raise ValueError("source_system cannot be blank")

    claim = FHIRClaimInput.model_validate(payload)

    normalized_lines: list[NormalizedClaimLine] = []

    for item in claim.item:
        coding = (
            item.product_or_service.coding
            if item.product_or_service
            else []
        )

        # Use the first coding supplied by the source.
        primary_coding = coding[0] if coding else None

        currency = (
            _clean_text(item.net.currency)
            if item.net
            else None
        )

        normalized_lines.append(
            NormalizedClaimLine(
                line_number=item.sequence,
                service_code_system=(
                    _clean_text(primary_coding.system)
                    if primary_coding
                    else None
                ),
                service_code=(
                    _clean_text(primary_coding.code)
                    if primary_coding
                    else None
                ),
                service_description=(
                    _clean_text(primary_coding.display)
                    if primary_coding
                    else _clean_text(
                        item.product_or_service.text
                    )
                    if item.product_or_service
                    else None
                ),
                service_date=item.serviced_date,
                units=(
                    item.quantity.value
                    if item.quantity
                    else None
                ),
                source_net_amount=(
                    item.net.value
                    if item.net
                    else None
                ),
                currency=currency.upper() if currency else None,
            )
        )

    claim_type = (
        _clean_text(claim.type.text)
        if claim.type
        else None
    )

    return NormalizedClaim(
        source_system=source_system,
        source_claim_id=claim.id,
        claim_type=claim_type,
        claim_status=_clean_text(claim.status),
        claim_created_date=claim.created,
        patient_reference=_clean_reference(
            claim.patient.reference if claim.patient else None
        ),
        provider_reference=_clean_reference(
            claim.provider.reference if claim.provider else None
        ),
        payer_reference=_clean_reference(
            claim.insurer.reference if claim.insurer else None
        ),
        lines=normalized_lines,
        raw_source=payload,
    )
