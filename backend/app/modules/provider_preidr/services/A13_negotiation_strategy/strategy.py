"""Build internal negotiation plans from verified upstream results."""

import re
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN, localcontext
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.schemas import (
    CreateNegotiationStrategy, FederalIdrComparison, NegotiationStrategy, StrategyTalkingPoint,
)
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.models.carc_rarc_assessment import CarcRarcAssessmentRecord
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_review_repository import (
    EvidenceReviewRepository,
)

from .payer_context import payer_talking_point
from .repository import append_strategy
from .service import NegotiationStrategyBlocked, compare_federal_idr


def _talking_points(
    db: Session, request: CreateNegotiationStrategy, comparison: FederalIdrComparison, organization_id: UUID,
) -> list[StrategyTalkingPoint]:
    points = [
        StrategyTalkingPoint(
            agent="A05", result_id=comparison.eligibility_determination_id,
            statement="The saved eligibility determination identifies the Federal IDR process for this claim.",
        ),
        StrategyTalkingPoint(
            agent="A06", result_id=comparison.deadline_assessment_id,
            statement=f"The reviewed filing window runs from {comparison.filing_window_start} to {comparison.filing_window_end}.",
        ),
    ]
    if request.a04_assessment_id is not None:
        record = CarcRarcAssessmentRecord
        assessment = db.scalar(select(record).join(
            CanonicalClaim,
            (CanonicalClaim.canonical_claim_id == record.claim_id)
            & (CanonicalClaim.registration_version == record.claim_version),
        ).where(
            record.assessment_id == request.a04_assessment_id,
            record.claim_id == comparison.claim_id,
            record.provider_organization_id == organization_id,
        ))
        if assessment is None:
            raise NegotiationStrategyBlocked("A04 assessment does not match the current claim and organization.")
        codes = [code for group in (assessment.carc_codes, assessment.rarc_codes) for code in group
                 if isinstance(code, str) and re.fullmatch(r"[A-Z0-9-]{1,16}", code)]
        if codes:
            points.append(StrategyTalkingPoint(
                agent="A04", result_id=assessment.assessment_id,
                statement=f"The saved remittance interpretation records these adjustment or remark codes: {', '.join(dict.fromkeys(codes))}.",
            ))

    if request.a10_assessment_id is not None:
        reviews = [
            row for row in EvidenceReviewRepository().find_by_assessment(
                db, assessment_id=request.a10_assessment_id, organization_id=organization_id,
            ) if row.dispute_id == comparison.dispute_id
        ]
        if not reviews:
            raise NegotiationStrategyBlocked("A10 reviews do not match the dispute and organization.")
        for review in reviews:
            if review.decision != "SATISFIED":
                continue
            try:
                documents = {UUID(item["document_id"]) for item in review.source_references}
            except (KeyError, TypeError, ValueError) as exc:
                raise NegotiationStrategyBlocked("A10 review has invalid source references.") from exc
            if not documents:
                continue
            visible = set(db.execute(text("""
                SELECT document_id FROM public.document
                WHERE document_id = ANY(:documents) AND organization_id = :organization
                  AND dispute_id = :dispute
            """), {
                "documents": list(documents), "organization": organization_id, "dispute": comparison.dispute_id,
            }).scalars())
            if visible != documents:
                raise NegotiationStrategyBlocked("A10 review cites evidence outside the current dispute.")
            points.append(StrategyTalkingPoint(
                agent="A10", result_id=review.review_id,
                statement=f"An evidence reviewer marked {review.requirement_code} satisfied.",
                source_document_ids=tuple(sorted(documents)),
            ))
    if request.a14_profile is not None:
        points.append(payer_talking_point(
            db, reference=request.a14_profile, organization_id=organization_id, claim_id=comparison.claim_id,
        ))
    return points


