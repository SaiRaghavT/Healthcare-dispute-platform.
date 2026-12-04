"""Deterministic triage from explicitly supplied context and approved policy."""
from ...services.rule_configuration_service import build_agent_configuration_governance
from decimal import Decimal
from datetime import timezone
from .rules import AmbiguousTriageRules, select_rule
from .schemas import (Dimension, DimensionAssessment, PriorityLevel,
                      RecommendedAction, TriageAssessmentRequest, TriageAssessmentResponse,
                      PY13Config, revalidate)


def _value(value):
    return value.value if hasattr(value, "value") else value


def _gather_categories(request: TriageAssessmentRequest, rule):
    categories: dict[Dimension, tuple[str, list[str], list[str], str]] = {}
    missing: list[str] = []
    deadline = request.py08_deadline_context
    if deadline is None:
        categories[Dimension.DEADLINE_URGENCY] = ("unknown", [], ["py08_deadline_context"], "No PY-08 deadline result was supplied; PY-13 does not calculate deadlines.")
    else:
        statuses = {_value(item.status) for item in deadline.deadline_results}
        overall = deadline.overall_assessment_status.value
        if overall == "CONFLICT" or "CONFLICT" in statuses or deadline.conflicting_event_information:
            category = "conflict"
        elif "OVERDUE" in statuses: category = "overdue"
        elif "DUE" in statuses: category = "due"
        elif "APPROACHING" in statuses: category = "approaching"
        elif (overall == 'UNKNOWN' or 'UNKNOWN' in statuses or deadline.missing_event_information
              or deadline.invalid_event_information or deadline.validation_errors): category = 'unknown'
        elif deadline.compliance_risk_flags or overall == 'RISK': category = "risk_flag"
        elif overall == 'ON_TRACK' and statuses and statuses <= {"ON_TRACK"}: category = "on_track"
        else: category = "unknown"
        catsource = [f"PY-08:{x.rule_id or 'unruled'}:{x.status.value}" for x in deadline.deadline_results]
        catsource.append(f'PY-08:overall_status:{overall}')
        catsource.extend(deadline.source_references + deadline.evidence_references)
        catsource.extend(f'PY-08:review_reason:{code}' for code in deadline.review_reason_codes)
        catsource.extend(f"PY-08:compliance_risk:{flag}" for flag in deadline.compliance_risk_flags)
        absent = [] if category != 'unknown' else ['py08_deadline_results']
        if overall in {'UNKNOWN', 'CONFLICT'}:
            absent.append(f'PY-08:overall_status:{overall}')
        absent.extend(f'PY-08:missing_event:{event.value}' for event in deadline.missing_event_information)
        absent.extend(f'PY-08:invalid_event:{event.value}' for event in deadline.invalid_event_information)
        absent.extend(f'PY-08:conflicting_event:{event.value}' for event in deadline.conflicting_event_information)
        absent.extend(f'PY-08:validation_error:{error}' for error in deadline.validation_errors)
        categories[Dimension.DEADLINE_URGENCY] = (category, catsource,
            absent,
            "Uses PY-08 result statuses only; does not recalculate a due date or remaining time.")

    financial = request.py12_financial_context
    if financial is None:
        category, refs, absent, explanation = "unknown", [], ["py12_financial_context"], "No PY-12 exposure result was supplied; PY-13 does not recalculate exposure."
    else:
        amount = None
        if rule and rule.financial_amount_basis == "remaining_disputed_amount":
            amount = financial.remaining_disputed_amount
        elif rule and rule.financial_amount_basis == "baseline_exposure":
            amount = financial.baseline_exposure
        if financial.status.value == "CONFLICT":
            category, absent = "conflict", ["PY-12:financial_conflict"]
        elif amount is None:
            expected_field = rule.financial_amount_basis if rule and rule.financial_amount_basis else "approved_financial_amount_basis"
            category, absent = "unknown", [f"py12_financial_context.{expected_field}"]
        elif rule is not None and rule.financial_currency and financial.currency.upper() != rule.financial_currency:
            category, absent = "currency_mismatch", [f"financial_currency_mismatch:{financial.currency}:{rule.financial_currency}"]
        elif rule is None or rule.financial_medium_threshold is None:
            category, absent = "known_unclassified", ["approved_financial_thresholds"]
        elif rule.financial_high_threshold is not None and amount >= rule.financial_high_threshold:
            category, absent = "high", []
        elif amount >= rule.financial_medium_threshold:
            category, absent = "medium", []
        else:
            category, absent = "low", []
        refs = [f"PY-12:{rule.financial_amount_basis}" if rule and rule.financial_amount_basis else "PY-12:financial_context"]
        if financial.missing_information:
            absent.extend(f"PY-12:{item}" for item in financial.missing_information)
        explanation = "Uses the supplied PY-12 amount and configured policy thresholds; no financial calculation is repeated."
        if financial.status.value in {"CONFLICT", "UNKNOWN"}:
            absent = list(absent) + [f"PY-12 status {financial.status.value}"]
    categories[Dimension.FINANCIAL_EXPOSURE] = (category, refs, absent, explanation)

    elig = request.py07_eligibility_context
    if elig is None:
        category, refs, absent = "unknown", [], ["py07_eligibility_context"]
    else:
        status = elig.assessment_status.value.lower()
        category = status if status in {"pass", "fail", "unknown", "conflict"} else "unknown"
        refs, absent = ["PY-07:assessment_status"], ([] if category in {"pass", "fail"} else [f"PY-07:{category}"])
    categories[Dimension.ELIGIBILITY_PATHWAY] = (category, refs, absent,
        "Reflects PY-07 assessment status only; PASS/FAIL is not reinterpreted as a new legal conclusion.")

    qpa = request.py05_qpa_context
    if qpa is None:
        category, refs, absent = "unknown", [], ["py05_qpa_context"]
    else:
        category = qpa.status
        refs, absent = [f"PY-05:{qpa.rule_version}:{qpa.status}"], ([] if category == "pass" else [f"PY-05:{category}"])
    categories[Dimension.QPA_VALIDATION] = (category, refs, absent,
        "Reflects PY-05 data-quality validation status only; does not repeat QPA validation.")

    evidence = request.evidence
    if evidence is not None and evidence.conflict_indicators:
        ecat, erefs, emissing = 'conflict', evidence.conflict_indicators + evidence.missing_references, []
        if evidence.required_count is None or evidence.available_count is None:
            emissing.append('evidence.required_count_and_available_count')
        emissing.extend(f'evidence.missing_reference:{ref}' for ref in evidence.missing_references)
    elif evidence is None or evidence.required_count is None or evidence.available_count is None:
        ecat, erefs, emissing = "unknown", [], ["evidence.required_count_and_available_count"]
    elif evidence.missing_references or evidence.available_count < evidence.required_count:
        ecat, erefs, emissing = "incomplete", evidence.missing_references, []
    elif evidence.verification_status and evidence.verification_status.casefold() not in {"verified", "complete"}:
        ecat, erefs, emissing = "unverified", [], ["evidence_verification_status"]
    else:
        ecat, erefs, emissing = "complete", [], []
    categories[Dimension.EVIDENCE_COMPLETENESS] = (ecat, erefs, emissing,
        "Compares caller-supplied required and available counts; evidence is not independently verified.")

    batch = request.py11_batching_context
    if batch is None:
        bcat, brefs, bmissing = "unknown", [], ["py11_batching_context"]
    elif batch.conflict_findings or batch.incompatibility_findings or any(x.status.value == "CONFLICT" for x in batch.unassigned_line_items):
        bcat, brefs, bmissing = "conflict", ["PY-11:conflict_findings"], []
    elif any(x.duplicate_type in {"CONFIRMED", "POTENTIAL", "CONFLICTING_REPRESENTATION"} for x in batch.duplicate_findings):
        bcat, brefs, bmissing = "duplicate", ["PY-11:duplicate_findings"], []
    elif batch.human_review_required or batch.overall_status.value in {"UNKNOWN", "NEEDS_REVIEW"}:
        bcat, brefs, bmissing = "review", ["PY-11:human_review_required"], []
    else:
        bcat, brefs, bmissing = "clear", ["PY-11:overall_status"], []
    categories[Dimension.BATCHING_ISSUES] = (bcat, brefs, bmissing,
        "Reflects PY-11 grouping and duplicate findings only; no batching determination is made.")

    op = request.operational
    if op.escalation_indicators:
        opcat = "escalation_indicated"
    elif op.manual_review_required:
        opcat = "manual_review"
    elif op.pending_tasks:
        opcat = "pending_tasks"
    elif op.workflow_status:
        opcat = "workflow_active"
    else:
        opcat = "unknown"
    categories[Dimension.OPERATIONAL_RISK] = (opcat, op.escalation_indicators + op.pending_tasks,
        [] if opcat != "unknown" else ["operational_context"], "Uses supplied workflow and task flags; no workflow state is inferred.")

    if request.dispute_created_at is None:
        agecat, agemissing = "unknown", ["dispute_created_at"]
    elif rule is None or rule.age_medium_days is None:
        agecat, agemissing = "known_unclassified", ["approved_age_thresholds"]
    else:
        age = (request.assessment_timestamp.astimezone(timezone.utc).date()
               - request.dispute_created_at.astimezone(timezone.utc).date()).days
        agecat = ("high" if rule.age_high_days is not None and age >= rule.age_high_days else
                  "medium" if age >= rule.age_medium_days else "low")
        agemissing = []
    categories[Dimension.DISPUTE_AGE] = (agecat, ["dispute_created_at", "assessment_timestamp"] if request.dispute_created_at else [], agemissing,
        "Age compares UTC-normalized calendar dates for workflow prioritization only, not a legal deadline or business calendar.")

    # This dimension is limited to cross-source conflicts supplied explicitly. Unknown inputs are handled in their own dimensions.
    dcat = "conflict" if request.data_conflicts else "clear"
    categories[Dimension.DATA_UNCERTAINTY] = (dcat, request.data_conflicts, [],
        "Counts only explicitly reported cross-source/data conflicts to avoid counting each dimension's uncertainty twice.")
    return categories


