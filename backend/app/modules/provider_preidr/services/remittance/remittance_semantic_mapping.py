"""Loss-preserving, explicitly unverified projection of raw 835 claim evidence.

This module extracts selected fields identified in the public CMS 835 5010
flat-file reference. It does not claim conformance to the licensed X221A1 TR3
or payer companion guides. Output values are candidates only: they are not
normalized MoneyEvidence and are not eligible for A02 acceptance or A03.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Literal

from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import (
    X12Segment,
    X12Transaction,
    X12Interchange,
    X12ParseError,
    parse_x12_835_interchange,
)


SEMANTIC_MAPPING_STATUS = "UNVERIFIED"
APPROVED_SEMANTIC_SPECIFICATIONS: frozenset[str] = frozenset({
    "005010X221A1-approved-v1",
    "x12-835-005010X221A1-verified-v1",
})
APPROVED_SERVICE_LINE_AMT_QUALIFIERS: frozenset[str] = frozenset({"B6", "KH", "T", "T2", "ZK"})
APPROVED_CLAIM_AMT_QUALIFIERS: frozenset[str] = frozenset({"AU", "D8", "DY", "F5", "I", "NL", "T", "T2", "ZK"})
_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")


class X12SemanticMappingError(ValueError):
    """A required or present raw field cannot be projected safely."""


class SemanticVerificationGateError(ValueError):
    """Raw evidence fails the semantic verification gate required for canonical evidence."""


@dataclass(frozen=True, slots=True)
class SemanticVerificationResult:
    is_verified: bool
    status: Literal["VERIFIED", "UNVERIFIED"]
    specification_version: str
    findings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RawAdjustmentCandidate:
    group_code: str
    classification: Literal[
        "PATIENT_RESPONSIBILITY",
        "CONTRACTUAL_OBLIGATION",
        "PAYER_INITIATED_REDUCTION",
        "OTHER_ADJUSTMENT",
        "UNSUPPORTED",
    ]
    reason_code: str
    amount_raw: str
    amount: Decimal
    quantity_raw: str | None
    quantity: Decimal | None
    segment_ordinal: int
    scope: Literal["CLAIM", "SERVICE_LINE"]
    mapping_status: Literal["UNVERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawPartyCandidate:
    role_candidate: Literal["PAYER", "PAYEE", "OTHER"]
    entity_identifier_code: str | None
    name_raw: str | None
    identifier_qualifier: str | None
    identifier_raw: str | None
    segment_ordinal: int
    source_segment: X12Segment
    mapping_status: Literal["UNVERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawDateCandidate:
    qualifier: str | None
    value_raw: str | None
    segment_ordinal: int
    scope: Literal["TRANSACTION", "CLAIM", "SERVICE_LINE"] = "TRANSACTION"
    mapping_status: Literal["UNVERIFIED", "VERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawReferenceCandidate:
    qualifier: str
    value: str
    segment_ordinal: int
    scope: Literal["TRANSACTION", "PARTY", "CLAIM", "SERVICE_LINE"]
    source_segment: X12Segment
    mapping_status: Literal["UNVERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawPaymentCandidate:
    transaction_handling_code: str
    payment_amount_raw: str
    payment_amount: Decimal
    credit_debit_flag: str | None
    payment_method_code: str | None
    payment_format_code: str | None
    effective_date_raw: str | None
    segment_ordinal: int
    source_segment: X12Segment
    mapping_status: Literal["UNVERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawTraceCandidate:
    trace_type_code: str
    trace_number: str
    originating_company_id: str | None
    segment_ordinal: int
    source_segment: X12Segment
    mapping_status: Literal["UNVERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawClaimPartyCandidate:
    entity_identifier_code: str
    entity_type_qualifier: str | None
    name_last_or_org: str | None
    identifier_qualifier: str | None
    identifier_raw: str | None
    segment_ordinal: int
    source_segment: X12Segment
    mapping_status: Literal["UNVERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawServiceDateCandidate:
    qualifier: str | None
    value_raw: str | None
    segment_ordinal: int
    mapping_status: Literal["UNVERIFIED", "VERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawAmountCandidate:
    qualifier: str
    amount_raw: str
    amount: Decimal
    segment_ordinal: int
    scope: Literal["CLAIM", "SERVICE_LINE"]
    source_segment: X12Segment
    mapping_status: Literal["UNVERIFIED", "VERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawServiceCandidate:
    # Ordinal makes repeated procedure codes distinct; it is not a source-line ID.
    service_ordinal: int
    segment_ordinal: int
    procedure_qualifier: str | None
    procedure_code: str | None
    modifiers: tuple[str, ...]
    procedure_raw: str
    charge_raw: str
    charge: Decimal
    paid_raw: str
    paid: Decimal
    revenue_code_raw: str | None
    adjudicated_procedure_raw: str | None
    units_raw: str | None
    units: Decimal | None
    original_units_raw: str | None
    original_units: Decimal | None
    date_candidates: tuple[RawServiceDateCandidate, ...] = ()
    adjustments: tuple[RawAdjustmentCandidate, ...] = ()
    amount_candidates: tuple[RawAmountCandidate, ...] = ()
    allowed_amount_raw: str | None = None
    allowed_amount: Decimal | None = None
    allowed_amount_segment_ordinal: int | None = None
    source_segments: tuple[X12Segment, ...] = ()
    mapping_status: Literal["UNVERIFIED", "VERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class RawClaimCandidate:
    # This key identifies the CLP occurrence in this transaction only.
    occurrence_id: str
    segment_ordinal: int
    patient_control_number: str
    claim_status_code: str
    submitted_charge_raw: str
    submitted_charge: Decimal
    payer_paid_raw: str
    payer_paid: Decimal
    patient_responsibility_raw: str | None
    patient_responsibility: Decimal | None
    claim_filing_indicator: str | None
    payer_claim_control_number: str | None
    claim_adjustments: tuple[RawAdjustmentCandidate, ...]
    service_lines: tuple[RawServiceCandidate, ...]
    amount_candidates: tuple[RawAmountCandidate, ...] = ()
    claim_allowed_amount_raw: str | None = None
    claim_allowed_amount: Decimal | None = None
    claim_allowed_amount_segment_ordinal: int | None = None
    date_candidates: tuple[RawDateCandidate, ...] = ()
    reference_candidates: tuple[RawReferenceCandidate, ...] = ()
    party_candidates: tuple[RawClaimPartyCandidate, ...] = ()
    source_segments: tuple[X12Segment, ...] = ()
    mapping_status: Literal["UNVERIFIED", "VERIFIED"] = SEMANTIC_MAPPING_STATUS


@dataclass(frozen=True, slots=True)
class Raw835Projection:
    interchange_control_number: str | None
    functional_group_control_number: str | None
    transaction_control_number: str
    transaction_segments: tuple[X12Segment, ...]
    claims: tuple[RawClaimCandidate, ...]
    party_candidates: tuple[RawPartyCandidate, ...]
    # PLB remains a separate provider-level collection and is not assigned to CLP/SVC.
    provider_adjustment_segments: tuple[X12Segment, ...]
    unsupported_segments: tuple[X12Segment, ...]
    payment_candidates: tuple[RawPaymentCandidate, ...] = ()
    trace_candidates: tuple[RawTraceCandidate, ...] = ()
    date_candidates: tuple[RawDateCandidate, ...] = ()
    reference_candidates: tuple[RawReferenceCandidate, ...] = ()
    mapping_name: str = "x12-835-005010X221A1"
    mapping_version: str = "1.0.0-unverified"
    mapping_status: Literal["UNVERIFIED", "VERIFIED"] = SEMANTIC_MAPPING_STATUS


_CAS_CLASSIFICATION = {
    "PR": "PATIENT_RESPONSIBILITY",
    "CO": "CONTRACTUAL_OBLIGATION",
    "PI": "PAYER_INITIATED_REDUCTION",
    "OA": "OTHER_ADJUSTMENT",
}


def _element(segment: X12Segment, position: int, *, required: bool = False) -> str | None:
    value = segment.element(position)
    if value is None or not value.strip():
        if required:
            raise X12SemanticMappingError(
                f"{segment.segment_id} element {position} is required at segment {segment.ordinal}."
            )
        return None
    return value.strip()


def _decimal(segment: X12Segment, position: int, *, required: bool) -> tuple[str | None, Decimal | None]:
    raw = _element(segment, position, required=required)
    if raw is None:
        return None, None
    if not _NUMBER.fullmatch(raw):
        raise X12SemanticMappingError(
            f"{segment.segment_id} element {position} is not a supported decimal at segment {segment.ordinal}."
        )
    try:
        result = Decimal(raw)
    except InvalidOperation as exc:
        raise X12SemanticMappingError(
            f"{segment.segment_id} element {position} is not a decimal at segment {segment.ordinal}."
        ) from exc
    if not result.is_finite():
        raise X12SemanticMappingError(
            f"{segment.segment_id} element {position} must be finite at segment {segment.ordinal}."
        )
    return raw, result


def _cas_candidates(segment: X12Segment, scope: Literal["CLAIM", "SERVICE_LINE"]):
    group = _element(segment, 1, required=True)
    assert group is not None
    if len(segment.elements) > 19:
        raise X12SemanticMappingError(
            f"CAS has more than 19 data elements at segment {segment.ordinal}."
        )
    result: list[RawAdjustmentCandidate] = []
    # CAS01 followed by up to six reason/amount/quantity triplets.
    for reason_position in range(2, len(segment.elements) + 1, 3):
        amount_position = reason_position + 1
        quantity_position = reason_position + 2
        reason = _element(segment, reason_position)
        raw_amount = _element(segment, amount_position)
        raw_quantity = _element(segment, quantity_position)
        if reason is None and raw_amount is None and raw_quantity is None:
            continue
        if reason is None or raw_amount is None:
            raise X12SemanticMappingError(
                f"CAS adjustment triplet is incomplete at segment {segment.ordinal}, elements {reason_position}-{quantity_position}."
            )
        if not _NUMBER.fullmatch(raw_amount):
            raise X12SemanticMappingError(
                f"CAS element {amount_position} is not a supported decimal at segment {segment.ordinal}."
            )
        try:
            amount = Decimal(raw_amount)
            quantity = Decimal(raw_quantity) if raw_quantity is not None else None
        except InvalidOperation as exc:
            raise X12SemanticMappingError(
                f"CAS contains an invalid numeric adjustment at segment {segment.ordinal}."
            ) from exc
        if not amount.is_finite() or (quantity is not None and not quantity.is_finite()):
            raise X12SemanticMappingError(
                f"CAS contains a non-finite numeric adjustment at segment {segment.ordinal}."
            )
        if raw_quantity is not None and not _NUMBER.fullmatch(raw_quantity):
            raise X12SemanticMappingError(
                f"CAS element {quantity_position} is not a supported decimal at segment {segment.ordinal}."
            )
        result.append(
            RawAdjustmentCandidate(
                group_code=group,
                classification=_CAS_CLASSIFICATION.get(group, "UNSUPPORTED"),
                reason_code=reason,
                amount_raw=raw_amount,
                amount=amount,
                quantity_raw=raw_quantity,
                quantity=quantity,
                segment_ordinal=segment.ordinal,
                scope=scope,
            )
        )
    if not result:
        raise X12SemanticMappingError(
            f"CAS contains no complete adjustment triplet at segment {segment.ordinal}."
        )
    return tuple(result)


def project_835_transaction(
    transaction: X12Transaction,
    *,
    component_separator: str = ":",
    interchange_control_number: str | None = None,
    functional_group_control_number: str | None = None,
) -> Raw835Projection:
    """Project selected CLP/SVC/CAS fields without granting verified status.

    CLP starts a new occurrence. SVC occurrences remain attached to that CLP
    until the next CLP. CAS before the first SVC is retained at claim scope;
    subsequent CAS segments are attached to the most recent SVC occurrence.
    This scope projection is not a payer-specific association to an original
    claim/service line.
    """
    if transaction.transaction_type != "835":
        raise X12SemanticMappingError("Only ST01=835 transactions can be projected.")
    if not component_separator:
        raise ValueError("component_separator must not be empty")

    claims: list[dict] = []
    party_candidates: list[RawPartyCandidate] = []
    payment_candidates: list[RawPaymentCandidate] = []
    trace_candidates: list[RawTraceCandidate] = []
    date_candidates: list[RawDateCandidate] = []
    reference_candidates: list[RawReferenceCandidate] = []
    provider_adjustments: list[X12Segment] = []
    unsupported: list[X12Segment] = []
    current_claim: dict | None = None
    current_service: dict | None = None
    in_party_loop = False

    for segment in transaction.segments:
        if segment.segment_id == "BPR":
            if current_claim is not None:
                raise X12SemanticMappingError(
                    f"BPR occurs inside a CLP claim at segment {segment.ordinal}."
                )
            handling_code = _element(segment, 1, required=True)
            payment_amount_raw, payment_amount = _decimal(segment, 2, required=True)
            assert handling_code is not None and payment_amount_raw is not None and payment_amount is not None
            payment_candidates.append(
                RawPaymentCandidate(
                    transaction_handling_code=handling_code,
                    payment_amount_raw=payment_amount_raw,
                    payment_amount=payment_amount,
                    credit_debit_flag=_element(segment, 3),
                    payment_method_code=_element(segment, 4),
                    payment_format_code=_element(segment, 5),
                    effective_date_raw=_element(segment, 16),
                    segment_ordinal=segment.ordinal,
                    source_segment=segment,
                )
            )
            in_party_loop = False
        elif segment.segment_id == "TRN":
            if current_claim is not None:
                raise X12SemanticMappingError(
                    f"TRN occurs inside a CLP claim at segment {segment.ordinal}."
                )
            trace_type = _element(segment, 1, required=True)
            trace_number = _element(segment, 2, required=True)
            assert trace_type is not None and trace_number is not None
            trace_candidates.append(
                RawTraceCandidate(
                    trace_type_code=trace_type,
                    trace_number=trace_number,
                    originating_company_id=_element(segment, 3),
                    segment_ordinal=segment.ordinal,
                    source_segment=segment,
                )
            )
            in_party_loop = False
        elif segment.segment_id == "N1":
            entity_code = _element(segment, 1)
            role = "PAYER" if entity_code == "PR" else "PAYEE" if entity_code == "PE" else "OTHER"
            party_candidates.append(
                RawPartyCandidate(
                    role_candidate=role,
                    entity_identifier_code=entity_code,
                    name_raw=_element(segment, 2),
                    identifier_qualifier=_element(segment, 3),
                    identifier_raw=_element(segment, 4),
                    segment_ordinal=segment.ordinal,
                    source_segment=segment,
                )
            )
            in_party_loop = True
        elif segment.segment_id == "REF":
            qualifier = _element(segment, 1, required=True)
            value = _element(segment, 2, required=True)
            assert qualifier is not None and value is not None
            if current_claim is not None:
                scope: Literal["TRANSACTION", "PARTY", "CLAIM", "SERVICE_LINE"] = (
                    "SERVICE_LINE" if current_service is not None else "CLAIM"
                )
                current_claim["reference_candidates"].append(
                    RawReferenceCandidate(
                        qualifier=qualifier,
                        value=value,
                        segment_ordinal=segment.ordinal,
                        scope=scope,
                        source_segment=segment,
                    )
                )
                if current_service is not None:
                    current_service["source_segments"].append(segment)
                current_claim["source_segments"].append(segment)
            else:
                scope = "PARTY" if in_party_loop and qualifier == "PQ" else "TRANSACTION"
                reference_candidates.append(
                    RawReferenceCandidate(
                        qualifier=qualifier,
                        value=value,
                        segment_ordinal=segment.ordinal,
                        scope=scope,
                        source_segment=segment,
                    )
                )
        elif segment.segment_id == "NM1":
            entity_code = _element(segment, 1, required=True)
            assert entity_code is not None
            if current_claim is not None:
                current_claim["party_candidates"].append(
                    RawClaimPartyCandidate(
                        entity_identifier_code=entity_code,
                        entity_type_qualifier=_element(segment, 2),
                        name_last_or_org=_element(segment, 3),
                        identifier_qualifier=_element(segment, 8),
                        identifier_raw=_element(segment, 9),
                        segment_ordinal=segment.ordinal,
                        source_segment=segment,
                    )
                )
                current_claim["source_segments"].append(segment)
            else:
                unsupported.append(segment)
        elif segment.segment_id == "CLP":
            in_party_loop = False
            patient_control = _element(segment, 1, required=True)
            status = _element(segment, 2, required=True)
            charge_raw, charge = _decimal(segment, 3, required=True)
            paid_raw, paid = _decimal(segment, 4, required=True)
            pr_raw, pr = _decimal(segment, 5, required=False)
            assert patient_control is not None and status is not None
            assert charge_raw is not None and charge is not None
            assert paid_raw is not None and paid is not None
            current_claim = {
                "occurrence_id": f"{transaction.transaction_control_number}:CLP:{segment.ordinal}",
                "segment_ordinal": segment.ordinal,
                "patient_control_number": patient_control,
                "claim_status_code": status,
                "submitted_charge_raw": charge_raw,
                "submitted_charge": charge,
                "payer_paid_raw": paid_raw,
                "payer_paid": paid,
                "patient_responsibility_raw": pr_raw,
                "patient_responsibility": pr,
                "claim_filing_indicator": _element(segment, 6),
                "payer_claim_control_number": _element(segment, 7),
                "claim_adjustments": [],
                "amount_candidates": [],
                "claim_allowed_amount_raw": None,
                "claim_allowed_amount": None,
                "claim_allowed_amount_segment_ordinal": None,
                "date_candidates": [],
                "reference_candidates": [],
                "party_candidates": [],
                "service_lines": [],
                "source_segments": [segment],
            }
            claims.append(current_claim)
            current_service = None
        elif segment.segment_id == "SVC":
            if current_claim is None:
                raise X12SemanticMappingError(
                    f"SVC occurs before a CLP claim at segment {segment.ordinal}."
                )
            procedure_raw = _element(segment, 1, required=True)
            charge_raw, charge = _decimal(segment, 2, required=True)
            paid_raw, paid = _decimal(segment, 3, required=True)
            units_raw, units = _decimal(segment, 5, required=False)
            original_units_raw, original_units = _decimal(segment, 7, required=False)
            assert procedure_raw is not None and charge_raw is not None and charge is not None
            assert paid_raw is not None and paid is not None
            components = procedure_raw.split(component_separator)
            service = {
                "service_ordinal": len(current_claim["service_lines"]) + 1,
                "segment_ordinal": segment.ordinal,
                "procedure_qualifier": components[0] or None,
                "procedure_code": components[1] if len(components) > 1 and components[1] else None,
                "modifiers": tuple(value for value in components[2:6] if value),
                "procedure_raw": procedure_raw,
                "charge_raw": charge_raw,
                "charge": charge,
                "paid_raw": paid_raw,
                "paid": paid,
                "revenue_code_raw": _element(segment, 4),
                "adjudicated_procedure_raw": _element(segment, 6),
                "units_raw": units_raw,
                "units": units,
                "original_units_raw": original_units_raw,
                "original_units": original_units,
                "date_candidates": [],
                "adjustments": [],
                "amount_candidates": [],
                "allowed_amount_raw": None,
                "allowed_amount": None,
                "allowed_amount_segment_ordinal": None,
                "source_segments": [segment],
            }
            current_claim["service_lines"].append(service)
            current_claim["source_segments"].append(segment)
            current_service = service
        elif segment.segment_id == "DTM":
            qualifier = _element(segment, 1, required=True)
            value_raw = _element(segment, 2, required=True)
            if current_claim is not None and current_service is not None:
                if qualifier == "472":
                    current_service["date_candidates"].append(
                        RawServiceDateCandidate(
                            qualifier=qualifier,
                            value_raw=value_raw,
                            segment_ordinal=segment.ordinal,
                        )
                    )
                    current_service["source_segments"].append(segment)
                    current_claim["source_segments"].append(segment)
                else:
                    unsupported.append(segment)
            elif current_claim is not None and current_service is None:
                if qualifier in {"232", "233"}:
                    current_claim["date_candidates"].append(
                        RawDateCandidate(
                            qualifier=qualifier,
                            value_raw=value_raw,
                            segment_ordinal=segment.ordinal,
                            scope="CLAIM",
                        )
                    )
                    current_claim["source_segments"].append(segment)
                else:
                    unsupported.append(segment)
            else:
                if qualifier == "405":
                    date_candidates.append(
                        RawDateCandidate(
                            qualifier=qualifier,
                            value_raw=value_raw,
                            segment_ordinal=segment.ordinal,
                            scope="TRANSACTION",
                        )
                    )
                else:
                    unsupported.append(segment)
        elif segment.segment_id == "CAS":
            if current_claim is None:
                raise X12SemanticMappingError(
                    f"CAS occurs before a CLP claim at segment {segment.ordinal}."
                )
            scope = "SERVICE_LINE" if current_service is not None else "CLAIM"
            adjustments = _cas_candidates(segment, scope)
            destination = current_service["adjustments"] if current_service is not None else current_claim["claim_adjustments"]
            destination.extend(adjustments)
            if current_service is not None:
                current_service["source_segments"].append(segment)
            current_claim["source_segments"].append(segment)
        elif segment.segment_id == "AMT":
            if current_claim is None:
                unsupported.append(segment)
            else:
                qualifier = (_element(segment, 1, required=False) or "").strip().upper()
                amount_raw = _element(segment, 2, required=False)
                amount = None
                if amount_raw is not None:
                    try:
                        _, amount = _decimal(segment, 2, required=True)
                    except Exception:
                        amount = None

                scope = "SERVICE_LINE" if current_service is not None else "CLAIM"
                amt_cand = RawAmountCandidate(
                    qualifier=qualifier,
                    amount_raw=amount_raw or "",
                    amount=amount if amount is not None else Decimal("NaN"),
                    segment_ordinal=segment.ordinal,
                    scope=scope,
                    source_segment=segment,
                )

                if current_service is not None:
                    current_service["amount_candidates"].append(amt_cand)
                    current_service["source_segments"].append(segment)
                    current_claim["source_segments"].append(segment)
                    if qualifier == "B6" and amount is not None:
                        if current_service["allowed_amount"] is None:
                            current_service["allowed_amount_raw"] = amount_raw
                            current_service["allowed_amount"] = amount
                            current_service["allowed_amount_segment_ordinal"] = segment.ordinal
                else:
                    current_claim["amount_candidates"].append(amt_cand)
                    current_claim["source_segments"].append(segment)
        elif segment.segment_id == "PLB":
            current_claim = None
            current_service = None
            provider_adjustments.append(segment)
        elif segment.segment_id not in {"ST", "SE"}:
            # Unknown and guide-dependent segments remain losslessly available.
            unsupported.append(segment)

    frozen_claims = tuple(
        RawClaimCandidate(
            **{
                **claim,
                "claim_adjustments": tuple(claim["claim_adjustments"]),
                "amount_candidates": tuple(claim["amount_candidates"]),
                "date_candidates": tuple(claim["date_candidates"]),
                "reference_candidates": tuple(claim["reference_candidates"]),
                "party_candidates": tuple(claim["party_candidates"]),
                "service_lines": tuple(
                    RawServiceCandidate(
                        **{
                            **{key: value for key, value in service.items() if key != "source_segments"},
                            "adjustments": tuple(service["adjustments"]),
                            "amount_candidates": tuple(service["amount_candidates"]),
                            "source_segments": tuple(service["source_segments"]),
                        }
                    )
                    for service in claim["service_lines"]
                ),
                "source_segments": tuple(claim["source_segments"]),
            }
        )
        for claim in claims
    )
    return Raw835Projection(
        interchange_control_number=interchange_control_number,
        functional_group_control_number=functional_group_control_number,
        transaction_control_number=transaction.transaction_control_number,
        transaction_segments=transaction.segments,
        claims=frozen_claims,
        party_candidates=tuple(party_candidates),
        provider_adjustment_segments=tuple(provider_adjustments),
        unsupported_segments=tuple(unsupported),
        payment_candidates=tuple(payment_candidates),
        trace_candidates=tuple(trace_candidates),
        date_candidates=tuple(date_candidates),
        reference_candidates=tuple(reference_candidates),
    )


def project_835_interchange(interchange: X12Interchange) -> tuple[Raw835Projection, ...]:
    """Project each structurally validated 835 transaction independently."""
    return tuple(
        project_835_transaction(
            transaction,
            component_separator=interchange.delimiters.component,
            interchange_control_number=interchange.interchange_control_number,
            functional_group_control_number=group.group_control_number,
        )
        for group in interchange.functional_groups
        for transaction in group.transactions
    )


def project_835_bytes(content: bytes) -> tuple[Raw835Projection, ...]:
    """Decode and structurally validate original bytes before projection."""
    if not isinstance(content, bytes):
        raise TypeError("content must be bytes")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise X12ParseError("835 artifact is not valid UTF-8/ASCII text.") from exc
    interchange = parse_x12_835_interchange(text)
    return project_835_interchange(interchange)


def projection_payload(projection: Raw835Projection) -> dict:
    """Serialize the unverified projection with raw source segment provenance."""
    def segment_payload(segment: X12Segment) -> dict:
        return {
            "segment_id": segment.segment_id,
            "segment_ordinal": segment.ordinal,
            "raw_segment": segment.raw_segment,
            "elements": list(segment.elements),
        }

    def adjustment_payload(adjustment: RawAdjustmentCandidate) -> dict:
        return {
            "group_code": adjustment.group_code,
            "classification": adjustment.classification,
            "reason_code": adjustment.reason_code,
            "amount_raw": adjustment.amount_raw,
            "amount": str(adjustment.amount),
            "quantity_raw": adjustment.quantity_raw,
            "quantity": str(adjustment.quantity) if adjustment.quantity is not None else None,
            "scope": adjustment.scope,
            "segment_ordinal": adjustment.segment_ordinal,
            "mapping_status": adjustment.mapping_status,
        }

    return {
        "mapping_name": projection.mapping_name,
        "mapping_version": projection.mapping_version,
        "mapping_status": projection.mapping_status,
        "interchange_control_number": projection.interchange_control_number,
        "functional_group_control_number": projection.functional_group_control_number,
        "transaction_control_number": projection.transaction_control_number,
        "transaction_segments": [segment_payload(item) for item in projection.transaction_segments],
        "claims": [
            {
                "occurrence_id": claim.occurrence_id,
                "segment_ordinal": claim.segment_ordinal,
                "patient_control_number": claim.patient_control_number,
                "claim_status_code": claim.claim_status_code,
                "submitted_charge_raw": claim.submitted_charge_raw,
                "submitted_charge": str(claim.submitted_charge),
                "payer_paid_raw": claim.payer_paid_raw,
                "payer_paid": str(claim.payer_paid),
                "patient_responsibility_raw": claim.patient_responsibility_raw,
                "patient_responsibility": str(claim.patient_responsibility) if claim.patient_responsibility is not None else None,
                "claim_filing_indicator": claim.claim_filing_indicator,
                "payer_claim_control_number": claim.payer_claim_control_number,
                "claim_adjustments": [adjustment_payload(item) for item in claim.claim_adjustments],
                "date_candidates": [
                    {
                        "qualifier": item.qualifier,
                        "value_raw": item.value_raw,
                        "scope": item.scope,
                        "segment_ordinal": item.segment_ordinal,
                        "mapping_status": item.mapping_status,
                    }
                    for item in claim.date_candidates
                ],
                "reference_candidates": [
                    {
                        "qualifier": item.qualifier,
                        "value": item.value,
                        "scope": item.scope,
                        "segment_ordinal": item.segment_ordinal,
                        "mapping_status": item.mapping_status,
                    }
                    for item in claim.reference_candidates
                ],
                "party_candidates": [
                    {
                        "entity_identifier_code": item.entity_identifier_code,
                        "entity_type_qualifier": item.entity_type_qualifier,
                        "name_last_or_org": item.name_last_or_org,
                        "identifier_qualifier": item.identifier_qualifier,
                        "identifier_raw": item.identifier_raw,
                        "segment_ordinal": item.segment_ordinal,
                        "mapping_status": item.mapping_status,
                    }
                    for item in claim.party_candidates
                ],
                "service_lines": [
                    {
                        "service_ordinal": line.service_ordinal,
                        "segment_ordinal": line.segment_ordinal,
                        "procedure_qualifier": line.procedure_qualifier,
                        "procedure_code": line.procedure_code,
                        "modifiers": list(line.modifiers),
                        "procedure_raw": line.procedure_raw,
                        "charge_raw": line.charge_raw,
                        "charge": str(line.charge),
                        "paid_raw": line.paid_raw,
                        "paid": str(line.paid),
                        "revenue_code_raw": line.revenue_code_raw,
                        "adjudicated_procedure_raw": line.adjudicated_procedure_raw,
                        "units_raw": line.units_raw,
                        "units": str(line.units) if line.units is not None else None,
                        "original_units_raw": line.original_units_raw,
                        "original_units": str(line.original_units) if line.original_units is not None else None,
                        "date_candidates": [
                            {
                                "qualifier": item.qualifier,
                                "value_raw": item.value_raw,
                                "segment_ordinal": item.segment_ordinal,
                                "mapping_status": item.mapping_status,
                            }
                            for item in line.date_candidates
                        ],
                        "adjustments": [adjustment_payload(item) for item in line.adjustments],
                        "source_segments": [segment_payload(item) for item in line.source_segments],
                        "mapping_status": line.mapping_status,
                    }
                    for line in claim.service_lines
                ],
                "source_segments": [segment_payload(item) for item in claim.source_segments],
                "mapping_status": claim.mapping_status,
            }
            for claim in projection.claims
        ],
        "party_candidates": [
            {
                "role_candidate": party.role_candidate,
                "entity_identifier_code": party.entity_identifier_code,
                "name_raw": party.name_raw,
                "identifier_qualifier": party.identifier_qualifier,
                "identifier_raw": party.identifier_raw,
                "segment_ordinal": party.segment_ordinal,
                "source_segment": segment_payload(party.source_segment),
                "mapping_status": party.mapping_status,
            }
            for party in projection.party_candidates
        ],
        "payment_candidates": [
            {
                "transaction_handling_code": item.transaction_handling_code,
                "payment_amount_raw": item.payment_amount_raw,
                "payment_amount": str(item.payment_amount),
                "credit_debit_flag": item.credit_debit_flag,
                "payment_method_code": item.payment_method_code,
                "payment_format_code": item.payment_format_code,
                "effective_date_raw": item.effective_date_raw,
                "segment_ordinal": item.segment_ordinal,
                "mapping_status": item.mapping_status,
            }
            for item in projection.payment_candidates
        ],
        "trace_candidates": [
            {
                "trace_type_code": item.trace_type_code,
                "trace_number": item.trace_number,
                "originating_company_id": item.originating_company_id,
                "segment_ordinal": item.segment_ordinal,
                "mapping_status": item.mapping_status,
            }
            for item in projection.trace_candidates
        ],
        "date_candidates": [
            {
                "qualifier": item.qualifier,
                "value_raw": item.value_raw,
                "scope": item.scope,
                "segment_ordinal": item.segment_ordinal,
                "mapping_status": item.mapping_status,
            }
            for item in projection.date_candidates
        ],
        "reference_candidates": [
            {
                "qualifier": item.qualifier,
                "value": item.value,
                "scope": item.scope,
                "segment_ordinal": item.segment_ordinal,
                "mapping_status": item.mapping_status,
            }
            for item in projection.reference_candidates
        ],
        "provider_adjustment_segments": [segment_payload(item) for item in projection.provider_adjustment_segments],
        "unmapped_segments": [segment_payload(item) for item in projection.unsupported_segments],
    }


def verify_835_semantic_mapping(
    projection: Raw835Projection,
    *,
    specification_version: str | None = None,
) -> SemanticVerificationResult:
    """Evaluate raw 835 projection against an approved semantic specification.

    Reviewer approval alone does not grant semantic verification. Evidence
    must conform to an approved specification version and satisfy structural
    integrity invariants before becoming eligible for canonical remittance evidence.
    """
    if not specification_version or specification_version not in APPROVED_SEMANTIC_SPECIFICATIONS:
        return SemanticVerificationResult(
            is_verified=False,
            status="UNVERIFIED",
            specification_version=specification_version or "unspecified",
            findings=(
                f"Specification '{specification_version}' is not approved. "
                f"Approved specifications: {sorted(APPROVED_SEMANTIC_SPECIFICATIONS)}",
            ),
        )

    findings: list[str] = []

    if not projection.claims:
        findings.append("Transaction contains zero CLP claim occurrences.")

    has_payer = any(p.role_candidate == "PAYER" for p in projection.party_candidates)
    has_payee = any(p.role_candidate == "PAYEE" for p in projection.party_candidates)
    if not has_payer:
        findings.append("Transaction is missing N1*PR Payer identification.")
    if not has_payee:
        findings.append("Transaction is missing N1*PE Payee identification.")

    bpr_segments = [
        segment
        for segment in projection.transaction_segments
        if segment.segment_id == "BPR"
    ]
    if len(bpr_segments) != 1:
        findings.append(
            f"Transaction must contain exactly one BPR payment segment; found {len(bpr_segments)}."
        )
    else:
        try:
            _, bpr_amount = _decimal(bpr_segments[0], 2, required=True)
            if bpr_amount is None or not bpr_amount.is_finite():
                findings.append("Transaction BPR payment amount is invalid.")
        except X12SemanticMappingError as exc:
            findings.append(str(exc))

    for claim in projection.claims:
        if not claim.patient_control_number:
            findings.append(f"Claim occurrence {claim.occurrence_id} is missing patient_control_number.")
        if not claim.claim_status_code:
            findings.append(f"Claim occurrence {claim.occurrence_id} is missing claim_status_code.")
        if claim.submitted_charge is None or not claim.submitted_charge.is_finite():
            findings.append(f"Claim occurrence {claim.occurrence_id} has invalid submitted_charge.")
        if claim.payer_paid is None or not claim.payer_paid.is_finite():
            findings.append(f"Claim occurrence {claim.occurrence_id} has invalid payer_paid amount.")

        for adj in claim.claim_adjustments:
            if adj.classification == "UNSUPPORTED":
                findings.append(f"Claim {claim.occurrence_id} contains unsupported adjustment group: {adj.group_code}.")
            if adj.amount is None or not adj.amount.is_finite():
                findings.append(f"Claim {claim.occurrence_id} contains non-finite adjustment amount.")

        # Claim-level supplemental amounts (Loop 2100)
        claim_b6_count = 0
        for amt in claim.amount_candidates:
            if not amt.qualifier:
                findings.append(
                    f"Claim occurrence {claim.occurrence_id} has AMT segment {amt.segment_ordinal} with missing amount qualifier."
                )
            elif amt.qualifier not in APPROVED_CLAIM_AMT_QUALIFIERS:
                findings.append(
                    f"Claim occurrence {claim.occurrence_id} contains unsupported claim-level AMT qualifier: '{amt.qualifier}' at segment {amt.segment_ordinal}."
                )
            if amt.amount is None or not amt.amount.is_finite() or amt.amount < Decimal("0"):
                findings.append(
                    f"Claim occurrence {claim.occurrence_id} has invalid/negative/non-finite AMT amount at segment {amt.segment_ordinal}."
                )
            if amt.qualifier == "B6":
                claim_b6_count += 1
        if claim_b6_count > 1:
            findings.append(
                f"Claim occurrence {claim.occurrence_id} contains ambiguous duplicate claim-level AMT*B6 segments ({claim_b6_count})."
            )

        for line in claim.service_lines:
            if not line.procedure_code and not line.procedure_raw:
                findings.append(f"Service line {line.service_ordinal} in {claim.occurrence_id} has no procedure identifier.")
            if line.charge is None or not line.charge.is_finite():
                findings.append(f"Service line {line.service_ordinal} in {claim.occurrence_id} has non-finite charge.")
            if line.paid is None or not line.paid.is_finite():
                findings.append(f"Service line {line.service_ordinal} in {claim.occurrence_id} has non-finite paid amount.")
            for adj in line.adjustments:
                if adj.classification == "UNSUPPORTED":
                    findings.append(f"Service line {line.service_ordinal} contains unsupported adjustment group: {adj.group_code}.")
                if adj.amount is None or not adj.amount.is_finite():
                    findings.append(f"Service line {line.service_ordinal} contains non-finite adjustment amount.")

            # Service-line supplemental amounts (Loop 2110)
            service_b6_count = 0
            for amt in line.amount_candidates:
                if not amt.qualifier:
                    findings.append(
                        f"Service line {line.service_ordinal} in {claim.occurrence_id} has AMT segment {amt.segment_ordinal} with missing amount qualifier."
                    )
                elif amt.qualifier not in APPROVED_SERVICE_LINE_AMT_QUALIFIERS:
                    findings.append(
                        f"Service line {line.service_ordinal} in {claim.occurrence_id} contains unsupported AMT qualifier: '{amt.qualifier}' at segment {amt.segment_ordinal}."
                    )
                if amt.amount is None or not amt.amount.is_finite() or amt.amount < Decimal("0"):
                    findings.append(
                        f"Service line {line.service_ordinal} in {claim.occurrence_id} has invalid/negative/non-finite AMT amount at segment {amt.segment_ordinal}."
                    )
                if amt.qualifier == "B6":
                    service_b6_count += 1
            if service_b6_count > 1:
                findings.append(
                    f"Service line {line.service_ordinal} in {claim.occurrence_id} contains ambiguous duplicate AMT*B6 allowed amount segments ({service_b6_count})."
                )

    for segment in projection.provider_adjustment_segments:
        if len(segment.elements) < 4:
            findings.append(
                f"PLB segment {segment.ordinal} is missing its first reason/amount pair."
            )
            continue
        period = _element(segment, 2)
        try:
            if period is None or not re.fullmatch(r"\d{8}", period):
                raise ValueError
            date.fromisoformat(f"{period[:4]}-{period[4:6]}-{period[6:]}")
        except ValueError:
            findings.append(
                f"PLB segment {segment.ordinal} has an invalid fiscal period date."
            )
        for reason_position in range(3, len(segment.elements) + 1, 2):
            reason = _element(segment, reason_position)
            amount_raw = _element(segment, reason_position + 1)
            if reason is None or amount_raw is None:
                findings.append(
                    f"PLB segment {segment.ordinal} has an incomplete adjustment pair."
                )
                continue
            if not _NUMBER.fullmatch(amount_raw):
                findings.append(
                    f"PLB segment {segment.ordinal} has an invalid adjustment amount."
                )
                continue
            try:
                amount = Decimal(amount_raw)
            except InvalidOperation:
                amount = Decimal("NaN")
            if not amount.is_finite():
                findings.append(
                    f"PLB segment {segment.ordinal} has a non-finite adjustment amount."
                )

    for segment in projection.unsupported_segments:
        if segment.segment_id == "AMT":
            findings.append(
                f"AMT segment {segment.ordinal} has no approved amount mapping."
            )

    if findings:
        return SemanticVerificationResult(
            is_verified=False,
            status="UNVERIFIED",
            specification_version=specification_version,
            findings=tuple(findings),
        )

    return SemanticVerificationResult(
        is_verified=True,
        status="VERIFIED",
        specification_version=specification_version,
        findings=(),
    )

