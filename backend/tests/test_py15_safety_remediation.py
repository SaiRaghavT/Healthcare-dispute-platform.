"""Stage 2 safety and deterministic remediation tests for PY-15 Negotiation Strategy."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from uuid import UUID

import pytest
from pydantic import ValidationError

from test_py15_negotiation_strategy import (
    base,
    concession_rule,
    config,
    counteroffer,
    financial_authority,
    full_context,
    offer_rule,
    py05,
    py07,
    py08,
    py11,
    py12,
    py12_scenarios,
    py13,
    strategy_rule,
)
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import (
    FinancialAuthority,
    NegotiationAssessmentRequest,
    OfferRangeRule,
    PY15Config,
    StrategyClass,
)
from app.modules.payer_preidr.agents.py15_negotiation_strategy.service import assess_negotiation

IDENTITY = {
    "dispute_id": "D-15-S2",
    "assessment_id": "11111111-1111-1111-1111-111111111115",
    "correlation_id": "corr-py15-s2",
    "assessment_timestamp": "2026-11-11T12:00:00+00:00",
}


def s2_base(**overrides):
    data = base(**IDENTITY)
    data.update(overrides)
    return data


def s2_full_context(**overrides):
    ctx = full_context()
    ctx.update(overrides)
    for key in (
        "py07_eligibility_context",
        "py08_deadline_context",
        "py11_batching_context",
        "py12_financial_context",
        "py13_triage_context",
    ):
        if isinstance(ctx.get(key), dict):
            ctx[key]["dispute_id"] = IDENTITY["dispute_id"]
    if isinstance(ctx.get("py07_eligibility_context"), dict):
        ctx["py07_eligibility_context"].setdefault("assessment_timestamp", IDENTITY["assessment_timestamp"])
    return ctx


# 1. OfferRangeRule optional amount & model round-trips


def test_offer_range_rule_accepts_explicit_none_initial_offer_and_round_trips():
    raw = offer_rule(recommended_initial_offer=None)
    validated = OfferRangeRule.model_validate(raw)
    assert validated.recommended_initial_offer is None

    round_tripped = OfferRangeRule.model_validate(validated.model_dump(mode="python"))
    assert round_tripped.recommended_initial_offer is None

    cfg = PY15Config.model_validate(config(offer=True, offer_range_rules=[raw]))
    cfg_round_trip = PY15Config.model_validate(cfg.model_dump(mode="python"))
    result = run_py15(s2_base(**s2_full_context()), cfg_round_trip)
    assert result.offer_range.status == "AVAILABLE"
    assert result.initial_offer_recommendation.status == "NOT_CONFIGURED"


def test_offer_range_rule_rejects_nonfinite_and_extreme_decimal():
    with pytest.raises(ValidationError):
        OfferRangeRule.model_validate(offer_rule(recommended_initial_offer="NaN"))
    with pytest.raises(ValidationError):
        OfferRangeRule.model_validate(offer_rule(minimum_offer="-1"))
    with pytest.raises(ValidationError):
        OfferRangeRule.model_validate(offer_rule(maximum_offer="1e1000000"))


# 2. Counteroffer evaluation currency mismatch & incomplete policy


def test_counteroffer_currency_mismatch_never_leaks_escalation():
    eur_offer_rule = offer_rule(
        currency="EUR",
        minimum_offer="10",
        maximum_offer="40",
        financial_authority=financial_authority(currency="EUR", maximum_offer_amount="40"),
    )
    # Counteroffer is EUR (above eur_offer_rule's 40 max if range weren't blocked by USD PY-12),
    # while PY-12 context is USD: currency mismatch must fail closed with escalation_required=False.
    result = run_py15(
        s2_base(**s2_full_context(counteroffer=counteroffer(amount="90", previous="20", currency="EUR"))),
        config(offer=True, offer_range_rules=[eur_offer_rule]),
    )
    ev = result.counteroffer_evaluation
    assert ev is not None
    assert ev.status == "UNAVAILABLE"
    assert ev.within_configured_limits is None
    assert ev.may_consider_another_counteroffer is None
    assert ev.escalation_required is False
    assert result.escalation_required is False
    assert "counteroffer_currency_does_not_match_py12" in ev.missing_information


@pytest.mark.parametrize(
    "policy_override",
    [
        None,
        {"allow_another_counteroffer_when_within_limits": True, "escalate_when_outside_limits": None},
        {"allow_another_counteroffer_when_within_limits": None, "escalate_when_outside_limits": True},
    ],
)
def test_counteroffer_requires_complete_policy_before_evaluated(policy_override):
    result = run_py15(
        s2_base(**s2_full_context(counteroffer=counteroffer(amount="50", previous="40"))),
        config(offer=True, offer_range_rules=[offer_rule(counteroffer_policy=policy_override)]),
    )
    ev = result.counteroffer_evaluation
    assert ev is not None
    assert ev.status == "UNAVAILABLE"
    assert ev.within_configured_limits is None
    assert ev.may_consider_another_counteroffer is None
    assert ev.escalation_required is False
    assert "counteroffer_policy_or_context_incomplete" in result.human_review_reasons


def test_counteroffer_legitimate_out_of_range_escalation_preserved():
    result = run_py15(
        s2_base(**s2_full_context(counteroffer=counteroffer(amount="90", previous="50"))),
        config(offer=True),
    )
    ev = result.counteroffer_evaluation
    assert ev.status == "EVALUATED"
    assert ev.within_configured_limits is False
    assert ev.escalation_required is True
    assert result.escalation_required is True
    assert "counteroffer_outside_configured_limits" in result.escalation_reasons


# 3. Strategy gating vs counteroffer presence


@pytest.mark.parametrize("blocked_strategy", ["HOLD_FOR_REVIEW", "GATHER_EVIDENCE", "NO_RECOMMENDATION"])
def test_counteroffer_presence_cannot_bypass_strategy_restrictions(blocked_strategy):
    rules = [] if blocked_strategy == "NO_RECOMMENDATION" else [strategy_rule(strategy=blocked_strategy)]
    result = run_py15(
        s2_base(**s2_full_context(counteroffer=counteroffer(amount="50", previous="40"))),
        config(
            negotiation_rules=rules,
            offer=True,
            offer_range_rules=[offer_rule(recommended_initial_offer="25")],
        ),
    )
    assert result.strategy.value == blocked_strategy
    assert result.offer_range.status != "AVAILABLE"
    assert result.offer_range.minimum is None
    assert result.offer_range.maximum is None
    assert result.initial_offer_recommendation.status != "AVAILABLE"
    assert result.initial_offer_recommendation.recommended_amount is None

    ev = result.counteroffer_evaluation
    assert ev is not None
    assert ev.status == "UNAVAILABLE"
    assert ev.difference_provider_minus_payer == Decimal("10")
    assert ev.within_configured_limits is None
    assert ev.may_consider_another_counteroffer is None
    assert result.human_review_required is True


# 4. Communication draft scenario & upstream warning checks


def test_communication_draft_never_quotes_failed_unknown_or_conflicting_scenarios():
    scenarios = py12_scenarios()
    scenarios[0]["status"] = "FAIL"       # settle-a (total_exposure=45)
    scenarios[1]["status"] = "UNKNOWN"    # idr-a (total_exposure=70)
    scenarios[2]["status"] = "CONFLICT"   # correct-a (total_exposure=33)
    # close-a remains PASS (total_exposure=2)
    financial = py12(status="PASS", scenarios=scenarios)
    batching = py11(status="CONFLICT", review=True)
    batching["conflict_findings"] = [
        {
            "code": "CONFLICTING_FACILITY",
            "line_item_ids": ["L-1"],
            "field": "provider_id",
            "explanation": "Conflicting rendering provider metadata.",
        }
    ]
    triage = py13(priority=None, escalation=True, review=True)
    triage["priority_status"] = "UNKNOWN"
    triage["escalation_reasons"] = ["PY-08 overdue deadline"]

    result = run_py15(
        s2_base(
            **s2_full_context(
                py12_financial_context=financial,
                py11_batching_context=batching,
                py13_triage_context=triage,
            )
        ),
        config(strategy=False),
    )
    draft = result.communication_draft
    statements = " ".join(item.factual_statement for item in draft.factual_evidence)
    assert "45 USD" not in statements
    assert "70 USD" not in statements
    assert "33 USD" not in statements
    assert "2 USD" in statements
    assert any(item.source_agent == "PY-11" for item in draft.factual_evidence)
    assert any(
        item.source_agent == "PY-13" and "escalation" in item.factual_statement.lower()
        for item in draft.factual_evidence
    )
    assert any("PY-11" in point for point in draft.suggested_talking_points)
    assert any("PY-13" in point or "escalation" in point.lower() for point in draft.suggested_talking_points)
    assert draft.approval_status == "NOT_APPROVED"
    assert draft.send_authorized is False


# 5. Fail-closed upstream gating for PY-05, PY-11, PY-13 (even under permissive NegotiationRule)


def _permissive_negotiate_config(**extra):
    permissive = strategy_rule(
        required_contexts=["PY-12"],
        conditions=[{"field": "py12_status", "any_of": ["PASS"]}],
    )
    return config(negotiation_rules=[permissive], offer=True, concession_rules=[concession_rule()], **extra)


@pytest.mark.parametrize(
    "case_name,override_builder",
    [
        ("py05_fail", lambda: {"py05_qpa_context": py05("fail")}),
        ("py05_conflict", lambda: {"py05_qpa_context": py05("conflict")}),
        ("py11_fail", lambda: {"py11_batching_context": py11("FAIL", review=True)}),
        ("py11_conflict", lambda: {"py11_batching_context": py11("CONFLICT", review=True)}),
        (
            "py11_duplicates",
            lambda: {
                "py11_batching_context": {
                    **py11("NEEDS_REVIEW", review=True),
                    "duplicate_findings": [
                        {
                            "duplicate_type": "CONFIRMED",
                            "line_item_ids": ["L-1", "L-2"],
                            "explanation": "Duplicate claim line submitted.",
                            "human_review_required": True,
                        }
                    ],
                }
            },
        ),
        ("py13_escalation", lambda: {"py13_triage_context": py13(escalation=True, review=True)}),
        ("py13_critical_review", lambda: {"py13_triage_context": py13(priority="CRITICAL", escalation=False, review=True)}),
    ],
)
def test_upstream_blockers_fail_closed_even_without_rule_conditions(case_name, override_builder):
    payload = s2_base(
        **s2_full_context(
            **override_builder(),
            proposed_concession={"proposed_amount": "15", "currency": "USD"},
        )
    )
    result = run_py15(payload, _permissive_negotiate_config())
    assert result.strategy != StrategyClass.NEGOTIATE, case_name
    assert result.should_consider_negotiating is False
    assert result.offer_range.status == "UNAVAILABLE"
    assert result.offer_range.minimum is None
    assert result.offer_range.maximum is None
    assert result.initial_offer_recommendation.status != "AVAILABLE"
    assert result.concession_assessment is not None
    assert result.concession_assessment.status == "UNAVAILABLE"
    assert result.concession_assessment.permitted is None
    assert result.human_review_required is True
    assert result.execution_authorized is False


def test_preserves_verified_financial_and_deadline_uncertainty():
    financial = py12(status="UNKNOWN", missing_information=["initial_payment_evidence"], conflict_codes=["negative_net_payment_total"])
    deadline = py08("UNKNOWN", review=True)
    deadline["missing_event_information"] = ["remittance_notice_date"]
    deadline["conflicting_event_information"] = ["service_date"]
    cfg = config(
        negotiation_rules=[strategy_rule(required_contexts=["PY-12"], conditions=[{"field": "py12_status", "any_of": ["PASS", "UNKNOWN"]}])],
        offer=True,
        concession_rules=[concession_rule()],
    )
    result = run_py15(
        s2_base(**s2_full_context(py12_financial_context=financial, py08_deadline_context=deadline)),
        cfg,
    )
    assert result.strategy != StrategyClass.NEGOTIATE
    assert result.offer_range.status == "UNAVAILABLE"
    assert result.human_review_required is True
    assert any("initial_payment_evidence" in item for item in result.missing_information)
    assert any("remittance_notice_date" in item for item in result.missing_information)
    assert any("service_date" in item for item in result.missing_information)
    assert any("conflicting" in item.lower() for item in result.escalation_reasons)


# 6. Deterministic fallback, identity preservation, revalidation & bounded inputs


def test_partial_invalid_request_preserves_valid_identity_and_uses_sentinels():
    payload = s2_base(
        counteroffer={"provider_counteroffer": "-5", "currency": "USD", "round_id": "r1", "round_number": 1, "timestamp": "2026-11-11T11:00:00+00:00"}
    )
    result = run_py15(payload, config())
    assert result.recommendation_status == "VALIDATION_ERROR"
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert result.validation_errors
    assert result.dispute_id == IDENTITY["dispute_id"]
    assert str(result.assessment_id) == IDENTITY["assessment_id"]
    assert result.correlation_id == IDENTITY["correlation_id"]
    assert result.assessment_timestamp == datetime.fromisoformat(IDENTITY["assessment_timestamp"])

    missing_ts_payload = s2_base(dispute_id="   ", assessment_id="not-a-uuid")
    del missing_ts_payload["assessment_timestamp"]
    result2 = run_py15(missing_ts_payload)
    assert result2.dispute_id == "unknown"
    assert result2.assessment_id == UUID(int=0)
    assert result2.correlation_id == IDENTITY["correlation_id"]
    assert result2.assessment_timestamp == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert "assessment_timestamp" in result2.missing_information
    assert "dispute_id" in result2.missing_information


@pytest.mark.parametrize("target", ["request_nested", "dict_nested", "config_rule", "direct_service"])
def test_mutated_nested_models_are_revalidated(target):
    req = NegotiationAssessmentRequest.model_validate(s2_base(**s2_full_context()))
    cfg = PY15Config.model_validate(config(offer=True))
    if target == "request_nested":
        req.py08_deadline_context.deadline_results[0].status = "INVALID-STATUS"
        result = run_py15(req, cfg)
        assert result.recommendation_status == "VALIDATION_ERROR"
        assert result.strategy == StrategyClass.NO_RECOMMENDATION
    elif target == "dict_nested":
        mutated_py08 = req.py08_deadline_context
        mutated_py08.deadline_results[0].status = "INVALID-STATUS"
        result = run_py15(s2_base(**s2_full_context(py08_deadline_context=mutated_py08)), cfg)
        assert result.recommendation_status == "VALIDATION_ERROR"
        assert result.strategy == StrategyClass.NO_RECOMMENDATION
    elif target == "config_rule":
        cfg.offer_range_rules[0].minimum_offer = Decimal("500.00")
        result = run_py15(req, cfg)
        assert result.recommendation_status == "VALIDATION_ERROR"
        assert result.offer_range.status != "AVAILABLE"
    else:
        cfg.offer_range_rules[0].minimum_offer = Decimal("500.00")
        with pytest.raises(ValidationError):
            assess_negotiation(req, cfg)


@pytest.mark.parametrize("kind", ["bytes", "depth", "cycle", "rules_limit"])
def test_oversized_deep_cyclic_and_rule_bound_payloads_fail_closed(kind):
    payload = s2_base()
    cfg = config()
    if kind == "bytes":
        payload["tenant_reference"] = "x" * 1_000_001
    elif kind == "depth":
        nested = "x"
        for _ in range(60):
            nested = [nested]
        payload["py05_qpa_context"] = nested
    elif kind == "cycle":
        cycle = []
        cycle.append(cycle)
        payload["negotiation_history"] = cycle
    else:
        cfg["negotiation_rules"] = [strategy_rule(rule_id=f"r-{i}") for i in range(101)]
    result = run_py15(payload, cfg)
    assert result.recommendation_status == "VALIDATION_ERROR"
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert result.dispute_id == IDENTITY["dispute_id"]
    assert result.validation_errors


# 7. Timezone-equivalent applicability & governance validation


@pytest.mark.parametrize(
    "tz_name,expected_strategy",
    [
        ("America/New_York", StrategyClass.NO_RECOMMENDATION),  # 2026-11-11T02:00Z == 2026-11-10 21:00 EST -> before 2026-11-11
        ("UTC", StrategyClass.NEGOTIATE),                       # 2026-11-11T02:00Z == 2026-11-11 UTC -> on/after 2026-11-11
        (None, StrategyClass.NO_RECOMMENDATION),                # ambiguous date boundary without explicit timezone -> unavailable
    ],
)
def test_equivalent_instants_produce_identical_date_applicability(tz_name, expected_strategy):
    instants = [
        "2026-11-11T02:00:00+00:00",
        "2026-11-10T21:00:00-05:00",
        "2026-11-11T07:30:00+05:30",
    ]
    rule = strategy_rule(effective_from="2026-11-11")
    cfg = config(negotiation_rules=[rule], governing_timezone=tz_name)
    ctx = s2_full_context()
    outputs = []
    for ts in instants:
        res = run_py15(s2_base(assessment_timestamp=ts, **deepcopy(ctx)), cfg)
        assert res.strategy == expected_strategy
        if tz_name is None:
            assert "governing_timezone_required_for_date_applicability" in res.human_review_reasons
        outputs.append(res.model_dump(exclude={"assessment_id", "assessment_timestamp"}))
    assert outputs[0] == outputs[1] == outputs[2]


def test_valid_negotiation_with_explicit_timezone_and_complete_policy_is_preserved():
    rule = strategy_rule(effective_from="2026-11-11")
    cfg = config(
        negotiation_rules=[rule],
        offer=True,
        offer_range_rules=[offer_rule(recommended_initial_offer="30")],
        concession_rules=[concession_rule()],
        governing_timezone="UTC",
    )
    payload = s2_base(
        **s2_full_context(
            counteroffer=counteroffer(amount="50", previous="40"),
            proposed_concession={"proposed_amount": "20", "currency": "USD"},
        )
    )
    result = run_py15(payload, cfg)
    assert result.strategy == StrategyClass.NEGOTIATE
    assert result.recommendation_status == "REVIEW_REQUIRED"
    assert result.should_consider_negotiating is True
    assert result.offer_range.status == "AVAILABLE"
    assert result.offer_range.minimum == Decimal("1.24")
    assert result.offer_range.maximum == Decimal("75.55")
    assert result.initial_offer_recommendation.status == "AVAILABLE"
    assert result.initial_offer_recommendation.recommended_amount == Decimal("30.00")
    assert result.counteroffer_evaluation.status == "EVALUATED"
    assert result.counteroffer_evaluation.within_configured_limits is True
    assert result.concession_assessment.status == "EVALUATED"
    assert result.concession_assessment.permitted is True
    assert result.approval_status == "NOT_APPROVED"
    assert result.execution_authorized is False
    assert result.is_settlement_approved is False
    assert result.is_offer_submitted is False
    assert result.is_idr_submitted is False
    assert result.payment_authorized is False


@pytest.mark.parametrize("model_kind", ["negotiation", "offer", "concession", "authority"])
def test_governance_rejects_self_approval_and_future_approval(model_kind):
    if model_kind == "negotiation":
        with pytest.raises(ValidationError):
            PY15Config.model_validate(config(negotiation_rules=[strategy_rule(owner="alice", approver="Alice")]))
    elif model_kind == "offer":
        with pytest.raises(ValidationError):
            OfferRangeRule.model_validate(offer_rule(owner="bob", approver=" bob "))
    elif model_kind == "concession":
        with pytest.raises(ValidationError):
            PY15Config.model_validate(config(concession_rules=[concession_rule(owner="carol", approver="carol")]))
    else:
        with pytest.raises(ValidationError):
            FinancialAuthority.model_validate(financial_authority(owner="dave", approved_by="Dave"))

    # Production rule (fixture_only=False) requires full governance metadata without claiming authenticity
    prod_missing = strategy_rule(fixture_only=False, owner="alice", approver="bob", effective_from="2026-01-01")
    with pytest.raises(ValidationError):
        PY15Config.model_validate(config(negotiation_rules=[prod_missing], allow_test_fixtures=False))

    # Authority approved in the future relative to assessment_timestamp is unavailable
    future_auth = financial_authority(approved_at="2026-12-01T00:00:00+00:00")
    res = run_py15(
        s2_base(**s2_full_context()),
        config(offer=True, offer_range_rules=[offer_rule(financial_authority=future_auth)]),
    )
    assert res.offer_range.status == "UNAVAILABLE"
    assert "financial_authority_approval_date" in res.offer_range.missing_information
    assert any("not independently verified" in w.lower() for w in res.warnings)


# Stage 2B closure: strategy/context gates and exact arithmetic at accepted bounds.


@pytest.mark.parametrize("strategy", [
    "NO_RECOMMENDATION", "HOLD_FOR_REVIEW", "GATHER_EVIDENCE",
    "CORRECT_AND_REASSESS", "PROCEED_TO_NEXT_STAGE",
])
@pytest.mark.parametrize("missing_contexts", [False, True])
def test_concession_requires_authorized_strategy(strategy, missing_contexts):
    ctx = s2_full_context(proposed_concession={"proposed_amount": "20", "currency": "USD"})
    if missing_contexts:
        ctx.pop("py07_eligibility_context")
        ctx.pop("py08_deadline_context")
    rules = [] if strategy == "NO_RECOMMENDATION" else [strategy_rule(
        strategy=strategy, required_contexts=["PY-12"],
        conditions=[{"field": "py12_status", "any_of": ["PASS"]}],
    )]
    result = run_py15(s2_base(**ctx), config(negotiation_rules=rules, concession_rules=[concession_rule()]))
    assert result.strategy.value == strategy
    assessment = result.concession_assessment
    assert assessment.status == "UNAVAILABLE"
    assert assessment.proposed_amount == Decimal("20")  # supplied diagnostic, not a recommendation
    assert assessment.recommended_amount is None
    assert assessment.permitted_limit is None
    assert assessment.authorized_limit is None
    assert assessment.permitted is None
    assert assessment.within_authority is None
    assert assessment.approved_amount is None
    assert "strategy_disallows_concession" in assessment.missing_information
    if missing_contexts:
        assert {"py07_eligibility_context", "py08_deadline_context"} <= set(result.missing_information)
    assert "concession_authority_or_policy_unavailable" in result.human_review_reasons
    assert result.human_review_required is True
    assert result.execution_authorized is False


@pytest.mark.parametrize("missing", ["PY-07", "PY-08", "BOTH", "DEADLINE_RESULTS"])
def test_concession_requires_eligibility_and_deadline_even_with_permissive_strategy(missing):
    ctx = s2_full_context(proposed_concession={"proposed_amount": "20", "currency": "USD"})
    expected_missing = set()
    if missing in {"PY-07", "BOTH"}:
        ctx.pop("py07_eligibility_context")
        expected_missing.add("py07_eligibility_context")
    if missing in {"PY-08", "BOTH"}:
        ctx.pop("py08_deadline_context")
        expected_missing.add("py08_deadline_context")
    if missing == "DEADLINE_RESULTS":
        ctx["py08_deadline_context"]["deadline_results"] = []
        expected_missing.add("py08_deadline_results")
    result = run_py15(s2_base(**ctx), _permissive_negotiate_config())
    assessment = result.concession_assessment
    assert assessment.status == "UNAVAILABLE"
    assert assessment.permitted is None
    assert assessment.recommended_amount is None
    assert assessment.permitted_limit is None
    assert assessment.authorized_limit is None
    assert expected_missing <= set(assessment.missing_information)
    assert expected_missing <= set(result.missing_information)
    assert result.human_review_required is True
    assert result.execution_authorized is False


@pytest.mark.parametrize("provider,previous", [
    ("123456789012345678901234567890.123456789", "0.000000001"),
    ("9" * 40, "1e-40"),
    ("1e40", "0." + "0" * 39 + "1" * 40),
    ("0." + "0" * 39 + "1" * 40, "1e40"),
    ("9" * 40, "9" * 40),
])
@pytest.mark.parametrize("ambient_precision", [8, 28])
def test_counteroffer_difference_exact_at_decimal_boundaries(provider, previous, ambient_precision):
    with localcontext() as reference:
        reference.prec = 160
        expected = Decimal(provider) - Decimal(previous)
    if provider == "123456789012345678901234567890.123456789":
        assert expected == Decimal("123456789012345678901234567890.123456788")
    with localcontext() as ambient:
        ambient.prec = ambient_precision
        result = run_py15(
            s2_base(**s2_full_context(counteroffer=counteroffer(amount=provider, previous=previous))),
            config(offer=True),
        )
        assert result.counteroffer_evaluation is not None
        assert result.counteroffer_evaluation.difference_provider_minus_payer == expected
        assert ambient.prec == ambient_precision
    assert result.execution_authorized is False


@pytest.mark.parametrize("places,expected", [
    (2, "123456789012345678901234567890.12"),
    (8, "123456789012345678901234567890.12345679"),
])
def test_initial_offer_rounding_preserved_at_40_digit_boundary(places, expected):
    rule = offer_rule(
        maximum_offer="1e31", recommended_initial_offer="123456789012345678901234567890.1234567895",
        rounding_places=places, financial_authority=financial_authority(maximum_offer_amount="1e31"),
    )
    with localcontext() as ambient:
        ambient.prec = 8
        result = run_py15(
            s2_base(**s2_full_context(py12_financial_context=py12(
                baseline_exposure="1e31", remaining_disputed_amount="1e31",
            ))),
            config(offer=True, offer_range_rules=[rule]),
        )
        assert ambient.prec == 8
    assert result.initial_offer_recommendation.status == "AVAILABLE"
    assert result.initial_offer_recommendation.recommended_amount == Decimal(expected)
    assert result.offer_range.minimum >= Decimal("1.235")
    assert result.offer_range.maximum <= Decimal("1e31")
    assert result.initial_offer_recommendation.approval_status == "NOT_APPROVED"
