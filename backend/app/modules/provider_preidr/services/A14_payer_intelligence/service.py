from collections import defaultdict
from decimal import Decimal, localcontext
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, aliased

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.code_catalog import normalize_code
from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import (
    AssessmentSource,
    PayerCohortProfile,
    PayerCohortRequest,
    RemittanceCodeFrequency,
    SavedPayerProfile,
)
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.models.carc_rarc_assessment import CarcRarcAssessmentRecord
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.models.referenced_tables import metadata
from .repository import append_profile


class PayerProfileBlocked(ValueError):
    """The requested profile cannot be saved."""


def run_payer_profile(
    db: Session, *, request: PayerCohortRequest, organization_id: UUID, created_by: UUID,
    profile_id: UUID, version: int,
) -> SavedPayerProfile:
    result = analyze_payer_cohort(db, request=request, authorized_organization_id=organization_id)
    if not result.in_scope_claim_count:
        raise PayerProfileBlocked("No claims match the payer, dates, and organization.")
    saved = append_profile(
        db, organization_id=organization_id, profile_id=profile_id, version=version,
        created_by=created_by, cohort=request, result=result,
    )
    if saved is None:
        raise PayerProfileBlocked("A newer payer profile version already exists.")
    return saved


def _cohort_statement(request: PayerCohortRequest, organization_id: UUID):
    claim = CanonicalClaim
    intake = ClaimIntake
    assessment = CarcRarcAssessmentRecord
    successor = aliased(CanonicalClaim)
    newer = aliased(CarcRarcAssessmentRecord)
    payer = metadata.tables["public.organization"]
    superseded = select(successor.canonical_claim_id).where(
        successor.supersedes_canonical_claim_id == claim.canonical_claim_id,
    ).exists()
    newer_or_tied = select(newer.assessment_id).where(
        newer.claim_id == assessment.claim_id,
        newer.claim_version == assessment.claim_version,
        newer.provider_organization_id == assessment.provider_organization_id,
        newer.assessment_id != assessment.assessment_id,
        newer.created_at >= assessment.created_at,
    ).exists()
    return (
        select(claim.canonical_claim_id, claim.registration_version, assessment)
        .select_from(claim)
        .join(intake, and_(
            intake.intake_id == claim.intake_id,
            intake.provider_organization_id == claim.provider_organization_id,
        ))
        .join(payer, payer.c.organization_id == intake.payer_organization_id)
        .outerjoin(assessment, and_(
            assessment.claim_id == claim.canonical_claim_id,
            assessment.claim_version == claim.registration_version,
            assessment.provider_organization_id == claim.provider_organization_id,
            ~newer_or_tied,
        ))
        .where(
            claim.provider_organization_id == organization_id,
            claim.canonical_claim_id.in_(request.claim_ids),
            payer.c.organization_id == request.payer_organization_id,
            payer.c.organization_type == "PAYER",
            intake.date_of_service.between(request.service_date_from, request.service_date_through),
            ~superseded,
        )
        .order_by(claim.canonical_claim_id)
    )


def _fraction(numerator: int, denominator: int) -> Decimal:
    with localcontext() as context:
        context.prec = 28
        return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.000001"))


def _reported_codes(assessment: CarcRarcAssessmentRecord) -> set[tuple[Literal["CARC", "RARC"], str]]:
    codes = {("CARC", normalize_code(code)) for code in assessment.carc_codes if isinstance(code, str)}
    codes.update(("RARC", normalize_code(code)) for code in assessment.rarc_codes if isinstance(code, str))
    interpretations = [*assessment.claim_level_codes, *(item for group in assessment.line_level_codes.values() for item in group)]
    for item in interpretations:
        if isinstance(item, dict) and item.get("code_type") in {"CARC", "RARC"} and isinstance(item.get("code"), str):
            codes.add((item["code_type"], normalize_code(item["code"])))
    return {(code_type, code) for code_type, code in codes if code and code.isalnum()}


def analyze_payer_cohort(
    db: Session, *, request: PayerCohortRequest, authorized_organization_id: UUID,
) -> PayerCohortProfile:
    """Describe persisted A04 observations in the requested service-date cohort."""
    rows = db.execute(_cohort_statement(request, authorized_organization_id)).all()
    sources = []
    observations = defaultdict(set)
    claims_with_codes = 0
    downcoding_flags = 0
    for claim_id, claim_version, assessment in rows:
        if assessment is None:
            continue
        sources.append(AssessmentSource(
            claim_id=claim_id, claim_version=claim_version, assessment_id=assessment.assessment_id,
            assessment_created_at=assessment.created_at, rule_or_model_version=assessment.rule_or_model_version,
        ))
        codes = _reported_codes(assessment)
        downcoding_flags += assessment.is_downcoded
        claims_with_codes += bool(codes)
        for key in codes:
            observations[key].add(claim_id)

    assessed = len(sources)
    frequencies = tuple(
        RemittanceCodeFrequency(
            code_type=code_type, code=code, claim_count=len(claim_ids),
            claim_ids=tuple(sorted(claim_ids)),
            fraction_of_assessed_claims=_fraction(len(claim_ids), assessed),
        )
        for (code_type, code), claim_ids in sorted(observations.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    )
    return PayerCohortProfile(
        organization_id=authorized_organization_id,
        payer_organization_id=request.payer_organization_id,
        service_date_from=request.service_date_from,
        service_date_through=request.service_date_through,
        requested_claim_count=len(request.claim_ids), in_scope_claim_count=len(rows),
        assessed_claim_count=assessed, assessed_claims_with_reported_codes=claims_with_codes,
        claims_flagged_for_downcoding=downcoding_flags,
        downcoding_flag_fraction=_fraction(downcoding_flags, assessed) if assessed else None,
        code_frequencies=frequencies, assessment_sources=tuple(sources),
    )
