
from __future__ import annotations

from typing import Iterable

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceCategory,
    EvidenceChecklistRequirement,
    EvidenceStage,
)


CHECKLIST_VERSION = "1.0"

SOURCE_DOCUMENT = (
    "IDR Guidance for Disputing Parties "
    "(December 2023 Update to March 2023 Guidance)"
)

CMS_SOURCES = {
    EvidenceStage.INITIATION: {
        "title": "IDR Gateway Notice of IDR Initiation User Guide",
        "version": "2.0 (November 13, 2026)",
        "url": "https://www.cms.gov/files/document/idr-gateway-notice-initiation-user-guide.pdf",
    },
    EvidenceStage.ENTITY_SELECTION: {
        "title": "IDR Gateway IDR Entity Selection Response User Guide",
        "version": "2.0 (November 13, 2026)",
        "url": "https://www.cms.gov/files/document/idr-gateway-idr-entity-selection-response-user-guide.pdf",
    },
    EvidenceStage.OFFER_SUBMISSION: {
        "title": "IDR Gateway Notice of Offer User Guide",
        "version": "2.0 (November 13, 2026)",
        "url": "https://www.cms.gov/files/document/idr-gateway-notice-offer-user-guide.pdf",
    },
}


def _cms_mapping(
    *,
    code: str,
    stage: EvidenceStage,
) -> dict[str, str | int | None]:
    """Attach the current CMS form source without asserting sufficiency."""
    source = CMS_SOURCES.get(stage)
    if source is None:
        return {
            "cms_source_title": None,
            "cms_source_version": None,
            "cms_source_url": None,
            "cms_source_section": None,
            "cms_source_page": None,
        }

    if stage == EvidenceStage.INITIATION:
        if code.startswith("OPEN_NEGOTIATION_"):
            section, page = "§2.1 Open Negotiation Period", 6
        elif code == "IDR_INITIATION_PARTY_CONTACTS":
            section, page = "§2.5 Contact Information", 14
        elif code == "IDR_INITIATION_ITEM_IDENTIFICATION":
            section, page = "§2.6 Dispute Line Items", 17
        elif code in {
            "IDR_INITIATION_QPA",
            "IDR_INITIATION_COST_SHARING",
            "IDR_INITIATION_INITIAL_PAYMENT",
        }:
            section, page = "§2.6 Dispute Line Items / Payment Information", 20
        elif code == "IDR_INITIATION_PLAN_INFORMATION":
            section, page = "§2.3 Introduction and Qualification Questions", 8
        elif code == "IDR_INITIATION_PROVIDER_INFORMATION":
            section, page = "§2.5 Contact Information", 14
        elif code == "IDR_INITIATION_NEGOTIATION_DATES":
            section, page = "§2.1 Open Negotiation Period", 6
        elif code in {
            "IDR_INITIATION_PREFERRED_ENTITY",
            "IDR_INITIATION_APPLICABILITY_ATTESTATION",
        }:
            section, page = "§2.7 Preferred Certified IDR Entity & Conflict of Interest", 23
        else:
            section, page = "§2 Complete Notice of IDR Initiation Web Form", 6
    elif stage == EvidenceStage.ENTITY_SELECTION:
        section, page = "§2.5 Certified IDR Entity Selection Review", 13
        if code == "ENTITY_SELECTION_CONFLICT_ATTESTATION":
            section, page = "§2.5 Certified IDR Entity Selection Review / Conflict of Interest", 14
        elif code in {
            "ENTITY_SELECTION_APPLICABILITY_INFORMATION",
            "ENTITY_SELECTION_INAPPLICABILITY_INFORMATION",
        }:
            section, page = "§2.6 Federal IDR Process Applicability Review", 14
        elif code.endswith("SIGNATURE"):
            section, page = "§2.7 Sign & Submit", 16
    else:
        section, page = "§2.1 Offer Information and Supporting Factors", 5

    return {
        "cms_source_title": source["title"],
        "cms_source_version": source["version"],
        "cms_source_url": source["url"],
        "cms_source_section": section,
        "cms_source_page": page,
    }


