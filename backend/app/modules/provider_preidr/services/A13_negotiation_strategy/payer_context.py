"""Match a current A14 profile to the payer of an A13 claim."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.schemas import StrategyTalkingPoint
from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import PayerProfileReference
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.repository import get_profile
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.service import analyze_payer_cohort

from .service import NegotiationStrategyBlocked


def payer_talking_point(
    db: Session, *, reference: PayerProfileReference, organization_id: UUID, claim_id: UUID,
) -> StrategyTalkingPoint:
    saved = get_profile(db, organization_id=organization_id, profile_id=reference.profile_id)
    if saved is None or saved.result.organization_id != organization_id:
        raise NegotiationStrategyBlocked("A14 profile is unavailable for this organization.")
    if saved.version != reference.version:
        raise NegotiationStrategyBlocked("The requested A14 profile version has been superseded.")
    payer = db.scalar(
        select(ClaimIntake.payer_organization_id)
        .select_from(CanonicalClaim)
        .join(ClaimIntake, ClaimIntake.intake_id == CanonicalClaim.intake_id)
        .where(
            CanonicalClaim.canonical_claim_id == claim_id,
            CanonicalClaim.provider_organization_id == organization_id,
            ClaimIntake.provider_organization_id == organization_id,
        )
    )
    if payer is None or saved.result.payer_organization_id != payer or saved.cohort.payer_organization_id != payer:
        raise NegotiationStrategyBlocked("The A14 profile does not match the claim's payer.")
    current = analyze_payer_cohort(db, request=saved.cohort, authorized_organization_id=organization_id)
    if current != saved.result:
        raise NegotiationStrategyBlocked("A14 cohort evidence has changed. Save a new profile version before using it.")
    if current.assessed_claim_count == 0:
        raise NegotiationStrategyBlocked("The A14 profile has no assessed claims.")

    recurring = [
        f"{item.code_type} {item.code} on {item.claim_count} claims"
        for item in current.code_frequencies if item.claim_count >= 2
    ][:3]
    observation = (
        f"Recurring observations include {', '.join(recurring)}."
        if recurring else "No code was recorded on more than one assessed claim."
    )
    statement = (
        f"From {current.service_date_from} through {current.service_date_through}, "
        f"{current.assessed_claim_count} of {current.in_scope_claim_count} in-scope claims had A04 assessments. "
        f"{observation} Use this history as review context for the present claim."
    )
    return StrategyTalkingPoint(
        agent="A14", result_id=saved.profile_id, result_version=saved.version, statement=statement,
    )
