"""Deterministic strategy evaluation and guarded offer-range calculation."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, localcontext

from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    build_agent_configuration_governance,
)
from .rules import (select_concession_rules, select_negotiation_rules,
                    select_offer_range_rules)
from .schemas import (AgentName, ConditionField, ConcessionAssessment,
                      CounterofferEvaluation, InitialOfferRecommendation,
                      NegotiationAssessmentRequest, NegotiationAssessmentResponse,
                      OfferRange, PY15Config, ScenarioComparison, ScenarioOption,
                      StrategyClass, StrategyFactor, NegotiationCommunicationDraft,
                      CommunicationFact)


_CONTEXT_FIELD = {
    AgentName.PY05: "py05_qpa_context",
    AgentName.PY07: "py07_eligibility_context",
    AgentName.PY08: "py08_deadline_context",
    AgentName.PY11: "py11_batching_context",
    AgentName.PY12: "py12_financial_context",
    AgentName.PY13: "py13_triage_context",
}


def _upstream_value(value):
    return value.value if hasattr(value, "value") else value


def _condition_values(request: NegotiationAssessmentRequest, field: ConditionField) -> list[str] | None:
    if field == ConditionField.PY05_STATUS:
        return [request.py05_qpa_context.status] if request.py05_qpa_context else None
    if field == ConditionField.PY07_STATUS:
        return [request.py07_eligibility_context.assessment_status.value] if request.py07_eligibility_context else None
    if field == ConditionField.PY08_OVERALL_STATUS:
        return [request.py08_deadline_context.overall_assessment_status.value] if request.py08_deadline_context else None
    if field == ConditionField.PY08_DEADLINE_STATUS:
        return list(dict.fromkeys(x.status.value for x in request.py08_deadline_context.deadline_results)) if request.py08_deadline_context else None
    if field == ConditionField.PY11_STATUS:
        return [request.py11_batching_context.overall_status.value] if request.py11_batching_context else None
    if field == ConditionField.PY12_STATUS:
        return [request.py12_financial_context.status.value] if request.py12_financial_context else None
    if field == ConditionField.PY12_SCENARIO_STATUS:
        return list(dict.fromkeys(item.status.value for item in request.py12_financial_context.scenarios)) if request.py12_financial_context else None
    if field == ConditionField.PY12_SCENARIO_TYPE:
        return list(dict.fromkeys(item.scenario_type.value for item in request.py12_financial_context.scenarios)) if request.py12_financial_context else None
    if field == ConditionField.PY07_POTENTIAL_ELIGIBILITY:
        value = request.py07_eligibility_context.potential_federal_idr_eligibility
        return [str(value).lower()] if value is not None else None
    if field == ConditionField.PY13_PRIORITY:
        value = request.py13_triage_context.priority
        return [_upstream_value(value)] if value is not None else None
    if field == ConditionField.PY13_PRIORITY_STATUS:
        return [request.py13_triage_context.priority_status] if request.py13_triage_context else None
    if field == ConditionField.PY13_ESCALATION:
        return [str(request.py13_triage_context.escalation_required).lower()] if request.py13_triage_context else None
    return None


def _contexts_present(request):
    return {name for name, field in _CONTEXT_FIELD.items() if getattr(request, field) is not None}


def _matches(rule, request):
    present = _contexts_present(request)
    missing = [f"required_upstream_context:{name.value}" for name in rule.required_contexts if name not in present]
    condition_values = {}
    for condition in rule.conditions:
        values = _condition_values(request, condition.field)
        if values is None:
            missing.append(f"condition_input:{condition.field.value}")
            continue
        condition_values[condition.field] = values
    status_matches = all(
        any(value in condition.any_of for value in condition_values.get(condition.field, []))
        for condition in rule.conditions
    )
    financial_observations = []
    financial_matches = True
    for condition in rule.financial_conditions:
        financial = request.py12_financial_context
        if financial is None:
            missing.append("financial_condition:py12_financial_context")
            financial_matches = False
            continue
        amount = getattr(financial, condition.exposure_basis)
        if amount is None:
            missing.append(f"financial_condition:{condition.exposure_basis}")
            financial_matches = False
            continue
        if financial.currency.upper() != condition.currency:
            missing.append(f"financial_condition_currency:{financial.currency}:{condition.currency}")
            financial_matches = False
            continue
        passes = ((condition.minimum_amount is None or amount >= condition.minimum_amount) and
                  (condition.maximum_amount is None or amount <= condition.maximum_amount))
        financial_observations.append((condition, amount, passes))
        financial_matches = financial_matches and passes
    return not missing and status_matches and financial_matches, missing, condition_values, financial_observations


def _round_lower(value: Decimal, places: int) -> Decimal:
    with localcontext() as context:
        context.prec = max(28, len(value.as_tuple().digits) + max(0, value.adjusted()) + places + 2)
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_CEILING)


def _round_upper(value: Decimal, places: int) -> Decimal:
    with localcontext() as context:
        context.prec = max(28, len(value.as_tuple().digits) + max(0, value.adjusted()) + places + 2)
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_FLOOR)


def _offer_range(request, config, strategy, as_of, required_authority_reference=None, allow_counteroffer=False):
    if strategy not in {StrategyClass.NEGOTIATE, StrategyClass.EARLY_SETTLEMENT} and not allow_counteroffer:
        return OfferRange(status="NOT_CONFIGURED", missing_information=["negotiation_strategy_not_selected"],
                          explanation="Offer range is evaluated only for a configured negotiate or early-settlement strategy.")
    active_rules, ignored = select_offer_range_rules(config, as_of)
    if not active_rules:
        missing = ["approved_offer_range_rule"]
        if ignored: missing.append("active_approved_offer_range_rule")
        return OfferRange(status="NOT_CONFIGURED", missing_information=missing,
                          explanation="No active approved offer-range rule is configured.")
    if len(active_rules) != 1:
        return OfferRange(status="UNAVAILABLE", missing_information=["unique_offer_range_rule"],
                          explanation="Multiple offer-range rules are active; no range is selected because policy applicability is ambiguous.")
    rule = active_rules[0]
    authority = rule.financial_authority
    missing = []
    if authority is None:
        return OfferRange(status="UNAVAILABLE", range_rule_id=rule.rule_id, range_rule_version=rule.rule_version,
                          currency=rule.currency, source_reference=rule.source_reference,
                          missing_information=["approved_financial_authority"],
                          explanation="The configured offer-range rule has no financial authority reference; no range is calculated.")
    if required_authority_reference and authority.authority_reference != required_authority_reference:
        return OfferRange(status="UNAVAILABLE", range_rule_id=rule.rule_id, range_rule_version=rule.rule_version,
                          source_reference=rule.source_reference, authority_reference=authority.authority_reference,
                          currency=rule.currency, missing_information=["strategy_rule_financial_authority_reference_match"],
                          explanation="The offer-range authority does not match the authority reference required by the selected strategy rule.")
    if authority.approval_status != "approved":
        missing.append("approved_financial_authority")
    if authority.currency != rule.currency:
        missing.append("financial_authority_currency_match")
    if authority.effective_from and authority.effective_from > as_of or authority.effective_to and authority.effective_to < as_of:
        missing.append("active_financial_authority")
    if authority.approved_at and authority.approved_at.date() > as_of:
        missing.append("financial_authority_approval_date")
    eligibility = request.py07_eligibility_context
    if eligibility is None:
        missing.append("py07_eligibility_context")
    elif eligibility.assessment_status.value not in rule.required_eligibility_statuses:
        missing.append(f"permitted_eligibility_status:{eligibility.assessment_status.value}")
    deadline = request.py08_deadline_context
    if deadline is None:
        missing.append("py08_deadline_context")
    else:
        if deadline.overall_assessment_status.value in {"UNKNOWN", "CONFLICT"}:
            missing.append(f"reliable_py08_deadline_status:{deadline.overall_assessment_status.value}")
        deadline_statuses = {item.status.value for item in deadline.deadline_results}
        if not deadline_statuses or not deadline_statuses.issubset(set(rule.required_deadline_statuses)):
            missing.append("permitted_py08_deadline_statuses")
    financial = request.py12_financial_context
    if financial is None:
        missing.append("py12_financial_context")
        exposure = None
    else:
        exposure = getattr(financial, rule.exposure_basis)
        if exposure is None:
            missing.append(f"py12_financial_context.{rule.exposure_basis}")
        if financial.currency.upper() != rule.currency or authority.currency != financial.currency.upper():
            missing.append("currency_consistency")
        if financial.status.value in {"UNKNOWN", "CONFLICT", "FAIL"}:
            missing.append(f"reliable_py12_financial_status:{financial.status.value}")
        if financial.missing_information:
            missing.extend(f"py12_missing:{item}" for item in financial.missing_information)
    if missing:
        authority_is_active = not any(item in missing for item in (
            "approved_financial_authority", "financial_authority_currency_match",
            "active_financial_authority", "financial_authority_approval_date"))
        return OfferRange(status="UNAVAILABLE", range_rule_id=rule.rule_id, range_rule_version=rule.rule_version,
                          authority_reference=authority.authority_reference, source_reference=rule.source_reference,
                          currency=rule.currency,
                          authorized_maximum_amount=authority.maximum_offer_amount if authority_is_active else None,
                          missing_information=list(dict.fromkeys(missing)),
                          explanation="An offer range cannot be calculated until approved authority and consistent, complete PY-12 exposure inputs are available.")
    cap = min(rule.maximum_offer, authority.maximum_offer_amount, exposure)
    lower = _round_lower(rule.minimum_offer, rule.rounding_places)
    upper = _round_upper(cap, rule.rounding_places)
    if lower > upper:
        return OfferRange(status="UNAVAILABLE", range_rule_id=rule.rule_id, range_rule_version=rule.rule_version,
                          authority_reference=authority.authority_reference, source_reference=rule.source_reference,
                          currency=rule.currency, authorized_maximum_amount=authority.maximum_offer_amount,
                          missing_information=["offer_floor_exceeds_exposure_or_authority_cap"],
                          explanation="The configured minimum exceeds the lowest applicable policy, authority, or PY-12 exposure cap.")
    return OfferRange(status="AVAILABLE", minimum=lower, maximum=upper, currency=rule.currency,
                      range_rule_id=rule.rule_id, range_rule_version=rule.rule_version,
                      source_reference=rule.source_reference,
                      authority_reference=authority.authority_reference,
                      authorized_maximum_amount=authority.maximum_offer_amount,
                      exposure_basis=rule.exposure_basis, py12_exposure_amount=exposure,
                      explanation="Configured range bounded by its approved financial authority and selected PY-12 exposure basis. This is not a final or approved offer.")


def _initial_offer_recommendation(config, as_of, offer_range, strategy):
    if strategy not in {StrategyClass.NEGOTIATE, StrategyClass.EARLY_SETTLEMENT}:
        return InitialOfferRecommendation(status="NOT_CONFIGURED", currency=offer_range.currency,
            source_reference=offer_range.source_reference,
            explanation="No initial offer recommendation is made unless a negotiate or early-settlement strategy is selected.")
    if offer_range.status != "AVAILABLE":
        return InitialOfferRecommendation(status="UNAVAILABLE", currency=offer_range.currency,
            source_reference=offer_range.source_reference,
            explanation="An initial offer cannot be recommended without an available permitted range.")
    rules, _ = select_offer_range_rules(config, as_of)
    if len(rules) != 1 or rules[0].recommended_initial_offer is None:
        return InitialOfferRecommendation(status="NOT_CONFIGURED", currency=offer_range.currency,
            source_reference=offer_range.source_reference,
            explanation="The active range rule does not supply an explicit initial offer recommendation.")
    rule = rules[0]
    with localcontext() as context:
        amount = rule.recommended_initial_offer.quantize(Decimal(1).scaleb(-rule.rounding_places), rounding=ROUND_HALF_UP)
    if amount < offer_range.minimum or amount > offer_range.maximum:
        return InitialOfferRecommendation(status="UNAVAILABLE", currency=rule.currency,
            source_reference=rule.source_reference,
            explanation="Configured initial offer falls outside the effective authority and exposure-capped range after rounding.")
    return InitialOfferRecommendation(status="AVAILABLE", recommended_amount=amount, currency=rule.currency,
        source_reference=rule.source_reference,
        explanation="Explicit initial amount supplied by the active offer rule. It remains unapproved and requires human authorization.")


def _scenario_comparisons(financial):
    mapping = [
        (ScenarioOption.ACCEPT_PROPOSED_SETTLEMENT, "settlement", "PY-12 settlement scenarios",
         "Acceptance requires separate human authorization; PY-15 does not accept a settlement."),
        (ScenarioOption.CONTINUE_NEGOTIATION, None, "PY-12 does not provide a continued-negotiation scenario; no financial effect is inferred.",
         "Continued negotiation requires an authorized human decision."),
        (ScenarioOption.PROCEED_TO_NEXT_IDR_STAGE, "idr", "PY-12 IDR scenarios",
         "Any next-stage action must follow the separately authorized dispute workflow."),
        (ScenarioOption.CORRECT_OR_REPROCESS, "correct_reprocess", "PY-12 correction/reprocessing scenarios",
         "Correction and reprocessing require separate operational review."),
        (ScenarioOption.WITHDRAW_OR_CLOSE, "withdraw_close", "PY-12 withdrawal/closure scenarios",
         "No legal consequence or right to withdraw is determined by this comparison."),
    ]
    comparisons = []
    for option, scenario_type, description, operational_note in mapping:
        if financial is None:
            comparisons.append(ScenarioComparison(option=option, status="UNAVAILABLE",
                explanation=f"{description}; PY-12 financial context was not supplied.",
                operational_consideration=operational_note))
            continue
        matches = [item for item in financial.scenarios if scenario_type is not None and item.scenario_type.value == scenario_type]
        usable = [item for item in matches if item.total_exposure is not None and item.status.value in {"PASS", "NEEDS_REVIEW"}]
        comparisons.append(ScenarioComparison(option=option, status="AVAILABLE" if usable else "UNAVAILABLE",
            py12_scenarios=matches, currency=financial.currency if matches else None,
            explanation=(f"Preserved {len(matches)} matching PY-12 scenario result(s) without recalculation."
                         if usable else f"{description}; no complete matching PY-12 total is available."),
            operational_consideration=operational_note))
    return comparisons


def _counteroffer_evaluation(request, config, strategy, offer_range, as_of):
    counter = request.counteroffer
    if counter is None:
        return None
    difference = counter.provider_counteroffer - counter.previous_payer_offer if counter.previous_payer_offer is not None else None
    missing = []
    within = None
    may_consider = None
    escalation = False
    if counter.previous_payer_offer is None:
        missing.append("previous_payer_offer")
    if offer_range.status != "AVAILABLE":
        missing.extend(offer_range.missing_information or ["approved_counteroffer_limits"])
    elif counter.currency != offer_range.currency:
        missing.append("counteroffer_currency_mismatch")
    elif counter.financial_authority_reference and counter.financial_authority_reference != offer_range.authority_reference:
        missing.append("counteroffer_financial_authority_reference_mismatch")
    else:
        within = offer_range.minimum <= counter.provider_counteroffer <= offer_range.maximum
        rules, _ = select_offer_range_rules(config, as_of)
        policy = rules[0].counteroffer_policy if len(rules) == 1 else None
        if policy is None:
            missing.append("configured_counteroffer_policy")
        elif within:
            may_consider = policy.allow_another_counteroffer_when_within_limits
            if may_consider is None:
                missing.append("allow_another_counteroffer_when_within_limits")
        elif policy.escalate_when_outside_limits is None:
            missing.append("escalate_when_outside_limits")
        else:
            escalation = policy.escalate_when_outside_limits
    if request.py12_financial_context and counter.currency != request.py12_financial_context.currency.upper():
        missing.append("counteroffer_currency_does_not_match_py12")
        within = None
        may_consider = None
    if missing:
        status = "UNAVAILABLE" if within is None else "EVALUATED"
    else:
        status = "EVALUATED"
    explanation = ("Difference is provider counteroffer minus previous payer offer. In-range status uses only the active approved range and authority; no response is accepted or submitted."
                   if difference is not None else
                   "Previous payer offer is missing, so the difference cannot be calculated. Any range check remains non-binding and requires human review.")
    return CounterofferEvaluation(status=status, round_id=counter.round_id, round_number=counter.round_number,
        timestamp=counter.timestamp, source_actor=counter.source_actor, supporting_references=counter.supporting_references,
        provider_counteroffer=counter.provider_counteroffer, previous_payer_offer=counter.previous_payer_offer,
        currency=counter.currency, difference_provider_minus_payer=difference, within_configured_limits=within,
        py12_exposure_basis=offer_range.exposure_basis, py12_exposure_amount=offer_range.py12_exposure_amount,
        may_consider_another_counteroffer=may_consider, escalation_required=escalation,
        missing_information=list(dict.fromkeys(missing)), explanation=explanation)


def _concession_assessment(request, config, as_of):
    proposed = request.proposed_concession
    if proposed is None:
        return None
    rules, ignored = select_concession_rules(config, as_of)
    if len(rules) != 1:
        missing = ["unique_active_approved_concession_rule"]
        if ignored: missing.append("active_concession_rule")
        return ConcessionAssessment(status="UNAVAILABLE", proposed_amount=proposed.proposed_amount,
            currency=proposed.currency, recommended_amount=None, permitted_limit=None, authorized_limit=None,
            permitted=None, within_authority=None, escalation_required=False, missing_information=missing,
            explanation="No unique active approved concession rule is available; concession is not permitted or approved by PY-15.")
    rule = rules[0]
    authority = rule.financial_authority
    missing = []
    if authority is None:
        return ConcessionAssessment(status="UNAVAILABLE", proposed_amount=proposed.proposed_amount,
            currency=proposed.currency, recommended_amount=None, permitted_limit=None, authorized_limit=None,
            permitted=None, within_authority=None, rule_id=rule.rule_id, rule_version=rule.rule_version,
            source_reference=rule.source_reference, escalation_required=True,
            missing_information=["approved_financial_authority"],
            explanation="Authority is missing; human review and escalation are required. No concession is approved.")
    if authority.maximum_concession_amount is None:
        missing.append("approved_concession_authority_limit")
    if authority.approval_status != "approved": missing.append("approved_financial_authority")
    if authority.currency != rule.currency or proposed.currency != rule.currency: missing.append("concession_currency_consistency")
    if authority.effective_from and authority.effective_from > as_of or authority.effective_to and authority.effective_to < as_of:
        missing.append("active_financial_authority")
    if authority.approved_at and authority.approved_at.date() > as_of: missing.append("financial_authority_approval_date")
    authority_limit = (authority.maximum_concession_amount if not any(item in missing for item in (
        "approved_financial_authority", "concession_currency_consistency", "active_financial_authority",
        "financial_authority_approval_date", "approved_concession_authority_limit")) else None)
    financial = request.py12_financial_context
    if financial is None:
        missing.append("py12_financial_context")
        exposure = None
    else:
        exposure = getattr(financial, rule.exposure_basis)
        if exposure is None: missing.append(f"py12_financial_context.{rule.exposure_basis}")
        if financial.currency.upper() != rule.currency: missing.append("py12_currency_consistency")
        if financial.status.value in {"UNKNOWN", "CONFLICT", "FAIL"} or financial.missing_information:
            missing.append("reliable_complete_py12_exposure")
    if missing:
        return ConcessionAssessment(status="UNAVAILABLE", proposed_amount=proposed.proposed_amount,
            currency=proposed.currency, recommended_amount=None, permitted_limit=None,
            authorized_limit=authority_limit,
            permitted=None, within_authority=None, rule_id=rule.rule_id, rule_version=rule.rule_version,
            source_reference=rule.source_reference, escalation_required=True,
            missing_information=list(dict.fromkeys(missing)),
            explanation="Concession cannot be evaluated without approved authority and reliable currency-matched PY-12 exposure.")
    limit = min(rule.maximum_concession_amount, authority.maximum_concession_amount, exposure)
    within_authority = proposed.proposed_amount <= authority.maximum_concession_amount
    permitted = proposed.proposed_amount <= limit
    recommended = rule.recommended_concession_amount
    if recommended is not None and recommended > limit:
        recommended = None
    return ConcessionAssessment(status="EVALUATED", proposed_amount=proposed.proposed_amount,
        currency=proposed.currency, recommended_amount=recommended, permitted_limit=limit,
        authorized_limit=authority.maximum_concession_amount, py12_exposure_basis=rule.exposure_basis,
        py12_exposure_amount=exposure, permitted=permitted,
        within_authority=within_authority, rule_id=rule.rule_id, rule_version=rule.rule_version,
        source_reference=rule.source_reference, escalation_required=not permitted,
        explanation=("Proposed concession is within configured policy and authority limits; it is not approved."
                    if permitted else "Proposed concession exceeds configured policy, authority, or exposure limits and requires escalation."))


def _communication_draft(request):
    facts = []
    if request.py05_qpa_context:
        facts.append(CommunicationFact(source_agent=AgentName.PY05, source_reference=f"PY-05:{request.py05_qpa_context.rule_version}",
            factual_statement=f"PY-05 reported QPA data-quality status {request.py05_qpa_context.status} (scope: {request.py05_qpa_context.validation_scope})."))
    if request.py07_eligibility_context:
        facts.append(CommunicationFact(source_agent=AgentName.PY07, source_reference=f"PY-07:{request.py07_eligibility_context.ruleset_version}",
            factual_statement=f"PY-07 reported assessment status {request.py07_eligibility_context.assessment_status.value}; this is not a new PY-15 eligibility determination."))
    if request.py08_deadline_context:
        statuses = ", ".join(dict.fromkeys(item.status.value for item in request.py08_deadline_context.deadline_results)) or "no deadline result"
        facts.append(CommunicationFact(source_agent=AgentName.PY08, source_reference=f"PY-08:{request.py08_deadline_context.ruleset_version}",
            factual_statement=f"PY-08 reported overall status {request.py08_deadline_context.overall_assessment_status.value} and deadline status(es): {statuses}."))
    if request.py12_financial_context and request.py12_financial_context.status.value not in {"UNKNOWN", "CONFLICT", "FAIL"}:
        for scenario in request.py12_financial_context.scenarios:
            if scenario.total_exposure is not None:
                facts.append(CommunicationFact(source_agent=AgentName.PY12,
                    source_reference=f"PY-12:{scenario.scenario_id}",
                    factual_statement=f"PY-12 reported {scenario.scenario_type.value} scenario exposure {scenario.total_exposure} {scenario.currency} (status {scenario.status.value})."))
    if request.py13_triage_context and request.py13_triage_context.priority_status == "CONFIGURED" and request.py13_triage_context.priority:
        facts.append(CommunicationFact(source_agent=AgentName.PY13,
            source_reference=f"PY-13:{request.py13_triage_context.selected_rule_id or 'configured-policy'}",
            factual_statement=f"PY-13 assigned priority {request.py13_triage_context.priority.value} under configured rules."))
    if request.py14_similar_dispute_context and request.py14_similar_dispute_context.status == "MATCHES_FOUND" and request.py14_similar_dispute_context.match_count > 0:
        py14 = request.py14_similar_dispute_context
        outcome_summary = ", ".join(py14.historical_outcomes) if py14.historical_outcomes else "none recorded"
        facts.append(CommunicationFact(
            source_agent=AgentName.PY14,
            source_reference="PY-14:similar_dispute_result",
            factual_statement=(
                f"PY-14 identified {py14.match_count} historical similar dispute(s) "
                f"(outcomes: {outcome_summary}); historical context is non-binding decision support."
            ),
        ))
    points = []
    if request.py12_financial_context and any(item.source_agent == AgentName.PY12 for item in facts):
        points.append("Discuss the PY-12 scenario figures as estimates and confirm their supplied assumptions.")
    if request.py14_similar_dispute_context and request.py14_similar_dispute_context.status == "MATCHES_FOUND" and request.py14_similar_dispute_context.match_count > 0:
        points.append("Reference PY-14 historical dispute patterns as non-binding context only; offers still require approved policy authority.")
    if request.py05_qpa_context and request.py05_qpa_context.findings:
        points.append("Ask the provider to address the specific QPA data-quality findings shown in the supplied PY-05 output.")
    if request.py07_eligibility_context and request.py07_eligibility_context.assessment_status.value in {"UNKNOWN", "CONFLICT"}:
        points.append("Request clarification or supporting information relevant to the unresolved PY-07 findings.")
    if request.py08_deadline_context and request.py08_deadline_context.overall_assessment_status.value in {"UNKNOWN", "CONFLICT"}:
        points.append("Request clarification of the information associated with the PY-08 uncertainty or conflict.")
    return NegotiationCommunicationDraft(factual_evidence=facts, suggested_talking_points=points,
        draft_rationale=["Facts quote supplied upstream outputs; suggested talking points are separate and are not legal or binding representations."],
        approval_status="NOT_APPROVED", send_authorized=False)


def _upstream_reviews(request):
    reasons = []
    if request.py05_qpa_context and request.py05_qpa_context.human_review_required:
        reasons.append("PY-05 requires human review")
    if request.py05_qpa_context and request.py05_qpa_context.status != "pass":
        reasons.append(f"PY-05 status is {request.py05_qpa_context.status}")
    if request.py07_eligibility_context:
        if request.py07_eligibility_context.human_review_required:
            reasons.append("PY-07 requires human review")
        if request.py07_eligibility_context.assessment_status.value in {"UNKNOWN", "CONFLICT"}:
            reasons.append(f"PY-07 status is {request.py07_eligibility_context.assessment_status.value}")
    if request.py08_deadline_context:
        if request.py08_deadline_context.human_review_required:
            reasons.append("PY-08 requires human review")
        if request.py08_deadline_context.overall_assessment_status.value in {"UNKNOWN", "CONFLICT"}:
            reasons.append(f"PY-08 status is {request.py08_deadline_context.overall_assessment_status.value}")
        if request.py08_deadline_context.compliance_risk_flags:
            reasons.append("PY-08 reports compliance risk flags")
    if request.py11_batching_context:
        if request.py11_batching_context.human_review_required:
            reasons.append("PY-11 requires human review")
        if request.py11_batching_context.overall_status.value in {"UNKNOWN", "CONFLICT", "NEEDS_REVIEW"}:
            reasons.append(f"PY-11 status is {request.py11_batching_context.overall_status.value}")
        if request.py11_batching_context.conflict_findings or request.py11_batching_context.duplicate_findings:
            reasons.append("PY-11 reports grouping conflicts or duplicate findings")
    if request.py12_financial_context:
        if request.py12_financial_context.human_review_required:
            reasons.append("PY-12 requires human review")
        if request.py12_financial_context.status.value != "PASS" or request.py12_financial_context.missing_information:
            reasons.append(f"PY-12 financial status is {request.py12_financial_context.status.value} or information is incomplete")
        if any(event.currency != request.py12_financial_context.currency.upper() for event in request.negotiation_history):
            reasons.append("negotiation history currency differs from PY-12 currency")
    if request.py13_triage_context:
        if request.py13_triage_context.human_review_required:
            reasons.append("PY-13 requires human review")
        if request.py13_triage_context.escalation_required:
            reasons.append("PY-13 escalation is required")
    if request.py14_similar_dispute_context and request.py14_similar_dispute_context.review_required:
        reasons.append("PY-14 historical similarity requires human review")
    return reasons


def assess_negotiation(request: NegotiationAssessmentRequest, config: PY15Config) -> NegotiationAssessmentResponse:
    as_of = request.assessment_timestamp.date()
    rules, ignored = select_negotiation_rules(config, as_of)
    matched = []
    missing: list[str] = []
    for rule in rules:
        is_match, missing_inputs, values, financial_observations = _matches(rule, request)
        missing.extend(missing_inputs)
        if is_match: matched.append((rule, values, financial_observations))
    selected = None
    selection_conflict = False
    if matched:
        top_precedence = max(rule.precedence for rule, _, _ in matched)
        top = [(rule, values, financial_observations) for rule, values, financial_observations in matched if rule.precedence == top_precedence]
        if len(top) == 1:
            selected = top[0]
        else:
            selection_conflict = True

    factors = []
    rationale = []
    strategy = StrategyClass.NO_RECOMMENDATION
    strategy_rule_id = strategy_rule_version = None
    if selected:
        rule, values, financial_observations = selected
        strategy = rule.strategy
        strategy_rule_id, strategy_rule_version = rule.rule_id, rule.rule_version
        rationale.append(rule.rationale)
        for condition in rule.conditions:
            observed = ", ".join(values.get(condition.field, []))
            factors.append(StrategyFactor(factor=condition.field.value,
                source_agent=condition.field.value.split("_")[0].upper().replace("PY", "PY-"),
                source_reference=f"{condition.field.value}: {observed}", observed_value=observed,
                interpretation=f"Configured condition accepted one of: {', '.join(condition.any_of)}."))
        for context_name in rule.required_contexts:
            factors.append(StrategyFactor(factor=f"required_context:{context_name.value}",
                source_agent=context_name, source_reference=f"{context_name.value}:present",
                observed_value="present", interpretation="Required by selected negotiation rule."))
        for condition, amount, passes in financial_observations:
            minimum = str(condition.minimum_amount) if condition.minimum_amount is not None else "unbounded"
            maximum = str(condition.maximum_amount) if condition.maximum_amount is not None else "unbounded"
            factors.append(StrategyFactor(factor=f"financial_condition:{condition.exposure_basis}",
                source_agent=AgentName.PY12, source_reference=f"PY-12:{condition.exposure_basis}:{condition.currency}",
                observed_value=f"{amount} {condition.currency}",
                interpretation=(f"Matched configured band [{minimum}, {maximum}] {condition.currency}." if passes else
                                f"Did not match configured band [{minimum}, {maximum}] {condition.currency}.")))
    else:
        rationale.append("No unique active approved negotiation rule matched the supplied context.")
        if selection_conflict:
            rationale.append("Multiple highest-precedence rules matched; policy ambiguity prevents a strategy recommendation.")

    if request.py14_similar_dispute_context and request.py14_similar_dispute_context.status == "MATCHES_FOUND" and request.py14_similar_dispute_context.match_count > 0:
        py14 = request.py14_similar_dispute_context
        outcomes_text = ", ".join(py14.historical_outcomes) if py14.historical_outcomes else "unspecified"
        patterns_text = ", ".join(py14.pattern_categories) if py14.pattern_categories else "none"
        amounts_text = ", ".join(str(a) for a in py14.settlement_amounts) if py14.settlement_amounts else "none"
        factors.append(
            StrategyFactor(
                factor="historical_similarity_precedent",
                source_agent=AgentName.PY14,
                source_reference="PY-14:similar_dispute_result",
                observed_value=(
                    f"matches={py14.match_count}; outcomes={outcomes_text}; "
                    f"settlements={amounts_text}; patterns={patterns_text}"
                ),
                interpretation=(
                    "Historical tenant-scoped dispute context from PY-14; "
                    "informs negotiation posture without overriding policy or authorizing offers."
                ),
            )
        )
        summary_note = py14.similarity_rationale or py14.historical_resolution_summary
        rationale.append(
            f"PY-14 historical context ({py14.match_count} match(es), outcomes: {outcomes_text}, "
            f"settlements: {amounts_text})"
            + (f": {summary_note}" if summary_note else ".")
        )

    _, ignored_offer = select_offer_range_rules(config, as_of)
    required_authority = selected[0].financial_authority_reference if selected else None
    offer = _offer_range(request, config, strategy, as_of, required_authority,
                         allow_counteroffer=request.counteroffer is not None)
    initial_offer = _initial_offer_recommendation(config, as_of, offer, strategy)
    counteroffer = _counteroffer_evaluation(request, config, strategy, offer, as_of)
    concession = _concession_assessment(request, config, as_of)
    scenario_comparisons = _scenario_comparisons(request.py12_financial_context)
    communication = _communication_draft(request)
    human_reasons = _upstream_reviews(request)
    if not rules:
        human_reasons.append("approved_negotiation_policy_unavailable")
    elif not selected:
        human_reasons.append("no_unique_negotiation_rule_match")
    if ignored or ignored_offer:
        human_reasons.append("inactive_unapproved_fixture_or_expired_rules_ignored")
    if selection_conflict:
        human_reasons.append("negotiation_rule_precedence_conflict")
    if missing:
        human_reasons.append("required_strategy_inputs_missing")
    if selected and selected[0].human_review_required:
        human_reasons.append("selected_rule_requires_human_review")
    if strategy in {StrategyClass.HOLD_FOR_REVIEW, StrategyClass.GATHER_EVIDENCE, StrategyClass.CORRECT_AND_REASSESS}:
        human_reasons.append(f"strategy_{strategy.value.casefold()}_requires_review")
    if strategy in {StrategyClass.NEGOTIATE, StrategyClass.EARLY_SETTLEMENT}:
        if offer.status != "AVAILABLE":
            human_reasons.append("approved_offer_range_or_authority_unavailable")
        else:
            human_reasons.append("offer_requires_human_authorization")
        if initial_offer.status != "AVAILABLE":
            human_reasons.append("initial_offer_amount_not_configured_or_unavailable")
    if counteroffer:
        human_reasons.append("counteroffer_evaluation_requires_human_decision")
        if counteroffer.missing_information:
            human_reasons.append("counteroffer_policy_or_context_incomplete")
    if concession:
        human_reasons.append("proposed_concession_requires_human_approval")
        if concession.status == "UNAVAILABLE":
            human_reasons.append("concession_authority_or_policy_unavailable")

    escalation_reasons = []
    if request.py13_triage_context and request.py13_triage_context.escalation_required:
        escalation_reasons.extend(request.py13_triage_context.escalation_reasons or ["PY-13 escalation required"])
    if request.py08_deadline_context:
        statuses = {item.status.value for item in request.py08_deadline_context.deadline_results}
        if "OVERDUE" in statuses:
            escalation_reasons.append("PY-08 reports an overdue deadline")
        if "CONFLICT" in statuses or request.py08_deadline_context.overall_assessment_status.value == "CONFLICT":
            escalation_reasons.append("PY-08 reports conflicting deadline information")
    if counteroffer and counteroffer.escalation_required:
        escalation_reasons.append("counteroffer_outside_configured_limits")
    if concession and concession.escalation_required:
        escalation_reasons.append("concession_authority_missing_or_limit_exceeded")
    escalation_reasons = list(dict.fromkeys(escalation_reasons))
    if escalation_reasons:
        human_reasons.append("escalation_requires_human_attention")

    prediction = None
    prediction_status = "UNAVAILABLE"
    if request.py12_financial_context:
        prediction = request.py12_financial_context.prediction
        if prediction is not None and request.py12_financial_context.prediction_status == "EXTERNALLY_SUPPLIED_REQUIRES_REVIEW":
            if prediction.approved and prediction.eligible:
                prediction_status = "AVAILABLE_FROM_PY12"
                human_reasons.append("externally_supplied_prediction_requires_human_review")
            else:
                prediction_status = "INVALID_UPSTREAM"
                prediction = None
                human_reasons.append("PY-12 prediction metadata is not approved and model-eligible")
        else:
            prediction = None
    if offer.status == "UNAVAILABLE":
        missing.extend(offer.missing_information)
    if counteroffer:
        missing.extend(counteroffer.missing_information)
    if concession:
        missing.extend(concession.missing_information)

    if selected:
        recommendation_status = "RECOMMENDED"
        should_consider = strategy in {StrategyClass.NEGOTIATE, StrategyClass.EARLY_SETTLEMENT}
        actions = [selected[0].next_action]
    else:
        recommendation_status = "NO_RECOMMENDATION"
        should_consider = None
        actions = ["Hold negotiation action and obtain the missing approved policy or required context for human review."]
    if offer.status == "AVAILABLE":
        actions.append("Treat the calculated range as decision support and obtain separate human approval before any offer.")
    elif strategy in {StrategyClass.NEGOTIATE, StrategyClass.EARLY_SETTLEMENT}:
        actions.append("Resolve offer prerequisites (" + ", ".join(offer.missing_information) + ") before discussing an amount.")
    if counteroffer:
        if counteroffer.escalation_required:
            actions.append("Pause counteroffer response and route the out-of-limit amount for authorized review.")
        elif counteroffer.within_configured_limits is True:
            actions.append("A further counteroffer may be considered only as a human decision under the configured counteroffer policy.")
        else:
            actions.append("Do not respond to the counteroffer until its limits and authority are resolved.")
    if concession and (concession.permitted is False or concession.status == "UNAVAILABLE"):
        actions.append("Pause concession discussion and resolve configured limits and financial authority.")
    if communication.suggested_talking_points:
        human_reasons.append("draft_communication_requires_human_review_before_use")
    if request.human_approved_offer:
        human_reasons.append("caller_supplied_human_approval_record_not_independently_verified")
        if request.py12_financial_context and request.human_approved_offer.currency != request.py12_financial_context.currency.upper():
            human_reasons.append("human_approved_offer_currency_differs_from_py12")
    if escalation_reasons:
        actions.append("Route the case to the authorized escalation owner.")
    human_reasons = list(dict.fromkeys(human_reasons))
    if human_reasons and recommendation_status == "RECOMMENDED":
        recommendation_status = "REVIEW_REQUIRED"

    return NegotiationAssessmentResponse(dispute_id=request.dispute_id, assessment_id=request.assessment_id,
        correlation_id=request.correlation_id, assessment_timestamp=request.assessment_timestamp,
        recommendation_status=recommendation_status, should_consider_negotiating=should_consider,
        strategy=strategy, strategy_rule_id=strategy_rule_id, strategy_rule_version=strategy_rule_version,
        strategy_rule_source_reference=selected[0].source_reference if selected else None,
        rationale=rationale, factors=factors, offer_range=offer,
        initial_offer_recommendation=initial_offer, counteroffer_evaluation=counteroffer,
        concession_assessment=concession, negotiation_history=request.negotiation_history,
        human_approved_offer=request.human_approved_offer, scenario_comparisons=scenario_comparisons,
        communication_draft=communication,
        py05_qpa_context=request.py05_qpa_context, py07_eligibility_context=request.py07_eligibility_context,
        py08_deadline_context=request.py08_deadline_context, py11_batching_context=request.py11_batching_context,
        financial_context=request.py12_financial_context, py13_triage_context=request.py13_triage_context,
        py14_similar_dispute_context=request.py14_similar_dispute_context,
        prediction_status=prediction_status, prediction=prediction,
        human_review_required=bool(human_reasons), human_review_reasons=human_reasons,
        escalation_required=bool(escalation_reasons), escalation_reasons=escalation_reasons,
        next_actions=list(dict.fromkeys(actions)), missing_information=list(dict.fromkeys(missing)),
        applicable_rule_versions=list(dict.fromkeys(
            ([f"{selected[0].rule_id}@{selected[0].rule_version}"] if selected else []) +
            ([f"{offer.range_rule_id}@{offer.range_rule_version}"] if offer.range_rule_id else []) +
            ([f"{concession.rule_id}@{concession.rule_version}"] if concession and concession.rule_id else []))),
        warnings=["Strategy and range are decision support only. No negotiation, settlement, filing, denial, or payment is approved or authorized."],
        ruleset_version=config.ruleset_version, software_version=config.software_version,
        configuration_governance=build_agent_configuration_governance(
            agent_id="PY-15",
            config_obj=config,
            selected_rule=selected[0] if selected else None,
            as_of=as_of,
            has_active_rules=bool(rules),
            ignored_rule_ids=ignored,
            conflict_detected=selection_conflict,
        ))
