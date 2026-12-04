"""Auditable deterministic exposure calculations; no legal or business action decisions."""
from __future__ import annotations

from ...services.rule_configuration_service import build_agent_configuration_governance
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .rules import select_rules
from .schemas import (
    AssessmentStatus,
    CalculationTrace,
    FinancialAssessmentRequest,
    FinancialAssessmentResponse,
    POSITIVE_ADJUSTMENT_KINDS,
    PY12Config,
    ScenarioResult,
    ScenarioType,
    revalidate,
)

ZERO = Decimal("0")
COST_FIELDS = ("administrative_fee", "idre_fee", "operating_cost", "legal_cost", "timing_cost")


def _round(value: Decimal, places: int) -> Decimal:
    with localcontext() as ctx:
        digits = len(value.as_tuple().digits)
        adj = value.adjusted() if value != ZERO else 0
        ctx.prec = max(28, digits + max(0, adj) + places + 4)
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def assess_financial_exposure(request: FinancialAssessmentRequest, config: PY12Config) -> FinancialAssessmentResponse:
    request = revalidate(FinancialAssessmentRequest, request)
    config = revalidate(PY12Config, config)
    places = config.decimal_places
    currency = request.financials.currency
    as_of = request.assessment_timestamp.date()
    active_rules, ignored_rules = select_rules(config, as_of=as_of)
    active_interest_rules = {
        (rule.rule_id, rule.rule_version): rule
        for rule in active_rules
        if rule.rule_kind in {"interest_penalty", "other"} and rule.currency == currency
    }

    entries = (
        ([request.financials.initial_payment] if request.financials.initial_payment else [])
        + request.financials.additional_payments
    )
    all_money_entries = entries + request.financials.adjustments

    exact_payment_total = sum((e.amount for e in entries), ZERO)
    exact_adjustments = sum(
        (e.amount if e.kind in POSITIVE_ADJUSTMENT_KINDS else -e.amount for e in request.financials.adjustments),
        ZERO,
    )
    exact_current_total = exact_payment_total + exact_adjustments

    missing: list[str] = []
    warnings: list[str] = []
    reasons: list[str] = []
    conflict_codes: list[str] = []
    applied_rule_references: list[str] = []
    traces: list[CalculationTrace] = []

    source_references: list[str] = list(request.financials.source_references)
    for entry in all_money_entries:
        if entry.source_reference:
            source_references.append(entry.source_reference)

    if not entries:
        missing.append("financials.initial_payment_or_additional_payments")
        reasons.append("payment_records_missing")
        current_total = None
        baseline = None
        has_valid_history = False
        traces.append(
            CalculationTrace(
                calculation_name="current_payment_reconciliation",
                input_references=[e.entry_id for e in request.financials.adjustments],
                formula="sum(initial and additional payments) + signed adjustments",
                result=None,
                currency=currency,
                assumptions=["Payment records are missing; adjustment entries alone do not establish a net payment total."],
                warnings=["No payment total calculated without payment entries."],
            )
        )
    else:
        current_total = _round(exact_current_total, places)
        has_valid_history = exact_current_total >= ZERO
        if not has_valid_history:
            conflict_codes.append("negative_net_payment_total")
            reasons.append("negative_net_payment_total")
            warnings.append("Adjustments exceed gross payments, producing a negative net payment total.")
            baseline = None
        else:
            baseline = current_total

        entry_dates = [f"{e.entry_id}:{e.date.isoformat()}" for e in all_money_entries if e.date is not None]
        if any(e.date is not None and e.date > as_of for e in all_money_entries):
            reasons.append("future_dated_payment_entry")
            warnings.append("One or more payment or adjustment entries are dated after assessment_timestamp.")
        if not request.financials.source_references and not any(
            e.source_reference or e.provenance for e in entries
        ):
            reasons.append("payment_evidence_provenance_missing")
            warnings.append("Payment entries lack source_reference or provenance metadata.")

        trace_assumptions = [
            "Adjustment kinds increase/credit/add are positive; decrease/debit/reversal reduce the payment total.",
        ]
        if entry_dates:
            trace_assumptions.append("Entry dates retained: " + ", ".join(entry_dates))
        traces.append(
            CalculationTrace(
                calculation_name="current_payment_reconciliation",
                input_references=[e.entry_id for e in all_money_entries],
                formula="sum(initial and additional payments) + signed adjustments",
                result=current_total,
                currency=currency,
                assumptions=trace_assumptions,
                warnings=(
                    ["No payment adjustment is inferred when no adjustment entries are supplied."]
                    if not request.financials.adjustments
                    else []
                ),
            )
        )

    billed = request.financials.billed_amount
    allowed = request.financials.allowed_amount
    disputed = request.financials.disputed_amount
    supplied_remaining = request.financials.remaining_disputed_amount

    if billed is not None and allowed is not None and allowed > billed:
        conflict_codes.append("allowed_exceeds_billed_amount")
        reasons.append("allowed_exceeds_billed_amount")
        warnings.append("Allowed amount exceeds billed amount.")
    if billed is not None and disputed is not None and disputed > billed:
        conflict_codes.append("disputed_exceeds_billed_amount")
        reasons.append("disputed_exceeds_billed_amount")
        warnings.append("Disputed amount exceeds billed amount.")
    if billed is not None and entries and exact_current_total > billed:
        conflict_codes.append("net_payments_exceed_billed_amount")
        reasons.append("net_payments_exceed_billed_amount")
        warnings.append("Net payments exceed billed amount.")
    if disputed is not None and supplied_remaining is not None and supplied_remaining > disputed:
        conflict_codes.append("remaining_disputed_exceeds_disputed_amount")
        reasons.append("remaining_disputed_exceeds_disputed_amount")
        warnings.append("Remaining disputed amount exceeds disputed amount.")

    if billed is not None or allowed is not None:
        traces.append(
            CalculationTrace(
                calculation_name="claim_financial_summary",
                input_references=(
                    (["financials.billed_amount"] if billed is not None else [])
                    + (["financials.allowed_amount"] if allowed is not None else [])
                ),
                formula="explicitly supplied billed and allowed amounts retained for consistency audit",
                result=_round(billed, places) if billed is not None else _round(allowed, places),
                currency=currency,
                assumptions=[
                    f"billed_amount={billed}" if billed is not None else "billed_amount=not_supplied",
                    f"allowed_amount={allowed}" if allowed is not None else "allowed_amount=not_supplied",
                ],
            )
        )

    if ignored_rules:
        warnings.append("Unapproved, disabled, out-of-effective-window, or disallowed fixture financial rules were not applied.")
        reasons.append("financial_rules_ignored")
    if (
        request.py05_qpa_validation is not None
        or request.py07_eligibility is not None
        or request.py08_deadline is not None
        or request.py11_batching is not None
    ):
        warnings.append("Upstream payloads are retained as opaque optional context only; no upstream decision is inferred.")

    if supplied_remaining is not None:
        remaining = _round(supplied_remaining, places)
    elif disputed is not None:
        if not entries or not has_valid_history:
            remaining = None
            reasons.append("remaining_dispute_uncomputable_without_valid_payments")
        else:
            exact_remaining = max(ZERO, disputed - exact_current_total)
            remaining = _round(exact_remaining, places)
            traces.append(
                CalculationTrace(
                    calculation_name="derived_remaining_disputed_amount",
                    input_references=["financials.disputed_amount", "current_payment_reconciliation"],
                    formula="max(0, disputed_amount - exact_net_payment_total)",
                    result=remaining,
                    currency=currency,
                    assumptions=["Derived without intermediate rounding before final currency rounding."],
                )
            )
            warnings.append(
                "Remaining disputed amount was derived by subtracting net payments from disputed amount; "
                "verify payment and dispute semantics."
            )
            reasons.append("derived_remaining_dispute_requires_review")
            if exact_current_total > disputed:
                warnings.append("Net payments exceed disputed_amount; derived remaining disputed amount clamped to zero.")
                reasons.append("payments_exceed_disputed_amount")
    else:
        remaining = None

    results: list[ScenarioResult] = []
    for scenario in request.scenarios:
        scenario_missing: list[str] = []
        scenario_warnings: list[str] = []
        scenario_assumptions: list[str] = []
        scenario_conflict = False

        source_references.extend(scenario.source_references)
        for cost in scenario.other_costs:
            if cost.source_reference:
                source_references.append(cost.source_reference)

        basis = scenario.amount_basis
        if basis is None:
            basis = "total" if scenario.scenario_type in {ScenarioType.BASELINE, ScenarioType.CORRECT_REPROCESS} else "incremental"

        exact_gross: Decimal | None = None
        if scenario.scenario_type == ScenarioType.BASELINE:
            exact_gross = exact_current_total if has_valid_history else None
            if exact_gross is None:
                scenario_missing.append("payment_records")
        elif scenario.scenario_type == ScenarioType.SETTLEMENT:
            exact_gross = scenario.proposed_settlement_amount
            if exact_gross is None:
                scenario_missing.append("proposed_settlement_amount")
        elif scenario.scenario_type == ScenarioType.IDR:
            exact_gross = scenario.potential_award_amount
            if exact_gross is None:
                scenario_missing.append("potential_award_amount")
            if request.py07_eligibility is not None:
                scenario_warnings.append("PY-07 context is not treated as legal eligibility determination.")
        elif scenario.scenario_type == ScenarioType.CORRECT_REPROCESS:
            if scenario.corrected_payment_amount is None:
                scenario_missing.append("corrected_payment_amount")
            if not has_valid_history:
                scenario_missing.append("payment_records")
            if scenario.corrected_payment_amount is not None and has_valid_history:
                exact_gross = scenario.corrected_payment_amount
                if billed is not None and exact_gross > billed:
                    scenario_conflict = True
                    conflict_codes.append("corrected_payment_exceeds_billed_amount")
                    reasons.append("corrected_payment_exceeds_billed_amount")
                    scenario_warnings.append("Corrected payment amount exceeds billed amount.")
                traces.append(
                    CalculationTrace(
                        calculation_name=f"{scenario.scenario_id}_payment_difference",
                        input_references=["corrected_payment_amount", "current_payment_reconciliation"],
                        formula="corrected_payment_amount - exact_net_payment_total",
                        result=_round(exact_gross - exact_current_total, places),
                        currency=currency,
                    )
                )
        elif scenario.scenario_type == ScenarioType.WITHDRAW_CLOSE:
            exact_gross = scenario.potential_award_amount
            if exact_gross is None:
                scenario_missing.append("explicit_remaining_obligations_or_zero_amount")
            scenario_warnings.append("Closure obligations are included only when explicitly supplied as amount or costs.")
        else:
            exact_gross = scenario.potential_award_amount
            if exact_gross is None:
                scenario_missing.append("potential_award_amount")

        na_set = set(scenario.not_applicable_costs)
        exact_base_costs = ZERO
        costs_complete = True
        na_names: list[str] = []
        for cost_name in COST_FIELDS:
            val = getattr(scenario, cost_name)
            if val is not None:
                exact_base_costs += val
            elif cost_name in na_set:
                na_names.append(cost_name)
            else:
                costs_complete = False
                scenario_missing.append(cost_name)
        if na_names:
            scenario_assumptions.append("Explicitly marked not applicable: " + ", ".join(na_names))
        if not costs_complete:
            scenario_warnings.append("Unprovided cost assumptions are omitted, not treated as zero.")

        exact_other_costs = sum((c.amount for c in scenario.other_costs), ZERO)
        exact_interest = ZERO
        rate = scenario.interest_or_penalty
        if rate is not None:
            matched_rule = active_interest_rules.get((rate.rule_id, rate.rule_version))
            rate_matches_rule = (
                matched_rule is not None
                and (matched_rule.annual_rate is None or matched_rule.annual_rate == rate.annual_rate)
            )
            if rate.approved and rate.enabled and rate_matches_rule:
                exact_interest = rate.principal * rate.annual_rate * Decimal(rate.days) / Decimal(365)
                rule_ref = f"{matched_rule.rule_id}@{matched_rule.rule_version}"
                applied_rule_references.append(rule_ref)
                source_references.append(matched_rule.source_reference)
                traces.append(
                    CalculationTrace(
                        calculation_name=f"{scenario.scenario_id}_interest",
                        input_references=["interest_or_penalty", rule_ref, matched_rule.source_reference],
                        formula="principal * annual_rate * days / 365",
                        result=_round(exact_interest, places),
                        currency=currency,
                        assumptions=[
                            f"Governed rule {rule_ref}; source {matched_rule.source_reference}",
                            "Unrounded interest is combined with exact costs before final rounding.",
                        ],
                        warnings=["Simple interest method supplied by the configured governed rule."],
                    )
                )
            else:
                scenario_warnings.append(
                    "Interest or penalty assumption omitted from totals because no active governed rule authorizes it."
                )
                reasons.append("unapproved_or_unconfigured_interest_rule")
                traces.append(
                    CalculationTrace(
                        calculation_name=f"{scenario.scenario_id}_interest_unapproved",
                        input_references=["interest_or_penalty", f"{rate.rule_id}@{rate.rule_version}"],
                        formula="omitted (requires active governed rule in PY12Config)",
                        result=None,
                        currency=currency,
                        assumptions=[
                            f"Non-authoritative caller rate assumption ({rate.rule_id}@{rate.rule_version}, "
                            f"annual_rate={rate.annual_rate}, principal={rate.principal}, days={rate.days}) omitted."
                        ],
                        warnings=["Caller-supplied approval flags are never sufficient for interest or penalty authority."],
                    )
                )

        if scenario.timing_days is not None:
            scenario_assumptions.append(f"timing_days={scenario.timing_days} retained as non-monetary informational context.")
            if scenario.timing_cost is None and "timing_cost" not in na_set:
                scenario_warnings.append("Timing days alone do not determine a financial cost.")

        exact_costs = (exact_base_costs + exact_other_costs + exact_interest) if costs_complete else None
        costs_rounded = _round(exact_costs, places) if exact_costs is not None else None

        exact_incremental_payment: Decimal | None = None
        exact_lifetime_payment: Decimal | None = None
        if exact_gross is not None:
            if scenario.scenario_type == ScenarioType.BASELINE:
                exact_incremental_payment = ZERO
                exact_lifetime_payment = exact_gross
            elif basis == "incremental":
                exact_incremental_payment = exact_gross
                if has_valid_history:
                    exact_lifetime_payment = exact_current_total + exact_gross
                else:
                    scenario_missing.append("payment_records")
                    scenario_warnings.append("Lifetime exposure requires historical payment records.")
            else:
                exact_lifetime_payment = exact_gross
                if has_valid_history:
                    exact_incremental_payment = exact_gross - exact_current_total
                    if exact_incremental_payment < ZERO:
                        reasons.append("scenario_implies_payment_reduction_or_recovery")
                        scenario_warnings.append(
                            "Scenario total payment is lower than historical net payments, implying overpayment recovery."
                        )
                else:
                    scenario_missing.append("payment_records")

        gross_rounded = _round(exact_gross, places) if exact_gross is not None else None
        incremental_payment_rounded = (
            _round(exact_incremental_payment, places) if exact_incremental_payment is not None else None
        )
        incremental_exposure_rounded = (
            _round(exact_incremental_payment + exact_costs, places)
            if exact_incremental_payment is not None and exact_costs is not None
            else None
        )
        lifetime_exposure_rounded = (
            _round(exact_lifetime_payment + exact_costs, places)
            if exact_lifetime_payment is not None and exact_costs is not None
            else None
        )
        total_rounded = lifetime_exposure_rounded
        delta_rounded = (
            _round((exact_lifetime_payment + exact_costs) - exact_current_total, places)
            if exact_lifetime_payment is not None and exact_costs is not None and has_valid_history
            else None
        )

        scenario_missing = list(dict.fromkeys(scenario_missing))
        if scenario_conflict:
            scenario_status = AssessmentStatus.CONFLICT
        elif not scenario_missing and total_rounded is not None:
            scenario_status = AssessmentStatus.PASS
        else:
            scenario_status = AssessmentStatus.UNKNOWN
        if scenario_missing:
            reasons.append("scenario_assumptions_incomplete")

        results.append(
            ScenarioResult(
                scenario_id=scenario.scenario_id,
                scenario_type=scenario.scenario_type,
                status=scenario_status,
                amount_basis=basis,
                gross_payment=gross_rounded,
                historical_payments=baseline,
                incremental_payment=incremental_payment_rounded,
                costs=costs_rounded,
                incremental_exposure=incremental_exposure_rounded,
                lifetime_exposure=lifetime_exposure_rounded,
                total_exposure=total_rounded,
                delta_vs_baseline=delta_rounded,
                currency=currency,
                missing_information=scenario_missing,
                warnings=scenario_warnings,
            )
        )
        traces.append(
            CalculationTrace(
                calculation_name=f"{scenario.scenario_id}_total_exposure",
                input_references=list(dict.fromkeys([scenario.scenario_id, *scenario.source_references])),
                formula=(
                    "historical_net_payments + incremental_payment + applicable_costs"
                    if basis == "incremental" and scenario.scenario_type != ScenarioType.BASELINE
                    else "scenario_total_payment + applicable_costs"
                ),
                result=total_rounded,
                currency=currency,
                assumptions=[f"amount_basis={basis}", *scenario_assumptions],
                warnings=scenario_warnings + scenario_missing,
            )
        )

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

    if not results:
        reasons.append("no_scenarios_supplied")
    if missing:
        reasons.append("material_payment_information_missing")

    conflict_codes = list(dict.fromkeys(conflict_codes))
    reasons = list(dict.fromkeys(reasons))
    all_missing = list(dict.fromkeys(missing + [x for r in results for x in r.missing_information]))

    if conflict_codes or any(r.status == AssessmentStatus.CONFLICT for r in results):
        status = AssessmentStatus.CONFLICT
    elif all_missing or any(r.status == AssessmentStatus.UNKNOWN for r in results):
        status = AssessmentStatus.UNKNOWN
    elif reasons:
        status = AssessmentStatus.NEEDS_REVIEW
    else:
        status = AssessmentStatus.PASS

    governance = build_agent_configuration_governance(
        agent_id="PY-12",
        config_obj=config,
        selected_rule=active_rules[0] if active_rules else None,
        as_of=as_of,
        has_active_rules=bool(active_rules),
        ignored_rule_ids=ignored_rules,
    )
    return FinancialAssessmentResponse(
        dispute_id=request.dispute_id,
        assessment_id=request.assessment_id,
        correlation_id=request.correlation_id,
        assessment_timestamp=request.assessment_timestamp,
        status=status,
        currency=currency,
        current_payment_total=current_total,
        baseline_exposure=baseline,
        remaining_disputed_amount=remaining,
        scenarios=results,
        calculations=traces,
        missing_information=all_missing,
        conflict_codes=conflict_codes,
        source_references=list(dict.fromkeys(source_references)),
        applied_rule_references=list(dict.fromkeys(applied_rule_references)),
        warnings=warnings
        + [
            "Scenario values are mathematical estimates from supplied assumptions; "
            "they do not establish legal eligibility or authorize action."
        ],
        human_review_required=True,
        human_review_reasons=reasons or ["financial_assessment_requires_human_review"],
        prediction_status=prediction_status,
        prediction=prediction,
        limitations=[
            "No approved production financial rules are configured.",
            "Prediction is unavailable unless independently approved external model output is supplied.",
            "Currency conversion, legal eligibility, deadlines, and settlement/payment authorization are outside PY-12.",
        ],
        configuration_governance=governance,
    )
