
from __future__ import annotations

import re
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from .evidence_evaluator import EvidenceMatch
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceCategory,
    EvidenceChecklistRequirement,
    EvidenceDocumentInput,
    EvidenceSourceReference,
)


class RetrievedEvidenceChunk(BaseModel):
    """A document chunk retrieved from A09/Qdrant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str
    page_number: int | None = Field(default=None, ge=1)
    chunk_id: str | None = None
    chunk_index: int | None = Field(default=None, ge=0)
    text: str = Field(min_length=1)
    relevance_score: float | None = Field(default=None, ge=0, le=1)


# These terms identify useful candidate content.
# They are retrieval hints, not proof that a requirement is satisfied.
REQUIREMENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "OPEN_NEGOTIATION_ITEM_DESCRIPTION": (
        "description",
        "item",
        "service",
        "procedure",
        "treatment",
    ),
    "OPEN_NEGOTIATION_CLAIM_NUMBERS": (
        "claim number",
        "claim no",
        "claim id",
    ),
    "OPEN_NEGOTIATION_PROVIDER_NPI": (
        "provider",
        "facility",
        "npi",
        "national provider identifier",
    ),
    "OPEN_NEGOTIATION_DATES_OF_SERVICE": (
        "date of service",
        "service date",
        "date furnished",
    ),
    "OPEN_NEGOTIATION_SERVICE_CODES": (
        "cpt",
        "hcpcs",
        "service code",
        "procedure code",
    ),
    "OPEN_NEGOTIATION_INITIAL_PAYMENT_OR_DENIAL": (
        "initial payment",
        "payment amount",
        "denial",
        "denied",
        "remittance",
    ),
    "OPEN_NEGOTIATION_PROVIDER_OFFER": (
        "offer",
        "out-of-network rate",
        "oon rate",
        "cost sharing",
    ),
    "OPEN_NEGOTIATION_SENDER_CONTACT": (
        "contact information",
        "email",
        "phone",
        "mailing address",
    ),
    "IDR_INITIATION_PARTY_CONTACTS": (
        "initiating party",
        "non-initiating party",
        "contact information",
        "email",
        "phone",
    ),
    "IDR_INITIATION_ITEM_IDENTIFICATION": (
        "qualified idr item",
        "service description",
        "claim number",
        "place of service",
        "service code",
    ),
    "IDR_INITIATION_QPA": (
        "qpa",
        "qualifying payment amount",
        "qualifying payment amounts",
    ),
    "IDR_INITIATION_COST_SHARING": (
        "cost sharing",
        "member responsibility",
        "patient responsibility",
    ),
    "IDR_INITIATION_INITIAL_PAYMENT": (
        "initial payment",
        "plan payment",
        "amount paid",
        "paid amount",
    ),
    "IDR_INITIATION_PLAN_INFORMATION": (
        "plan name",
        "issuer",
        "insurance plan",
        "self-funded",
        "fully insured",
    ),
    "IDR_INITIATION_PROVIDER_INFORMATION": (
        "provider name",
        "facility name",
        "npi",
        "provider contact",
    ),
    "IDR_INITIATION_NEGOTIATION_DATES": (
        "open negotiation start date",
        "initial payment date",
        "date of denial",
    ),
    "IDR_INITIATION_PREFERRED_ENTITY": (
        "preferred certified idr entity",
        "certified idr entity",
    ),
    "IDR_INITIATION_APPLICABILITY_ATTESTATION": (
        "applicability attestation",
        "qualified idr services",
        "federal idr process",
    ),
    "ENTITY_SELECTION_ENTITY_IDENTITY": (
        "certified idr entity",
        "entity number",
    ),
    "ENTITY_SELECTION_CONFLICT_ATTESTATION": (
        "conflict of interest",
        "conflict attestation",
    ),
    "ENTITY_SELECTION_INITIATING_SIGNATURE": (
        "initiating party signature",
        "representative signature",
        "signed by",
    ),
    "ENTITY_SELECTION_NON_INITIATING_SIGNATURE": (
        "non-initiating party signature",
        "representative signature",
    ),
    "ENTITY_SELECTION_APPLICABILITY_INFORMATION": (
        "applicability",
        "federal idr process",
        "attestation",
    ),
    "ENTITY_SELECTION_INAPPLICABILITY_INFORMATION": (
        "inapplicability",
        "federal idr process does not apply",
    ),
    "OFFER_DOLLAR_AMOUNT": (
        "offer amount",
        "dollar amount",
        "proposed amount",
    ),
    "OFFER_QPA_PERCENTAGE": (
        "percentage of qpa",
        "qpa percentage",
        "percent of qpa",
    ),
    "OFFER_DISPUTE_REFERENCE": (
        "dispute reference",
        "dispute reference number",
    ),
    "OFFER_ORGANIZATION_NAME": (
        "organization name",
        "provider organization",
    ),
    "OFFER_CONTACT_INFORMATION": (
        "primary contact",
        "secondary contact",
        "mailing address",
        "phone",
        "email",
    ),
    "OFFER_PROVIDER_EMPLOYEE_SIZE": (
        "employee size",
        "number of employees",
        "employees",
    ),
    "OFFER_PROVIDER_SPECIALTY": (
        "practice specialty",
        "provider specialty",
        "facility type",
    ),
    "OFFER_BATCHED_QPA_DETAILS": (
        "batched",
        "qpa",
        "claim number",
    ),
    "OFFER_DOWNCODING_INFORMATION": (
        "downcoded",
        "downcoding",
        "modifier",
        "service code",
    ),
    "SUPPORT_PROVIDER_QUALIFICATIONS": (
        "training",
        "experience",
        "quality",
        "outcomes",
        "credentials",
    ),
    "SUPPORT_MARKET_SHARE": (
        "market share",
        "geographic region",
    ),
    "SUPPORT_PATIENT_ACUITY": (
        "patient acuity",
        "complexity",
        "clinical complexity",
    ),
    "SUPPORT_FACILITY_CHARACTERISTICS": (
        "teaching status",
        "case mix",
        "scope of services",
    ),
    "SUPPORT_NETWORK_NEGOTIATION": (
        "network agreement",
        "contracted rates",
        "good faith negotiation",
    ),
    "SUPPORT_ADDITIONAL_QPA_INFORMATION": (
        "qpa",
        "median contracted rate",
        "geographic region",
    ),
    "AIR_SUPPORT_QUALITY_OUTCOMES": (
        "quality",
        "outcomes",
        "air ambulance",
    ),
    "AIR_SUPPORT_PATIENT_ACUITY": (
        "patient acuity",
        "clinical complexity",
    ),
    "AIR_SUPPORT_MEDICAL_PERSONNEL": (
        "medical personnel",
        "training",
        "experience",
    ),
    "AIR_SUPPORT_VEHICLE_CAPABILITY": (
        "air ambulance vehicle",
        "clinical capability",
        "vehicle type",
    ),
    "AIR_SUPPORT_PICKUP_DENSITY": (
        "population density",
        "pickup location",
        "urban",
        "rural",
    ),
    "AIR_SUPPORT_NETWORK_NEGOTIATION": (
        "network agreement",
        "contracted rates",
    ),
    "AIR_SUPPORT_ADDITIONAL_QPA_INFORMATION": (
        "qpa",
        "air ambulance",
    ),
}


# Common wording variants improve candidate recall when source documents use
# different labels from the checklist. These remain retrieval hints only:
# every resulting match is marked for human review below.
REQUIREMENT_KEYWORD_ALIASES: dict[str, tuple[str, ...]] = {
    "OPEN_NEGOTIATION_ITEM_DESCRIPTION": (
        "line item",
        "procedure description",
        "service rendered",
    ),
    "OPEN_NEGOTIATION_CLAIM_NUMBERS": (
        "claim identifier",
        "claim #",
        "claim control number",
    ),
    "OPEN_NEGOTIATION_PROVIDER_NPI": (
        "provider identifier",
        "billing provider",
        "rendering provider",
    ),
    "OPEN_NEGOTIATION_DATES_OF_SERVICE": (
        "dos",
        "services rendered on",
        "date services were provided",
    ),
    "OPEN_NEGOTIATION_SERVICE_CODES": (
        "procedure identifier",
        "billing code",
        "revenue code",
    ),
    "OPEN_NEGOTIATION_INITIAL_PAYMENT_OR_DENIAL": (
        "explanation of benefits",
        "eob",
        "era",
        "835",
        "adjudication result",
    ),
    "IDR_INITIATION_COST_SHARING": (
        "copay",
        "co-pay",
        "coinsurance",
        "deductible",
        "member liability",
        "patient liability",
    ),
    "IDR_INITIATION_INITIAL_PAYMENT": (
        "payer reimbursement",
        "reimbursement amount",
        "allowed amount",
        "era",
        "835",
    ),
    "IDR_INITIATION_PLAN_INFORMATION": (
        "plan sponsor",
        "benefit plan",
        "funding arrangement",
        "self funded",
    ),
    "IDR_INITIATION_PROVIDER_INFORMATION": (
        "billing provider",
        "rendering provider",
        "physician name",
        "clinician name",
    ),
    "IDR_INITIATION_NEGOTIATION_DATES": (
        "negotiation period",
        "date negotiation began",
        "date notice was sent",
    ),
    "ENTITY_SELECTION_ENTITY_IDENTITY": (
        "idre",
        "independent dispute resolution entity",
    ),
    "SUPPORT_PROVIDER_QUALIFICATIONS": (
        "board certification",
        "professional license",
        "years of practice",
        "clinical training",
    ),
    "SUPPORT_PATIENT_ACUITY": (
        "severity of illness",
        "severity of condition",
        "comorbidities",
        "level of care",
    ),
    "SUPPORT_FACILITY_CHARACTERISTICS": (
        "hospital teaching status",
        "facility case mix",
        "services offered by the facility",
    ),
    "SUPPORT_NETWORK_NEGOTIATION": (
        "contract negotiation",
        "network participation discussions",
        "attempts to reach an agreement",
    ),
}


CATEGORY_KEYWORDS: dict[EvidenceCategory, tuple[str, ...]] = {
    EvidenceCategory.CLAIM: (
        "claim",
        "cpt",
        "hcpcs",
        "date of service",
    ),
    EvidenceCategory.PAYMENT: (
        "payment",
        "remittance",
        "allowed amount",
        "paid amount",
        "cost sharing",
    ),
    EvidenceCategory.CONTRACT: (
        "contract",
        "contracted rate",
        "agreement",
    ),
    EvidenceCategory.CLINICAL: (
        "clinical",
        "acuity",
        "medical complexity",
        "treatment",
    ),
    EvidenceCategory.PROVIDER_CREDENTIALS: (
        "provider",
        "npi",
        "credential",
        "specialty",
        "experience",
    ),
    EvidenceCategory.FACILITY_INFORMATION: (
        "facility",
        "teaching status",
        "case mix",
        "employee size",
    ),
    EvidenceCategory.MARKET_INFORMATION: (
        "market share",
        "geographic region",
        "population density",
    ),
    EvidenceCategory.NETWORK_NEGOTIATION: (
        "network",
        "negotiation",
        "contracted rate",
    ),
    EvidenceCategory.QPA: (
        "qpa",
        "qualifying payment amount",
    ),
    EvidenceCategory.OPEN_NEGOTIATION: (
        "open negotiation",
        "negotiation notice",
        "offer",
    ),
    EvidenceCategory.IDR_INITIATION: (
        "idr initiation",
        "notice of idr initiation",
    ),
    EvidenceCategory.ENTITY_SELECTION: (
        "entity selection",
        "certified idr entity",
    ),
    EvidenceCategory.OFFER: (
        "offer",
        "proposed amount",
        "oon rate",
    ),
    EvidenceCategory.CORRESPONDENCE: (
        "email",
        "letter",
        "notice",
        "correspondence",
    ),
    EvidenceCategory.OTHER: (),
}


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value.lower()).strip()


def _contains_any(text: str, keywords: Sequence[str]) -> bool:
    normalized = _normalize(text)

    return any(
        _normalize(keyword) in normalized
        for keyword in keywords
    )


def _keywords_for_requirement(requirement_code: str) -> tuple[str, ...]:
    return (
        *REQUIREMENT_KEYWORDS.get(requirement_code, ()),
        *REQUIREMENT_KEYWORD_ALIASES.get(requirement_code, ()),
    )


def _document_lookup(
    documents: Sequence[EvidenceDocumentInput],
) -> dict[str, EvidenceDocumentInput]:
    return {
        str(document.document_id): document
        for document in documents
    }


def _matches_requirement(
    *,
    requirement: EvidenceChecklistRequirement,
    chunk: RetrievedEvidenceChunk,
    document: EvidenceDocumentInput | None,
) -> bool:
    if document is None:
        return False

    if document.processing_status.value not in {"PROCESSED", "PARTIAL"}:
        return False

    if document.dispute_id is None:
        return False

    keywords = _keywords_for_requirement(requirement.requirement_code)

    if not keywords:
        return False

    return _contains_any(chunk.text, keywords)


def match_evidence(
    *,
    requirements: Sequence[EvidenceChecklistRequirement],
    documents: Sequence[EvidenceDocumentInput],
    chunks: Sequence[RetrievedEvidenceChunk],
) -> list[EvidenceMatch]:
    """
    Produce candidate evidence matches for checklist requirements.

    Scope and safety:
    - Only supplied dispute-associated documents are considered.
    - Documents must be marked as processed.
    - Exact source document/page/chunk references are retained.
    - Keyword matches are candidate evidence, not proof of completeness.
    - No financial calculations or eligibility decisions are performed.
    """

    document_lookup = _document_lookup(documents)

    results: list[EvidenceMatch] = []

    for chunk in chunks:
        document = document_lookup.get(chunk.document_id)

        if document is None:
            continue

        if document.dispute_id is None:
            continue

        if str(document.dispute_id) == "":
            continue

        for requirement in requirements:
            if not requirement.applicable:
                continue

            if not _matches_requirement(
                requirement=requirement,
                chunk=chunk,
                document=document,
            ):
                continue

            source_reference = EvidenceSourceReference(
                document_id=document.document_id,
                page_number=chunk.page_number,
                chunk_id=chunk.chunk_id,
                chunk_index=chunk.chunk_index,
                source_text=chunk.text[:1000],
                relevance_score=chunk.relevance_score,
            )

            results.append(
                EvidenceMatch(
                    requirement_code=requirement.requirement_code,
                    source_reference=source_reference,
                    evidence_text=chunk.text,
                    is_relevant=True,
                    is_complete=False,
                    is_readable=True,
                    conflict_detected=False,
                    requires_review=True,
                    relevance_score=chunk.relevance_score,
                )
            )

    # A09 extracted entities are additional candidates. Their field-level
    # values retain A09's page/source context, but still require review.
    for document in documents:
        if document.processing_status.value not in {"PROCESSED", "PARTIAL"}:
            continue

        entities = document.extracted_metadata.get("entities", [])
        if not isinstance(entities, list):
            continue

        # Compare only deterministic fields within the same source document.
        # Different documents may describe different claims or payment events.
        comparable_values: dict[str, set[str]] = {}
        for entity in entities:
            if not isinstance(entity, dict) or entity.get("source_context"):
                continue
            field = entity.get("field_name")
            value = entity.get("extracted_value")
            if field in {"claim_number", "date_of_service", "billed_amount", "allowed_amount", "paid_amount", "patient_responsibility"} and value:
                comparable_values.setdefault(field, set()).add(str(value))

        for entity in entities:
            if not isinstance(entity, dict):
                continue

            field_name = str(entity.get("field_name") or "")
            value = str(entity.get("extracted_value") or "")
            source_context = str(entity.get("source_context") or "")
            candidate_text = " ".join((field_name.replace("_", " "), value, source_context)).strip()
            if not candidate_text:
                continue

            for requirement in requirements:
                if not requirement.applicable:
                    continue

                keywords = _keywords_for_requirement(
                    requirement.requirement_code
                )
                if not keywords or not _contains_any(candidate_text, keywords):
                    continue

                page_number = entity.get("page_number")
                if page_number is not None:
                    try:
                        page_number = int(page_number)
                    except (TypeError, ValueError):
                        page_number = None
                    if page_number is not None and page_number < 1:
                        page_number = None

                source_text = source_context or f"{field_name}: {value}"
                results.append(
                    EvidenceMatch(
                        requirement_code=requirement.requirement_code,
                        source_reference=EvidenceSourceReference(
                            document_id=document.document_id,
                            page_number=page_number,
                            source_text=source_text[:1000],
                        ),
                        evidence_text=source_text,
                        is_relevant=True,
                        is_complete=False,
                        is_readable=True,
                        conflict_detected=len(comparable_values.get(field_name, ())) > 1,
                        requires_review=True,
                        relevance_score=None,
                    )
                )

    return results