def _actions(categories, request):
    actions = []
    def add(code, desc, reason, refs):
        if not any(a.action_code == code for a in actions):
            actions.append(RecommendedAction(action_code=code, description=desc, reason=reason, source_references=refs))
    if categories[Dimension.DEADLINE_URGENCY][0] in {"overdue", "due", "approaching", "conflict", "risk_flag"}:
        add("review_deadline", "Review the supplied deadline finding with the authorized deadline owner.",
            f"PY-08 category: {categories[Dimension.DEADLINE_URGENCY][0]}.", categories[Dimension.DEADLINE_URGENCY][1])
    if categories[Dimension.ELIGIBILITY_PATHWAY][0] in {"unknown", "conflict"}:
        add("human_eligibility_review", "Route eligibility questions for qualified human review.",
            f"PY-07 category: {categories[Dimension.ELIGIBILITY_PATHWAY][0]}.", categories[Dimension.ELIGIBILITY_PATHWAY][1])
    if categories[Dimension.QPA_VALIDATION][0] in {"unknown", "conflict", "fail"}:
        add("resolve_qpa_findings", "Review the existing PY-05 validation findings and evidence.",
            f"PY-05 status: {categories[Dimension.QPA_VALIDATION][0]}.", categories[Dimension.QPA_VALIDATION][1])
    if categories[Dimension.EVIDENCE_COMPLETENESS][0] in {"unknown", "incomplete", "conflict"}:
        add("review_evidence", "Request or reconcile the evidence items identified as missing or conflicting.",
            f"Evidence category: {categories[Dimension.EVIDENCE_COMPLETENESS][0]}.", categories[Dimension.EVIDENCE_COMPLETENESS][1])
    if categories[Dimension.BATCHING_ISSUES][0] in {"unknown", "duplicate", "conflict", "review"}:
        add("review_batch_findings", "Review PY-11 grouping, duplicate, or missing-context findings.",
            f"PY-11 category: {categories[Dimension.BATCHING_ISSUES][0]}.", categories[Dimension.BATCHING_ISSUES][1])
    if categories[Dimension.DATA_UNCERTAINTY][0] == "conflict":
        add("reconcile_conflicting_data", "Reconcile the supplied conflicting data before relying on the priority score.",
            "Cross-source data conflicts were supplied.", categories[Dimension.DATA_UNCERTAINTY][1])
    if categories[Dimension.FINANCIAL_EXPOSURE][0] == "high":
        add("review_financial_exposure", "Route the existing PY-12 exposure result to the authorized financial reviewer.",
            "PY-12 amount meets the configured high-exposure band.", categories[Dimension.FINANCIAL_EXPOSURE][1])
    if categories[Dimension.DISPUTE_AGE][0] == "high":
        add("review_workflow_delay", "Review the dispute's workflow age and identify any pending operational blocker.",
            "Dispute age meets the configured workflow-delay band.", categories[Dimension.DISPUTE_AGE][1])
    if request.operational.escalation_indicators:
        add("review_escalation_indicator", "Route the supplied escalation indicator to the designated human reviewer.",
            "Caller supplied an operational escalation indicator.", request.operational.escalation_indicators)
    if not actions:
        add("continue_workflow_review", "Continue the existing workflow and reassess when new information is available.",
            "No actionable risk category was identified from supplied context.", [])
    return actions