def _requirement(
    *,
    code: str,
    title: str,
    description: str,
    category: EvidenceCategory,
    stage: EvidenceStage,
    mandatory: bool,
    blocks_readiness: bool,
    source_section: str,
    source_page: int,
    applicability_reason: str | None = None,
) -> EvidenceChecklistRequirement:
    return EvidenceChecklistRequirement(
        requirement_code=code,
        title=title,
        description=description,
        category=category,
        stage=stage,
        is_mandatory=mandatory,
        blocks_readiness=blocks_readiness,
        applicable=True,
        applicability_reason=applicability_reason,
        source_document=SOURCE_DOCUMENT,
        source_section=source_section,
        source_page=source_page,
        checklist_version=CHECKLIST_VERSION,
        **_cms_mapping(code=code, stage=stage),
    )


# ---------------------------------------------------------------------
# INITIATION STAGE
# Open negotiation notice and Notice of IDR Initiation.
# ---------------------------------------------------------------------

INITIATION_REQUIREMENTS = [
    _requirement(
        code="OPEN_NEGOTIATION_ITEM_DESCRIPTION",
        title="Description of disputed items or services",
        description=(
            "The open negotiation notice must identify the items or "
            "services being negotiated."
        ),
        category=EvidenceCategory.OPEN_NEGOTIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_CLAIM_NUMBERS",
        title="Claim numbers",
        description=(
            "The open negotiation notice must identify the applicable "
            "claim number or numbers."
        ),
        category=EvidenceCategory.CLAIM,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_PROVIDER_NPI",
        title="Provider or facility identity and NPI",
        description=(
            "The notice must identify the provider, facility, or air "
            "ambulance provider and its NPI."
        ),
        category=EvidenceCategory.PROVIDER_CREDENTIALS,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_DATES_OF_SERVICE",
        title="Dates of service",
        description=(
            "The notice must include the dates on which the disputed "
            "items or services were furnished."
        ),
        category=EvidenceCategory.CLAIM,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_SERVICE_CODES",
        title="Corresponding service codes",
        description=(
            "The notice must include the corresponding service codes "
            "for the disputed items or services."
        ),
        category=EvidenceCategory.CLAIM,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_INITIAL_PAYMENT_OR_DENIAL",
        title="Initial payment or denial notice",
        description=(
            "The notice must include the initial payment amount or "
            "notice of denial of payment, as applicable."
        ),
        category=EvidenceCategory.PAYMENT,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_PROVIDER_OFFER",
        title="Provider offer and cost sharing",
        description=(
            "The open negotiation notice must include the provider's "
            "offer for the out-of-network rate, including cost sharing."
        ),
        category=EvidenceCategory.OPEN_NEGOTIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="OPEN_NEGOTIATION_SENDER_CONTACT",
        title="Notice sender contact information",
        description=(
            "The open negotiation notice must contain contact "
            "information for the party sending the notice."
        ),
        category=EvidenceCategory.CORRESPONDENCE,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="3.2.2",
        source_page=12,
    ),
    _requirement(
        code="IDR_INITIATION_PARTY_CONTACTS",
        title="Both parties' contact information",
        description=(
            "The Notice of IDR Initiation must contain the names and "
            "contact information of both parties, including email, "
            "mailing address, and phone number."
        ),
        category=EvidenceCategory.IDR_INITIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=14,
    ),
    _requirement(
        code="IDR_INITIATION_ITEM_IDENTIFICATION",
        title="Qualified IDR item or service identification",
        description=(
            "The initiation notice must identify the disputed items "
            "or services, including descriptions, service dates, "
            "locations, claim numbers, service codes, and place-of-"
            "service codes."
        ),
        category=EvidenceCategory.IDR_INITIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=14,
    ),
    _requirement(
        code="IDR_INITIATION_QPA",
        title="Qualified Payment Amount information",
        description=(
            "The initiation notice must include the QPA for each "
            "disputed item or service."
        ),
        category=EvidenceCategory.QPA,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=14,
    ),
    _requirement(
        code="IDR_INITIATION_COST_SHARING",
        title="Allowed cost-sharing amount",
        description=(
            "The initiation notice must include the amount of cost "
            "sharing allowed."
        ),
        category=EvidenceCategory.PAYMENT,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=14,
    ),
    _requirement(
        code="IDR_INITIATION_INITIAL_PAYMENT",
        title="Initial payment amount",
        description=(
            "The initiation notice must include the initial payment "
            "amount where payment was made, if applicable."
        ),
        category=EvidenceCategory.PAYMENT,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=14,
    ),
    _requirement(
        code="IDR_INITIATION_PLAN_INFORMATION",
        title="Plan or issuer information",
        description=(
            "The initiation notice must identify the plan, issuer, "
            "or FEHB carrier, applicable plan type, and contact "
            "information."
        ),
        category=EvidenceCategory.IDR_INITIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=15,
    ),
    _requirement(
        code="IDR_INITIATION_PROVIDER_INFORMATION",
        title="Provider information",
        description=(
            "The initiation notice must identify the provider or "
            "facility, NPI, and contact information."
        ),
        category=EvidenceCategory.PROVIDER_CREDENTIALS,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=15,
    ),
    _requirement(
        code="IDR_INITIATION_NEGOTIATION_DATES",
        title="Open negotiation and payment dates",
        description=(
            "The initiation notice must include the start date of "
            "open negotiation and the date of initial payment or "
            "notice of denial."
        ),
        category=EvidenceCategory.OPEN_NEGOTIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=15,
    ),
    _requirement(
        code="IDR_INITIATION_PREFERRED_ENTITY",
        title="Preferred certified IDR entity",
        description=(
            "The initiating party must identify its preferred "
            "certified IDR entity in the Notice of IDR Initiation."
        ),
        category=EvidenceCategory.IDR_INITIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=15,
    ),
    _requirement(
        code="IDR_INITIATION_APPLICABILITY_ATTESTATION",
        title="Federal IDR applicability attestation",
        description=(
            "The initiation notice must include an attestation that "
            "the disputed items or services are qualified IDR items "
            "or services within the scope of the Federal IDR Process."
        ),
        category=EvidenceCategory.IDR_INITIATION,
        stage=EvidenceStage.INITIATION,
        mandatory=True,
        blocks_readiness=True,
        source_section="4.3",
        source_page=15,
    ),
]


