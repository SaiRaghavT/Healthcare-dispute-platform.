"""Source-backed guidance for interpreting A14 results."""

from datetime import date

from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import (
    PayerMethodology, PayerMethodologySource,
)


METHODOLOGY = PayerMethodology(
    sources_reviewed_on=date(2026, 11, 26),
    cohort_interpretation=(
        "Rates describe the selected provider's assessed claims in the service-date window. "
        "Each code is counted once per claim. Compare coverage and overlapping claims before interpreting "
        "a change in rates. These observations alone cannot establish a payer-wide rate or cause."
    ),
    remittance_interpretation=(
        "CARCs explain payment adjustments and RARCs provide related details. "
        "An adjustment can reflect coverage, a contract, another payer, or patient cost sharing. "
        "Review the original remittance and its group codes before drawing a claim-level conclusion."
    ),
    cms_idr_data_scope=(
        "CMS Federal IDR public use files describe selected payment determinations closed in the reporting "
        "quarter. They exclude line items such as ineligible and withdrawn disputes and can contain "
        "unreported, suppressed, or redacted values. A14 uses the provider's A04 cohort as its data source. "
        "CMS public determination data should be analyzed separately from open-negotiation settlements."
    ),
    sources=(
        PayerMethodologySource(
            title="CMS Health Care Payment and Remittance Advice and Electronic Funds Transfer",
            url="https://www.cms.gov/priorities/key-initiatives/burden-reduction/administrative-simplification/transactions/health-care-payment-remittance-advice-electronic-funds-transfer",
        ),
        PayerMethodologySource(
            title="CMS Health Care Payment and Remittance Advice",
            url="https://www.cms.gov/medicare/coding-billing/electronic-billing/health-care-payment-remittance-advice",
        ),
        PayerMethodologySource(
            title="CMS Federal IDR Public Use Files General Information",
            url="https://www.cms.gov/files/document/federal-idr-puf-general-information.pdf",
        ),
        PayerMethodologySource(
            title="CMS Federal IDR Reports and Data Dictionary",
            url="https://www.cms.gov/initiatives/no-surprise-billing/overview/policies-resources/independent-dispute-resolution-reports",
        ),
    ),
)
