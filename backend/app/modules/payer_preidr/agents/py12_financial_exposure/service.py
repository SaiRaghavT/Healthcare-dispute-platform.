"""Auditable deterministic exposure calculations; no legal or business action decisions."""
from decimal import Decimal, ROUND_HALF_UP
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    build_agent_configuration_governance,
)
from .rules import select_rules
from .schemas import (AssessmentStatus, CalculationTrace, FinancialAssessmentRequest,
                      FinancialAssessmentResponse, PY12Config, ScenarioResult, ScenarioType)

ZERO = Decimal("0")


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def assess_financial_exposure(request: FinancialAssessmentRequest, config: PY12Config) -> FinancialAssessmentResponse:
    currency = request.financials.currency
    as_of_date = request.assessment_timestamp.date()
    active_rules, ignored_rules = select_rules(config, as_of=as_of_date)
    entries = ([request.financials.initial_payment] if request.financials.initial_payment else []) + request.financials.additional_payments
    payment_total = sum((e.amount for e in entries), ZERO)
    adjustments = sum((e.amount if e.kind.lower() in {"increase", "credit", "add"} else -e.amount
                       for e in request.financials.adjustments), ZERO)
    current_total = _round(payment_total + adjustments, config.decimal_places)
    traces = [CalculationTrace(
        calculation_name="current_payment_reconciliation",
        input_references=[e.entry_id for e in entries + request.financials.adjustments],
        formula="sum(initial and additional payments) + signed adjustments",
        result=current_total, currency=currency,
        assumptions=["Adjustment kinds increase/credit/add are positive; all other kinds reduce the payment total."],
        warnings=["No payment adjustment is inferred when no adjustment entries are supplied."],
    )]
    missing, warnings, reasons = [], [], []
    if not entries:
        missing.append("financials.initial_payment_or_additional_payments")
        reasons.append("payment_records_missing")
    if ignored_rules:
        warnings.append("Unapproved, disabled, or disallowed fixture financial rules were not applied.")
        reasons.append("financial_rules_ignored")
    if request.py05_qpa_validation is not None or request.py07_eligibility is not None or request.py08_deadline is not None or request.py11_batching is not None:
        warnings.append("Upstream payloads are retained as opaque optional context only; no upstream decision is inferred.")
    remaining = request.financials.remaining_disputed_amount
    if remaining is None and request.financials.disputed_amount is not None:
        remaining = max(ZERO, request.financials.disputed_amount - current_total)
        warnings.append("Remaining dispute derived as disputed amount less reconciled net payments; verify payment and dispute semantics.")
        reasons.append("derived_remaining_dispute_requires_review")
    baseline = current_total if entries else None
    results = []
    for scenario in request.scenarios:
        scenario_missing, scenario_warnings = [], []
        gross = None
        if scenario.scenario_type == ScenarioType.BASELINE:
            gross = baseline
            if gross is None: scenario_missing.append("payment_records")
        elif scenario.scenario_type == ScenarioType.SETTLEMENT:
            gross = scenario.proposed_settlement_amount
            if gross is None: scenario_missing.append("proposed_settlement_amount")
        elif scenario.scenario_type == ScenarioType.IDR:
            gross = scenario.potential_award_amount
            if gross is None: scenario_missing.append("potential_award_amount")
            if request.py07_eligibility is not None:
                scenario_warnings.append("PY-07 context is not treated as legal eligibility determination.")
        elif scenario.scenario_type == ScenarioType.CORRECT_REPROCESS:
            if scenario.corrected_payment_amount is None:
                scenario_missing.append("corrected_payment_amount")
            elif baseline is None:
                scenario_missing.append("payment_records")
            else:
                gross = scenario.corrected_payment_amount
                traces.append(CalculationTrace(calculation_name=f"{scenario.scenario_id}_payment_difference",
                    input_references=["corrected_payment_amount", "current_payment_reconciliation"],
                    formula="corrected payment amount - current net payment (signed difference retained)",
                    result=_round(gross - current_total, config.decimal_places), currency=currency))
        elif scenario.scenario_type == ScenarioType.WITHDRAW_CLOSE:
            gross = scenario.potential_award_amount
            if gross is None: scenario_missing.append("explicit_remaining_obligations_or_zero_amount")
            scenario_warnings.append("Closure obligations are included only when explicitly supplied as amount or costs.")
        else:
            gross = scenario.potential_award_amount
            if gross is None: scenario_missing.append("potential_award_amount")
        cost_items = [scenario.administrative_fee, scenario.idre_fee, scenario.operating_cost,
                      scenario.legal_cost, scenario.timing_cost]
        costs_complete = all(value is not None for value in cost_items)
        costs = sum((v for v in cost_items if v is not None), ZERO) + sum((c.amount for c in scenario.other_costs), ZERO)
        assumption_missing = [name for name, val in zip(
            ("administrative_fee", "idre_fee", "operating_cost", "legal_cost", "timing_cost"), cost_items) if val is None]
        if assumption_missing:
            scenario_missing.extend(assumption_missing)
            scenario_warnings.append("Unprovided cost assumptions are omitted, not treated as zero.")
        rate = scenario.interest_or_penalty
        if rate:
            if rate.approved and rate.enabled and rate.currency.upper() == currency:
                if rate.principal.is_finite() and rate.annual_rate.is_finite() and rate.principal >= 0 and rate.annual_rate >= 0:
                    interest = rate.principal * rate.annual_rate * Decimal(rate.days) / Decimal(365)
                    costs += interest
                    traces.append(CalculationTrace(calculation_name=f"{scenario.scenario_id}_interest",
                        input_references=["interest_or_penalty"], formula="principal × annual_rate × days / 365",
                        result=_round(interest, config.decimal_places), currency=currency,
                        assumptions=[f"Rule {rate.rule_id} version {rate.rule_version}; source {rate.source_reference}"],
                        warnings=["Simple interest method supplied by the configured rule assumption."]))
                else:
                    scenario_missing.append("valid_interest_inputs")
            else:
                scenario_warnings.append("Interest or penalty omitted because the supplied rule is unapproved, disabled, or currency-mismatched.")
                reasons.append("unapproved_interest_or_penalty")
        if scenario.timing_days is not None and scenario.timing_cost is None:
            scenario_warnings.append("Timing days alone do not determine a financial cost.")
        costs = _round(costs, config.decimal_places) if costs_complete else None
        total = _round(gross + costs, config.decimal_places) if gross is not None and costs is not None else None
        delta = _round(total - baseline, config.decimal_places) if total is not None and baseline is not None else None
        status = AssessmentStatus.PASS if not scenario_missing and total is not None else AssessmentStatus.UNKNOWN
        if scenario_missing:
            reasons.append("scenario_assumptions_incomplete")
        results.append(ScenarioResult(scenario_id=scenario.scenario_id, scenario_type=scenario.scenario_type,
            status=status, gross_payment=_round(gross, config.decimal_places) if gross is not None else None,
            costs=costs, total_exposure=total, delta_vs_baseline=delta, currency=currency,
            missing_information=scenario_missing, warnings=scenario_warnings))
        traces.append(CalculationTrace(calculation_name=f"{scenario.scenario_id}_total_exposure",
            input_references=[scenario.scenario_id], formula="scenario gross payment + explicitly supplied costs",
            result=total, currency=currency,
            assumptions=["Gross payment is incremental except for baseline and corrected payment scenarios; current payments are separately reconciled."],
            warnings=scenario_warnings + scenario_missing))
    if request.prediction:
        if not request.prediction.approved or not request.prediction.eligible:
            prediction_status = "UNAVAILABLE"
            prediction = None
            warnings.append("Prediction omitted because no approved model-eligible result was supplied.")
        else:
            prediction_status, prediction = "EXTERNALLY_SUPPLIED_REQUIRES_REVIEW", request.prediction
            reasons.append("external_prediction_requires_review")
    else:
        prediction_status, prediction = "UNAVAILABLE", None
    if not results: reasons.append("no_scenarios_supplied")
    if missing: reasons.append("material_payment_information_missing")
    status = AssessmentStatus.CONFLICT if len({e.currency for e in entries + request.financials.adjustments}) > 1 else (
        AssessmentStatus.UNKNOWN if missing or any(r.status == AssessmentStatus.UNKNOWN for r in results) else
        AssessmentStatus.NEEDS_REVIEW if reasons else AssessmentStatus.PASS)
    conflict_codes = ["mixed_currency_inputs"] if status == AssessmentStatus.CONFLICT else []
    reasons = list(dict.fromkeys(reasons))
    governance = build_agent_configuration_governance(
        agent_id="PY-12",
        config_obj=config,
        selected_rule=active_rules[0] if active_rules else None,
        as_of=as_of_date,
        has_active_rules=bool(active_rules),
        ignored_rule_ids=ignored_rules,
    )
    return FinancialAssessmentResponse(dispute_id=request.dispute_id, assessment_id=request.assessment_id,
        correlation_id=request.correlation_id, assessment_timestamp=request.assessment_timestamp, status=status,
        currency=currency, current_payment_total=current_total if entries or request.financials.adjustments else None,
        baseline_exposure=baseline, remaining_disputed_amount=remaining, scenarios=results, calculations=traces,
        missing_information=list(dict.fromkeys(missing + [x for r in results for x in r.missing_information])),
        warnings=warnings + ["Scenario values are mathematical estimates from supplied assumptions; they do not establish legal eligibility or authorize action."],
        conflict_codes=conflict_codes,
        human_review_required=True, human_review_reasons=reasons or ["financial_assessment_requires_human_review"],
        prediction_status=prediction_status, prediction=prediction,
        limitations=["No approved production financial rules are configured." if not active_rules else f"Applied approved financial rule(s): {', '.join(r.rule_id for r in active_rules)}.", "Prediction is unavailable unless independently approved external model output is supplied.",
                     "Currency conversion, legal eligibility, deadlines, and settlement/payment authorization are outside PY-12."],
        configuration_governance=governance)