# ---------------------------------------------------------------------
# CERTIFIED IDR ENTITY SELECTION STAGE
# ---------------------------------------------------------------------

ENTITY_SELECTION_REQUIREMENTS = [
    _requirement(
        code="ENTITY_SELECTION_ENTITY_IDENTITY",
        title="Certified IDR entity identification",
        description=(
            "The Notice of Certified IDR Entity Selection must "
            "identify the selected entity by name and its unique "
            "certified IDR entity number."
        ),
        category=EvidenceCategory.ENTITY_SELECTION,
        stage=EvidenceStage.ENTITY_SELECTION,
        mandatory=True,
        blocks_readiness=True,
        source_section="5.3",
        source_page=16,
    ),
    _requirement(
        code="ENTITY_SELECTION_CONFLICT_ATTESTATION",
        title="Conflict of interest attestation",
        description=(
            "The selection notice must include the required "
            "attestation that the selected certified IDR entity "
            "does not have a conflict of interest with the parties."
        ),
        category=EvidenceCategory.ENTITY_SELECTION,
        stage=EvidenceStage.ENTITY_SELECTION,
        mandatory=True,
        blocks_readiness=True,
        source_section="5.3",
        source_page=16,
    ),
    _requirement(
        code="ENTITY_SELECTION_INITIATING_SIGNATURE",
        title="Initiating party representative signature",
        description=(
            "The selection notice must include the initiating "
            "party representative's signature, full name, and date."
        ),
        category=EvidenceCategory.ENTITY_SELECTION,
        stage=EvidenceStage.ENTITY_SELECTION,
        mandatory=True,
        blocks_readiness=True,
        source_section="5.3",
        source_page=16,
    ),
    _requirement(
        code="ENTITY_SELECTION_NON_INITIATING_SIGNATURE",
        title="Non-initiating party representative signature",
        description=(
            "The selection notice must include the non-initiating "
            "party representative's signature, full name, and date, "
            "unless the non-initiating party did not respond."
        ),
        category=EvidenceCategory.ENTITY_SELECTION,
        stage=EvidenceStage.ENTITY_SELECTION,
        mandatory=True,
        blocks_readiness=True,
        source_section="5.3",
        source_page=16,
    ),
    _requirement(
        code="ENTITY_SELECTION_APPLICABILITY_INFORMATION",
        title="Applicability information and attestation",
        description=(
            "The selection notice must include written information, "
            "including an attestation regarding applicability of "
            "the Federal IDR Process."
        ),
        category=EvidenceCategory.ENTITY_SELECTION,
        stage=EvidenceStage.ENTITY_SELECTION,
        mandatory=True,
        blocks_readiness=True,
        source_section="5.3",
        source_page=16,
    ),
    _requirement(
        code="ENTITY_SELECTION_INAPPLICABILITY_INFORMATION",
        title="Inapplicability information, when applicable",
        description=(
            "Include the non-initiating party's information regarding "
            "why the Federal IDR Process may not apply, when such "
            "information is provided or required."
        ),
        category=EvidenceCategory.ENTITY_SELECTION,
        stage=EvidenceStage.ENTITY_SELECTION,
        mandatory=False,
        blocks_readiness=False,
        source_section="5.3",
        source_page=16,
        applicability_reason=(
            "Applicable when the non-initiating party raises "
            "an inapplicability concern."
        ),
    ),
]


