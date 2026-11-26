"""Descriptive changes between exact saved payer cohorts."""

from decimal import Decimal

from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import (
    CohortCoverage, CohortRateChange, PayerProfileComparison, PayerProfileReference,
    RemittanceCodeChange, SavedPayerProfile,
)

from .service import _fraction


def _coverage(profile: SavedPayerProfile) -> CohortCoverage:
    result = profile.result
    return CohortCoverage(
        reference=PayerProfileReference(profile_id=profile.profile_id, version=profile.version),
        service_date_from=result.service_date_from,
        service_date_through=result.service_date_through,
        requested_claim_count=result.requested_claim_count,
        in_scope_claim_count=result.in_scope_claim_count,
        assessed_claim_count=result.assessed_claim_count,
    )


def compare_profiles(
    baseline: SavedPayerProfile, comparison: SavedPayerProfile,
) -> PayerProfileComparison:
    left, right = baseline.result, comparison.result
    if (left.organization_id, left.payer_organization_id) != (right.organization_id, right.payer_organization_id):
        raise ValueError("Compare profiles from the same organization and payer.")
    if (baseline.profile_id, baseline.version) == (comparison.profile_id, comparison.version):
        raise ValueError("Select two distinct profile versions.")

    def rates(previous: int, current: int) -> CohortRateChange:
        previous_rate = _fraction(previous, left.assessed_claim_count) if left.assessed_claim_count else None
        current_rate = _fraction(current, right.assessed_claim_count) if right.assessed_claim_count else None
        return CohortRateChange(
            baseline_claim_count=previous,
            comparison_claim_count=current,
            baseline_fraction=previous_rate,
            comparison_fraction=current_rate,
            percentage_point_change=(
                (current_rate - previous_rate) * Decimal(100)
                if current_rate is not None and previous_rate is not None else None
            ),
        )

    left_codes = {(item.code_type, item.code): item.claim_count for item in left.code_frequencies}
    right_codes = {(item.code_type, item.code): item.claim_count for item in right.code_frequencies}
    overlap = {item.claim_id for item in left.assessment_sources} & {item.claim_id for item in right.assessment_sources}
    return PayerProfileComparison(
        payer_organization_id=left.payer_organization_id,
        baseline=_coverage(baseline), comparison=_coverage(comparison),
        shared_assessed_claim_count=len(overlap),
        downcoding=rates(left.claims_flagged_for_downcoding, right.claims_flagged_for_downcoding),
        remittance_codes=tuple(
            RemittanceCodeChange(
                code_type=key[0], code=key[1], **rates(left_codes.get(key, 0), right_codes.get(key, 0)).model_dump(),
            )
            for key in sorted(left_codes.keys() | right_codes.keys())
        ),
    )
