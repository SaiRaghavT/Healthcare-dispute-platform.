"""Authoritative CMS regulatory sources for Agent A07 — Batching Intelligence.

Contains verifiable statutory and administrative citations under 45 CFR § 149.510,
the Federal IDR Operations Final Rule (91 FR 33900), and the October 29, 2026 CMS
Batching and Bundling Guidance.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional


@dataclass(frozen=True)
class RegulatorySource:
    source_id: str
    title: str
    citation: str
    official_url: str
    publication_date: date
    effective_date: date
    applicability_date: Optional[date]
    summary: str


A07_REGULATORY_SOURCES: Dict[str, RegulatorySource] = {
    "CMS-BATCHING-GUIDANCE-2026": RegulatorySource(
        source_id="CMS-BATCHING-GUIDANCE-2026",
        title="CMS Federal Independent Dispute Resolution Guidance for Treatment of Batched and Bundled Qualified IDR Items and Services",
        citation="CMS IDR Guidance (Oct 29, 2026)",
        official_url="https://www.cms.gov/sites/default/files/2026-10/idr-batching-bundling-guidance.pdf",
        publication_date=date(2026, 10, 29),
        effective_date=date(2026, 11, 1),
        applicability_date=date(2026, 11, 1),
        summary="Establishes updated batching standards for open negotiations commencing on or after Nov 1, 2026, including the 3 similar-condition pathways, 50-line-item limit, specialty CPT ranges, and 30-business-day cooling off.",
    ),
    "FED-REG-91-FR-33900": RegulatorySource(
        source_id="FED-REG-91-FR-33900",
        title="Federal Independent Dispute Resolution Operations Final Rule",
        citation="91 FR 33900",
        official_url="https://www.cms.gov/files/document/federal-independent-dispute-resolution-operations-final-rule.pdf",
        publication_date=date(2026, 6, 4),
        effective_date=date(2026, 8, 3),
        applicability_date=date(2026, 11, 1),
        summary="Codifies 45 CFR § 149.510(c)(3) batching criteria, 50 line-item ceiling, and four-business-day open negotiation completion window prior to IDR initiation.",
    ),
    "ECFR-45-CFR-149-510": RegulatorySource(
        source_id="ECFR-45-CFR-149-510",
        title="Electronic Code of Federal Regulations — 45 CFR § 149.510(c)(3) & (c)(4)",
        citation="45 CFR § 149.510",
        official_url="https://www.ecfr.gov/current/title-45/section-149.510",
        publication_date=date(2026, 6, 4),
        effective_date=date(2026, 8, 3),
        applicability_date=date(2026, 11, 1),
        summary="Statutory basis for batched disputes: same provider/facility (NPI/TIN), same group health plan or health insurance issuer, same or similar items/services, and 30-business-day furnishing window.",
    ),
    "CMS-BATCHING-HISTORICAL": RegulatorySource(
        source_id="CMS-BATCHING-HISTORICAL",
        title="Interim Final Rules with Request for Comments — Requirements Related to Surprise Billing; Part II",
        citation="86 FR 55980; 45 CFR § 149.510 (Historical)",
        official_url="https://www.cms.gov/nosurprises/policies-and-resources/overview-of-rules-and-fact-sheets",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        summary="Historical batching rules applying to open negotiation periods beginning prior to November 1, 2026 (including 90-calendar-day cooling-off period and absence of 50-line-item limit).",
    ),
}