# ---------------------------------------------------------------------
# OFFER SUBMISSION STAGE
# ---------------------------------------------------------------------

OFFER_SUBMISSION_REQUIREMENTS = [
    _requirement(
        code="OFFER_DOLLAR_AMOUNT",
        title="Offer amount",
        description=(
            "Each party must submit its offer for the out-of-network "
            "rate expressed as a dollar amount."
        ),
        category=EvidenceCategory.OFFER,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_QPA_PERCENTAGE",
        title="Offer as percentage of QPA",
        description=(
            "Each party must express its offer as a percentage "
            "of the QPA."
        ),
        category=EvidenceCategory.QPA,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_DISPUTE_REFERENCE",
        title="Dispute reference number",
        description=(
            "The offer submission must include the dispute "
            "reference number."
        ),
        category=EvidenceCategory.OFFER,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_ORGANIZATION_NAME",
        title="Organization name",
        description=(
            "The offer submission must identify the submitting "
            "organization."
        ),
        category=EvidenceCategory.OFFER,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_CONTACT_INFORMATION",
        title="Primary and secondary contacts",
        description=(
            "The submission must provide primary and secondary "
            "points of contact, including mailing addresses, "
            "phone numbers, and email addresses."
        ),
        category=EvidenceCategory.CORRESPONDENCE,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_REQUESTED_INFORMATION",
        title="Information requested by certified IDR entity",
        description=(
            "The party must provide information requested by the "
            "certified IDR entity relating to the offer."
        ),
        category=EvidenceCategory.OFFER,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_PROVIDER_EMPLOYEE_SIZE",
        title="Provider organization employee-size category",
        description=(
            "Providers and facilities must specify the applicable "
            "employee-size category: fewer than 20, 20-50, 51-100, "
            "101-500, or more than 500 employees."
        ),
        category=EvidenceCategory.FACILITY_INFORMATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_PROVIDER_SPECIALTY",
        title="Provider practice specialty or facility type",
        description=(
            "Providers must provide their practice specialty. "
            "Facilities must provide their facility type."
        ),
        category=EvidenceCategory.PROVIDER_CREDENTIALS,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
    ),
    _requirement(
        code="OFFER_BATCHED_QPA_DETAILS",
        title="Different QPAs for batched items",
        description=(
            "When batched items or services have different QPAs, "
            "the relevant different QPAs must be provided. Parties "
            "may provide different offers for those items or services."
        ),
        category=EvidenceCategory.QPA,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=True,
        blocks_readiness=True,
        source_section="6.1.1",
        source_page=20,
        applicability_reason=(
            "Applicable only when a batched dispute contains "
            "items or services with different QPAs."
        ),
    ),
    _requirement(
        code="OFFER_DOWNCODING_INFORMATION",
        title="Downcoding explanation and adjusted QPA",
        description=(
            "Where the QPA is based on a downcoded service code or "
            "modifier, either party may submit a statement that "
            "downcoding occurred, an explanation of the changes, "
            "and the QPA that would have applied without downcoding."
        ),
        category=EvidenceCategory.QPA,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="6.1.1",
        source_page=20,
        applicability_reason=(
            "Relevant when the QPA is based on a downcoded "
            "service code or modifier."
        ),
    ),
]