def _offer_amounts(request: CreateNegotiationStrategy, comparison: FederalIdrComparison) -> tuple[Decimal, Decimal, Decimal]:
    if request.currency != "USD":
        raise NegotiationStrategyBlocked("Federal IDR offer calculations require USD.")
    if request.opening_fraction < request.target_fraction:
        raise NegotiationStrategyBlocked("The opening fraction must be at least the target fraction.")
    financial = comparison.financial_comparison
    cents = Decimal("0.01")
    with localcontext() as context:
        context.prec = 40
        gross = financial.alternative_gross_recovery_if_successful
        opening = (gross * request.opening_fraction).quantize(cents, rounding=ROUND_DOWN)
        target = (gross * request.target_fraction).quantize(cents, rounding=ROUND_DOWN)
        floor = max(Decimal(0), financial.expected_net_alternative).quantize(cents, rounding=ROUND_CEILING)
    if target < floor:
        raise NegotiationStrategyBlocked("The target implied by the supplied policy is below the confidential floor.")
    return opening, target, floor


def build_strategy(
    db: Session, *, request: CreateNegotiationStrategy, organization_id: UUID,
) -> tuple[dict, dict]:
    comparison = compare_federal_idr(db, request=request, authorized_organization_id=organization_id)
    opening, target, floor = _offer_amounts(request, comparison)
    points = _talking_points(db, request, comparison, organization_id)
    summary = {
        "schema_version": "1.0",
        "claim_id": str(comparison.claim_id),
        "currency": request.currency,
        "recommended_opening_offer": str(opening),
        "target_settlement_amount": str(target),
        "consolidation_id": str(request.consolidation_id),
        "consolidation_version": request.consolidation_version,
        "eligibility_determination_id": str(request.eligibility_determination_id),
        "deadline_assessment_id": str(request.deadline_assessment_id),
        "a04_assessment_id": str(request.a04_assessment_id) if request.a04_assessment_id else None,
        "a10_assessment_id": str(request.a10_assessment_id) if request.a10_assessment_id else None,
        "a14_profile": request.a14_profile.model_dump(mode="json") if request.a14_profile else None,
        "talking_points": [point.model_dump(mode="json") for point in points],
        "draft_negotiation_message": (
            "Please review the out-of-network payment for the item or service identified in the accompanying "
            f"dispute materials. We propose an additional payment of {request.currency} {opening} to resolve "
            "the payment dispute. Please share your response and any supporting payment information."
        ),
    }
    confidential = {
        "currency": request.currency,
        "minimum_acceptable_amount": str(floor),
        "comparison": comparison.model_dump(mode="json"),
        "opening_fraction": str(request.opening_fraction),
        "target_fraction": str(request.target_fraction),
    }
    return summary, confidential


def run_negotiation_strategy(
    db: Session, *, request: CreateNegotiationStrategy, organization_id: UUID,
    created_by: UUID, strategy_id: UUID, previous: NegotiationStrategy | None = None,
    expected_claim_id: UUID | None = None,
) -> NegotiationStrategy:
    """Persist a provider-authorized strategy in the caller's transaction."""
    if previous is not None and (previous.organization_id != organization_id or previous.strategy_id != strategy_id):
        raise NegotiationStrategyBlocked("The prior strategy is unavailable in this scope.")
    if previous is not None and request.dispute_id != previous.dispute_id:
        raise NegotiationStrategyBlocked("A strategy revision must retain the original dispute.")
    summary, terms = build_strategy(db, request=request, organization_id=organization_id)
    if expected_claim_id is not None and UUID(summary["claim_id"]) != expected_claim_id:
        raise NegotiationStrategyBlocked("The strategy inputs belong to a different claim.")
    if previous is not None and UUID(summary["claim_id"]) != previous.claim_id:
        raise NegotiationStrategyBlocked("A strategy revision must retain the original claim.")
    saved = append_strategy(
        db, organization_id=organization_id, strategy_id=strategy_id,
        version=previous.version + 1 if previous else 1, dispute_id=request.dispute_id,
        created_by=created_by, summary=summary, confidential_terms=terms,
    )
    if saved is None:
        raise NegotiationStrategyBlocked("A newer strategy version already exists.")
    return saved
