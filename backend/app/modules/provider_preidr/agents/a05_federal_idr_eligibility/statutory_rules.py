"""Statutory rule definitions and regulatory constants for the No Surprises Act (45 CFR § 149)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Set, Tuple

# Statutory Place of Service (POS) codes
POS_EMERGENCY_ROOM: str = "23"
POS_INPATIENT_HOSPITAL: str = "21"
POS_OUTPATIENT_ON_CAMPUS: str = "22"
POS_OUTPATIENT_OFF_CAMPUS: str = "19"
POS_AMBULATORY_SURGICAL_CENTER: str = "24"
POS_AIR_AMBULANCE: str = "42"
POS_GROUND_AMBULANCE: str = "41"

HOSPITAL_OR_ASC_FACILITY_POS: Set[str] = {
    POS_INPATIENT_HOSPITAL,
    POS_OUTPATIENT_ON_CAMPUS,
    POS_OUTPATIENT_OFF_CAMPUS,
    POS_AMBULATORY_SURGICAL_CENTER,
}

# Ancillary specialties for which Notice and Consent waiver is statutorily prohibited
# Under 45 CFR § 149.410 / § 149.420, providers in these specialties can NEVER balance bill
# or rely on patient consent waivers to bypass NSA protections:
ANCILLARY_SPECIALTIES_NO_WAIVER: Set[str] = {
    "ANESTHESIOLOGY",
    "PATHOLOGY",
    "RADIOLOGY",
    "NEONATOLOGY",
    "EMERGENCY_MEDICINE",
    "DIAGNOSTIC_LABORATORY",
    "ASSISTANT_SURGEON",
    "HOSPITALIST",
    "INTENSIVIST",
}

# CMS-approved Specified State Law processes (45 CFR § 149.510(a))
# Fully insured commercial plans in these states are subject to state dispute resolution,
# whereas self-insured ERISA plans remain strictly under Federal NSA jurisdiction:
APPROVED_SPECIFIED_STATE_PROCESSES: Dict[str, str] = {
    "TX": "Texas Department of Insurance (TDI) Balance Billing Independent Review",
    "NY": "New York Department of Financial Services (DFS) Dispute Resolution Process",
    "CA": "California Independent Medical Review (IMR) / AB 72 Arbitration",
    "GA": "Georgia Surprise Billing Consumer Protection Act Arbitration",
    "WA": "Washington Balance Billing Protection Act Arbitration",
    "NJ": "New Jersey Out-of-Network and Consumer Protection Act (ODR)",
    "MD": "Maryland All-Payer Model / Health Care Commission Arbitration",
    "CO": "Colorado Out-of-Network Health Care Services Act",
    "IL": "Illinois Department of Insurance Balance Billing Arbitration",
    "ME": "Maine Bureau of Insurance Dispute Resolution",
    "NM": "New Mexico Surprise Billing Protection Act",
    "VA": "Virginia Bureau of Insurance Dispute Resolution",
}

# Federal IDR Statutory Administrative Fee Schedule (45 CFR § 149.510(d)(2))
# Effective June 11, 2026: Revised CMS rulemaking reduces federal admin fee to $15.00 per party.
# Prior to June 11, 2026 (Jan 1, 2024 to June 10, 2026): Administrative fee is $115.00 per party.
ADMIN_FEE_EFFECTIVE_DATE_2026: date = date(2026, 6, 11)
FEDERAL_ADMIN_FEE_AMOUNT_2026: Decimal = Decimal("15.00")
FEDERAL_ADMIN_FEE_AMOUNT_PRE_2026: Decimal = Decimal("115.00")

# Standard default for current 2026 regulatory regime
FEDERAL_ADMIN_FEE_AMOUNT: Decimal = Decimal("15.00")


def calculate_federal_admin_fee(dispute_date: Optional[date] = None) -> Decimal:
    """
    Calculate statutory federal administrative fee per party based on dispute initiation / filing date.
    
    - On or after June 11, 2026: $15.00 per party (CMS Operations & IDR final rule).
    - Prior to June 11, 2026: $115.00 per party (CMS 2024-2026 statutory fee schedule).
    """
    if dispute_date is None:
        return FEDERAL_ADMIN_FEE_AMOUNT_2026
    if dispute_date >= ADMIN_FEE_EFFECTIVE_DATE_2026:
        return FEDERAL_ADMIN_FEE_AMOUNT_2026
    return FEDERAL_ADMIN_FEE_AMOUNT_PRE_2026

# Certified IDR Entity arbitration fee ranges (standard CMS approved ranges)
CERTIFIED_ENTITY_SINGLE_FEE_RANGE: Dict[str, Decimal] = {
    "low": Decimal("200.00"),
    "high": Decimal("840.00"),
}
CERTIFIED_ENTITY_BATCHED_FEE_RANGE: Dict[str, Decimal] = {
    "low": Decimal("268.00"),
    "high": Decimal("1173.00"),
}

# Standard Rule Version
STATUTORY_RULE_VERSION: str = "45CFR149_2026_V1"