# ---------------------------------------------------------------------
# OPTIONAL SUPPORTING INFORMATION
#
# These are additional factors parties may submit. They are not
# universal mandatory document-upload requirements.
# ---------------------------------------------------------------------

OPTIONAL_SUPPORTING_REQUIREMENTS = [
    _requirement(
        code="SUPPORT_PROVIDER_QUALIFICATIONS",
        title="Provider training, experience, quality and outcomes",
        description=(
            "Optional supporting information about the provider's "
            "or facility's training, experience, quality, and "
            "outcomes measurements."
        ),
        category=EvidenceCategory.PROVIDER_CREDENTIALS,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 1",
        source_page=25,
    ),
    _requirement(
        code="SUPPORT_MARKET_SHARE",
        title="Regional market share information",
        description=(
            "Optional information about the market share held by "
            "the provider, facility, or plan in the geographic "
            "region where the service was provided."
        ),
        category=EvidenceCategory.MARKET_INFORMATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 1",
        source_page=25,
    ),
    _requirement(
        code="SUPPORT_PATIENT_ACUITY",
        title="Patient acuity or service complexity",
        description=(
            "Optional information about patient acuity or the "
            "complexity of furnishing the disputed service."
        ),
        category=EvidenceCategory.CLINICAL,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 1",
        source_page=25,
    ),
    _requirement(
        code="SUPPORT_FACILITY_CHARACTERISTICS",
        title="Facility teaching status, case mix and scope",
        description=(
            "Optional information about facility teaching status, "
            "case mix, and scope of services, where applicable."
        ),
        category=EvidenceCategory.FACILITY_INFORMATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 1",
        source_page=25,
    ),
    _requirement(
        code="SUPPORT_NETWORK_NEGOTIATION",
        title="Network negotiation history",
        description=(
            "Optional information demonstrating good-faith efforts "
            "or lack of efforts to enter network agreements, "
            "including applicable contracted rates during the "
            "previous four plan years."
        ),
        category=EvidenceCategory.NETWORK_NEGOTIATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 1",
        source_page=25,
    ),
    _requirement(
        code="SUPPORT_ADDITIONAL_QPA_INFORMATION",
        title="Additional relevant QPA information",
        description=(
            "Optional additional information relevant to the "
            "submitted QPA, provided it does not include "
            "prohibited factors."
        ),
        category=EvidenceCategory.QPA,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 1",
        source_page=26,
    ),
]


