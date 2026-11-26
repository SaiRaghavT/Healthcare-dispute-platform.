from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import dialect

from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import (
    PayerCohortRequest, PayerCohortProfile, PayerProfileReference, RemittanceCodeFrequency, SavedPayerProfile,
)
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy import payer_context
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.service import NegotiationStrategyBlocked
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.comparison import compare_profiles
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.methodology import METHODOLOGY
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.service import analyze_payer_cohort


def test_counts_each_code_once_per_assessed_claim_and_preserves_provenance():
    org, payer, first, second, unassessed = [uuid4() for _ in range(5)]
    request = PayerCohortRequest(
        payer_organization_id=payer, claim_ids=(first, second, unassessed),
        service_date_from=date(2026, 1, 1), service_date_through=date(2026, 11, 26),
    )
    baseline = dict(created_at=datetime.now(timezone.utc), rule_or_model_version="a04-test",
                    rarc_codes=[], claim_level_codes=[], line_level_codes={})
    a = SimpleNamespace(**(baseline | dict(
        assessment_id=uuid4(), is_downcoded=True, carc_codes=["CO-45", "45"],
        line_level_codes={"1": [{"code_type": "RAR C", "code": "BAD"}, {"code_type": "RARC", "code": "N56"}]},
    )))
    b = SimpleNamespace(**baseline, assessment_id=uuid4(), is_downcoded=False, carc_codes=["45"])
    db = Mock()
    db.execute.return_value.all.return_value = [(first, 2, a), (second, 1, b), (unassessed, 1, None)]
    profile = analyze_payer_cohort(db, request=request, authorized_organization_id=org)
    assert profile.in_scope_claim_count == 3
    assert profile.assessed_claim_count == profile.assessed_claims_with_reported_codes == 2
    assert profile.methodology_version == METHODOLOGY.version
    assert profile.downcoding_flag_fraction == Decimal("0.5")
    assert [(item.code, item.claim_count) for item in profile.code_frequencies] == [("45", 2), ("N56", 1)]
    assert profile.assessment_sources[0].claim_version == 2
    assert profile.assessment_sources[0].assessment_id == a.assessment_id
    sql = db.execute.call_args.args[0].compile(dialect=dialect())
    assert org in sql.params.values() and payer in sql.params.values()
    assert "supersedes_canonical_claim_id" in str(sql)


def test_empty_cohort_coverage_has_no_defined_downcoding_fraction():
    request = PayerCohortRequest(
        payer_organization_id=uuid4(), claim_ids=(uuid4(),),
        service_date_from=date(2026, 1, 1), service_date_through=date(2026, 11, 26),
    )
    db = Mock()
    db.execute.return_value.all.return_value = []
    profile = analyze_payer_cohort(db, request=request, authorized_organization_id=uuid4())
    assert profile.requested_claim_count == 1 and profile.assessed_claim_count == 0
    assert profile.downcoding_flag_fraction is None and not profile.code_frequencies
    with pytest.raises(ValidationError, match="only once"):
        PayerCohortRequest.model_validate(request.model_dump() | {"claim_ids": request.claim_ids * 2})


@pytest.fixture
def saved_profile():
    request = PayerCohortRequest(
        payer_organization_id=uuid4(), claim_ids=(uuid4(),),
        service_date_from=date(2026, 10, 1), service_date_through=date(2026, 10, 31),
    )
    return SavedPayerProfile(
        profile_id=uuid4(), version=1, created_by=uuid4(), created_at=datetime.now(timezone.utc),
        cohort=request,
        result=PayerCohortProfile(
            **request.model_dump(exclude={"claim_ids"}), organization_id=uuid4(),
            requested_claim_count=1, in_scope_claim_count=1, assessed_claim_count=1,
            assessed_claims_with_reported_codes=1, claims_flagged_for_downcoding=1,
            downcoding_flag_fraction=Decimal(1), assessment_sources=(),
            code_frequencies=(RemittanceCodeFrequency(
                code_type="CARC", code="45", claim_count=1, claim_ids=request.claim_ids,
                fraction_of_assessed_claims=Decimal(1),
            ),),
        ),
    )


def test_comparison_reports_coverage_rate_changes_and_missing_denominators(saved_profile):
    baseline = saved_profile
    comparison = baseline.model_copy(update={
        "version": 2, "result": baseline.result.model_copy(update={
            "code_frequencies": (), "claims_flagged_for_downcoding": 0,
        }),
    })
    result = compare_profiles(baseline, comparison)
    assert result.baseline.assessed_claim_count == 1
    assert result.methodology_version == METHODOLOGY.version
    assert METHODOLOGY.rate_denominator == "claims_with_a04_assessment"
    assert all(source.url.host == "www.cms.gov" for source in METHODOLOGY.sources)
    assert result.remittance_codes[0].percentage_point_change == Decimal("-100")
    assert result.downcoding.percentage_point_change == Decimal("-100")
    unavailable = comparison.model_copy(update={
        "result": comparison.result.model_copy(update={"assessed_claim_count": 0}),
    })
    assert compare_profiles(baseline, unavailable).downcoding.percentage_point_change is None
    with pytest.raises(ValueError, match="distinct"):
        compare_profiles(baseline, baseline)


def test_a13_accepts_only_current_matching_payer_profile(saved_profile, monkeypatch):
    saved = saved_profile
    org = saved.result.organization_id
    claim = saved.cohort.claim_ids[0]
    reference = PayerProfileReference(profile_id=saved.profile_id, version=saved.version)
    db = Mock()
    db.scalar.return_value = saved.cohort.payer_organization_id
    monkeypatch.setattr(payer_context, "get_profile", lambda *args, **kwargs: saved)
    monkeypatch.setattr(payer_context, "analyze_payer_cohort", lambda *args, **kwargs: saved.result)

    def read(selected=reference):
        return payer_context.payer_talking_point(db, reference=selected, organization_id=org, claim_id=claim)

    point = read()
    assert point.agent == "A14" and point.result_id == saved.profile_id and point.result_version == 1
    with pytest.raises(NegotiationStrategyBlocked, match="superseded"):
        read(reference.model_copy(update={"version": 2}))
    db.scalar.return_value = uuid4()
    with pytest.raises(NegotiationStrategyBlocked, match="does not match"):
        read()
    db.scalar.return_value = saved.cohort.payer_organization_id
    monkeypatch.setattr(
        payer_context, "analyze_payer_cohort",
        lambda *args, **kwargs: saved.result.model_copy(update={"assessed_claim_count": 0}),
    )
    with pytest.raises(NegotiationStrategyBlocked, match="evidence has changed"):
        read()