def assess_triage(request: TriageAssessmentRequest, config: PY13Config) -> TriageAssessmentResponse:
    request = revalidate(TriageAssessmentRequest, request)
    config = revalidate(PY13Config, config)
    ambiguous = []
    try:
        rule, ignored = select_rule(config, request.assessment_timestamp.date())
    except AmbiguousTriageRules as exc:
        rule, ignored, ambiguous = None, exc.ignored, exc.references
    categories = _gather_categories(request, rule)
    dimensions = []
    known_weight = Decimal(0)
    weighted = Decimal(0)
    missing = []
    for dimension in Dimension:
        category, refs, absent, explanation = categories[dimension]
        scores = rule.category_scores.get(dimension, {}) if rule else {}
        weights = rule.weights if rule else {}
        score = scores.get(category)
        weight = weights.get(dimension)
        if rule and category not in scores:
            absent = list(absent) + [f"category_score:{dimension.value}:{category}"]
        contribution = None
        if score is not None and weight is not None:
            known_weight += weight
            weighted += Decimal(score) * weight
        if absent:
            missing.extend(absent)
        dimensions.append(DimensionAssessment(dimension=dimension, category=category, score=score,
            weight=weight, contribution=contribution, explanation=explanation,
            source_references=refs, missing_information=absent))
    score_total = (weighted / known_weight).quantize(Decimal("0.01")) if rule and known_weight > 0 else None
    if score_total is not None:
        for item in dimensions:
            if item.score is not None and item.weight is not None and known_weight:
                item.contribution = (Decimal(item.score) * item.weight / known_weight).quantize(Decimal("0.01"))
        thresholds = rule.priority_thresholds
        priority = (PriorityLevel.CRITICAL if score_total >= thresholds[PriorityLevel.CRITICAL] else
                    PriorityLevel.HIGH if score_total >= thresholds[PriorityLevel.HIGH] else
                    PriorityLevel.MEDIUM if score_total >= thresholds[PriorityLevel.MEDIUM] else PriorityLevel.LOW)
        priority_status = "CONFIGURED"
    else:
        priority, priority_status = None, ('CONFLICT' if ambiguous else "UNCONFIGURED" if rule is None else "INSUFFICIENT_DATA")

    escalation_reasons = []
    if categories[Dimension.DEADLINE_URGENCY][0] == "overdue":
        escalation_reasons.append("PY-08 confirmed overdue status requires urgent human routing")
    if request.data_conflicts:
        escalation_reasons.append("cross_source_data_conflict_requires_reconciliation")
    if rule:
        for dimension, configured_categories in rule.escalation_categories.items():
            category = categories[dimension][0]
            if category in configured_categories:
                escalation_reasons.append(f"{dimension.value}:{category}")
        if rule.critical_evidence_gap_escalation and categories[Dimension.EVIDENCE_COMPLETENESS][0] in {"incomplete", "conflict"}:
            escalation_reasons.append(f"critical_evidence_gap:{categories[Dimension.EVIDENCE_COMPLETENESS][0]}")
    if request.operational.escalation_indicators:
        escalation_reasons.extend(f"operational_indicator:{value}" for value in request.operational.escalation_indicators)
    escalation_reasons = list(dict.fromkeys(escalation_reasons))

    review_reasons = []
    if ambiguous: review_reasons.append('ambiguous_active_triage_rules')
    elif rule is None: review_reasons.append("approved_triage_rule_unavailable")
    if ignored: review_reasons.append("unapproved_disabled_or_out_of_effective_date_rules_ignored")
    if missing: review_reasons.append("missing_or_unscored_dimension_information")
    if request.operational.manual_review_required: review_reasons.append("operational_manual_review_required")
    for label, context, flag in (
        ("PY-12", request.py12_financial_context, "human_review_required"),
        ("PY-08", request.py08_deadline_context, "human_review_required"),
        ("PY-07", request.py07_eligibility_context, "human_review_required"),
        ("PY-05", request.py05_qpa_context, "human_review_required"),
        ("PY-11", request.py11_batching_context, "human_review_required"),
    ):
        if context is not None and getattr(context, flag, False): review_reasons.append(f"{label}_requires_human_review")
    if request.data_conflicts: review_reasons.append("cross_source_data_conflict")
    if escalation_reasons: review_reasons.append("escalation_review_required")
    actions = _actions(categories, request)
    governance = build_agent_configuration_governance(
        agent_id="PY-13",
        config_obj=config,
        selected_rule=rule,
        as_of=request.assessment_timestamp.date(),
        has_active_rules=rule is not None,
        ignored_rule_ids=ignored,
        conflict_detected=bool(ambiguous),
    )
    return TriageAssessmentResponse(dispute_id=request.dispute_id, assessment_id=request.assessment_id,
        correlation_id=request.correlation_id, assessment_timestamp=request.assessment_timestamp,
        priority=priority, priority_status=priority_status, overall_score=score_total, dimensions=dimensions,
        escalation_required=bool(escalation_reasons), escalation_reasons=escalation_reasons,
        human_review_required=bool(review_reasons), human_review_reasons=list(dict.fromkeys(review_reasons)),
        recommended_actions=actions, selected_rule_id=rule.rule_id if rule else None,
        selected_rule_version=rule.rule_version if rule else None, ruleset_version=config.ruleset_version,
        software_version=config.software_version, missing_information=list(dict.fromkeys(missing)),
        source_references=list(dict.fromkeys(request.source_references + [ref for item in dimensions for ref in item.source_references]
            + [f'PY-13:ambiguous_rule:{reference}' for reference in ambiguous])),
        warnings=["PY-13 is decision support only; priority and actions do not determine legal eligibility, payment, settlement, or filing.",
                  "Unknown upstream results are retained as unknown and are not treated as failures."],
        configuration_governance=governance,
    )
