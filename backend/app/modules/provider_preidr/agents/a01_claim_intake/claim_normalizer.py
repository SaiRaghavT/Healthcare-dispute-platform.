from datetime import date
from copy import deepcopy
from typing import Any

from backend.app.modules.provider_preidr.schemas.claim import (
    FHIRClaimInput,
    NormalizedClaim,
    NormalizedClaimLine,
)
from backend.app.modules.provider_preidr.services.A01_claim_intake.fhir_pos_parser import (
    extract_pos_from_item_dict,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import (
    CONNECTOR_POLICIES, SelectionPolicy, parse_created, select_concept,
    select_identifier, validate_r4_profile,
)
from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import SourceProvenance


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


def _clean_currency(value: str | None) -> str | None:
    """Preserve explicit ISO currency input normalized to uppercase, or None."""
    cleaned = _clean_text(value)
    return cleaned.upper() if cleaned else None


def normalize_fhir_claim(
    payload: dict[str, Any],
    source_system: str,
    *, strict_r4: bool = False,
) -> NormalizedClaim:
    """
    Convert an incoming FHIR Claim into A01's canonical representation.

    Extracts explicit header totals (Claim.total.value & Claim.total.currency),
    service line amounts, service dates, and normalized POS codes without
    inferring missing header totals or inventing default currencies/dates.
    """

    source_system = source_system.strip()

    if not source_system:
        raise ValueError("source_system cannot be blank")

    claim = FHIRClaimInput.model_validate(payload)
    policy = CONNECTOR_POLICIES.get(source_system, SelectionPolicy())
    precision, created_date, created_at = parse_created(claim.created)
    identifier, identifier_status, identifier_reason = select_identifier(claim.identifier, policy.identifier_systems)
    type_concept = select_concept(payload.get("type"), policy.type_systems)

    raw_items = payload.get("item") if isinstance(payload.get("item"), list) else []
    raw_item_by_seq: dict[int, dict[str, Any]] = {}
    for raw_it in raw_items:
        if isinstance(raw_it, dict) and isinstance(raw_it.get("sequence"), int):
            raw_item_by_seq[raw_it["sequence"]] = raw_it

    header_billed = claim.total.value if (claim.total and claim.total.value is not None) else None
    header_currency = _clean_currency(claim.total.currency if claim.total else None)

    normalized_lines: list[NormalizedClaimLine] = []
    line_dates: list[date] = []

    for index, item in enumerate(claim.item):
        coding = (
            item.product_or_service.coding
            if item.product_or_service
            else []
        )

        # Use the first coding supplied by the source.
        primary_coding = coding[0] if coding else None
        concept = select_concept(payload["item"][index].get("productOrService"), policy.service_systems)
        if strict_r4:
            primary_coding = concept.selected if concept else None

        line_currency = _clean_currency(item.net.currency if item.net else None)

        if item.serviced_date is not None:
            line_dates.append(item.serviced_date)

        raw_item_dict = raw_item_by_seq.get(
            item.sequence,
            item.model_dump(by_alias=True, mode="python"),
        )
        pos_result = extract_pos_from_item_dict(raw_item_dict)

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
                    if primary_coding and primary_coding.display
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
                place_of_service=pos_result.normalized_code,
                place_of_service_raw=pos_result.raw_value,
                place_of_service_status=pos_result.status,
                currency=line_currency,
                product_or_service=concept,
                modifier_concepts=[select_concept(m, policy.modifier_systems) for m in payload["item"][index].get("modifier", [])],
                quantity_details=deepcopy(payload["item"][index].get("quantity")),
                source_unit_price=item.unit_price.value if item.unit_price else None,
                unit_price_currency=_clean_currency(item.unit_price.currency if item.unit_price else None),
                service_period=deepcopy(item.serviced_period),
                diagnosis_sequences=list(item.diagnosis_sequence),
                information_sequences=list(item.information_sequence),
                source_path=f"/item/{index}",
            )
        )

    claim_type = None
    if claim.type:
        claim_type = _clean_text(claim.type.text)
        if not claim_type and claim.type.coding:
            claim_type = _clean_text(claim.type.coding[0].code)
    if strict_r4:
        claim_type = type_concept.selected.code if type_concept and type_concept.selected else None

    return NormalizedClaim(
        source_system=source_system,
        source_claim_id=claim.id,
        claim_type=claim_type,
        claim_status=_clean_text(claim.status),
        claim_created_date=created_date,
        created_value=claim.created, created_precision=precision, created_at=created_at,
        identifiers=deepcopy(claim.identifier), selected_business_identifier=identifier,
        identifier_selection_status=identifier_status, identifier_selection_reason=identifier_reason,
        type_concept=type_concept, claim_use=claim.use,
        priority=select_concept(payload.get("priority"), ("http://terminology.hl7.org/CodeSystem/processpriority",)),
        diagnoses=deepcopy(claim.diagnosis), insurance=deepcopy(claim.insurance),
        supporting_info=deepcopy(claim.supporting_info),
        source_references={key: deepcopy(payload[key]) for key in ("patient", "provider", "insurer") if isinstance(payload.get(key), dict)},
        provenance=SourceProvenance(
            import_profile="R4_A01_V1" if strict_r4 else "legacy-compatible",
            source_system=source_system, resource_id=claim.id,
            resource_version=(payload.get("meta") or {}).get("versionId"),
            last_updated=(payload.get("meta") or {}).get("lastUpdated"),
            policy_version=policy.version, declared_fhir_release=policy.declared_fhir_release,
        ),
        normalization_issues=validate_r4_profile(payload) if strict_r4 else [],
        patient_reference=_clean_reference(
            claim.patient.reference if claim.patient else None
        ),
        provider_reference=_clean_reference(
            claim.provider.reference if claim.provider else None
        ),
        payer_reference=_clean_reference(
            claim.insurer.reference if claim.insurer else None
        ),
        date_of_service=min(line_dates) if line_dates else None,
        billed_amount=header_billed,
        currency=header_currency,
        lines=normalized_lines,
        raw_source=deepcopy(payload),
    )