AIR_AMBULANCE_SUPPORTING_REQUIREMENTS = [
    _requirement(
        code="AIR_SUPPORT_QUALITY_OUTCOMES",
        title="Air ambulance quality and outcomes",
        description=(
            "Optional quality and outcomes measurements of the "
            "air ambulance provider."
        ),
        category=EvidenceCategory.PROVIDER_CREDENTIALS,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
    _requirement(
        code="AIR_SUPPORT_PATIENT_ACUITY",
        title="Air ambulance patient acuity or complexity",
        description=(
            "Optional information about patient acuity or the "
            "complexity of providing the air ambulance service."
        ),
        category=EvidenceCategory.CLINICAL,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
    _requirement(
        code="AIR_SUPPORT_MEDICAL_PERSONNEL",
        title="Medical personnel qualifications",
        description=(
            "Optional information about the training, experience, "
            "and quality of medical personnel furnishing the "
            "air ambulance service."
        ),
        category=EvidenceCategory.PROVIDER_CREDENTIALS,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
    _requirement(
        code="AIR_SUPPORT_VEHICLE_CAPABILITY",
        title="Air ambulance vehicle and clinical capability",
        description=(
            "Optional information about the air ambulance vehicle "
            "type and its clinical capability level."
        ),
        category=EvidenceCategory.FACILITY_INFORMATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
    _requirement(
        code="AIR_SUPPORT_PICKUP_DENSITY",
        title="Pickup location population density",
        description=(
            "Optional information about the population density "
            "at the pickup location, such as urban, suburban, "
            "rural, or frontier."
        ),
        category=EvidenceCategory.MARKET_INFORMATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
    _requirement(
        code="AIR_SUPPORT_NETWORK_NEGOTIATION",
        title="Air ambulance network negotiation history",
        description=(
            "Optional information about good-faith efforts to "
            "enter network agreements and applicable contracted "
            "rates during the previous four plan years."
        ),
        category=EvidenceCategory.NETWORK_NEGOTIATION,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
    _requirement(
        code="AIR_SUPPORT_ADDITIONAL_QPA_INFORMATION",
        title="Additional relevant air ambulance QPA information",
        description=(
            "Optional additional information relevant to the "
            "submitted QPA, provided it does not include "
            "prohibited factors."
        ),
        category=EvidenceCategory.QPA,
        stage=EvidenceStage.OFFER_SUBMISSION,
        mandatory=False,
        blocks_readiness=False,
        source_section="7.5, Table 2",
        source_page=26,
    ),
]


def get_evidence_checklist(
    *,
    stage: EvidenceStage,
    service_type: str | None = None,
    include_optional: bool = True,
) -> list[EvidenceChecklistRequirement]:
    """
    Return the evidence checklist for the requested IDR stage.

    GENERAL returns requirements across all stages.

    service_type may identify an air ambulance dispute. Air ambulance
    supporting factors are not applied to non-air ambulance disputes.

    Optional supporting factors are excluded when include_optional=False.
    """

    normalized_service_type = (service_type or "").strip().lower()

    is_air_ambulance = (
        "air ambulance" in normalized_service_type
        or normalized_service_type in {"air_ambulance", "air-ambulance"}
    )

    stage_requirements: dict[
        EvidenceStage,
        Iterable[EvidenceChecklistRequirement],
    ] = {
        EvidenceStage.INITIATION: INITIATION_REQUIREMENTS,
        EvidenceStage.ENTITY_SELECTION: ENTITY_SELECTION_REQUIREMENTS,
        EvidenceStage.OFFER_SUBMISSION: OFFER_SUBMISSION_REQUIREMENTS,
    }

    if stage == EvidenceStage.GENERAL:
        selected: list[EvidenceChecklistRequirement] = (
            INITIATION_REQUIREMENTS
            + ENTITY_SELECTION_REQUIREMENTS
            + OFFER_SUBMISSION_REQUIREMENTS
        )
    else:
        selected = list(stage_requirements.get(stage, []))

    if include_optional:
        if stage in {
            EvidenceStage.GENERAL,
            EvidenceStage.OFFER_SUBMISSION,
        }:
            selected.extend(OPTIONAL_SUPPORTING_REQUIREMENTS)

            if is_air_ambulance:
                selected.extend(AIR_AMBULANCE_SUPPORTING_REQUIREMENTS)

    return selected
