"""Pure deadline calculation, monitoring, and compliance-risk aggregation."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .rules import default_config, executable_rules, is_requested_ruleset_mismatch, is_executable
from .schemas import (
    AdjustmentApprovalStatus,
    AdjustmentHandling,
    AdjustmentKind,
    AssessmentStatus,
    CalculationMode,
    DateEvent,
    DeadlineAssessmentRequest,
    DeadlineAssessmentResponse,
    DeadlineResult,
    DeadlineRule,
    DeadlineRuleConfig,
    DeadlineStatus,
    EventAvailability,
    EventType,
    ExtensionPauseRecord,
)


def _dedupe(values):
    return list(dict.fromkeys(value for value in values if value))


# Computational ceiling, not a regulatory period or an approaching threshold.
MAX_CALCULATION_DAYS = 36_600


class CalculationSafetyError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _chronology_conflict(request, **base):
    # These are event-order invariants, not duration or eligibility rules.
    pairs = (
        (EventType.OPEN_NEGOTIATION_START_DATE, EventType.OPEN_NEGOTIATION_END_DATE),
        (EventType.OPEN_NEGOTIATION_START_DATE, EventType.NEGOTIATION_RESOLUTION_DATE),
        (EventType.OPEN_NEGOTIATION_NOTICE_SENT_DATE, EventType.OPEN_NEGOTIATION_NOTICE_RECEIVED_DATE),
        (EventType.IDR_INITIATION_DATE, EventType.IDR_SUBMISSION_DATE),
        (EventType.IDR_SUBMISSION_DATE, EventType.IDR_DETERMINATION_DATE),
        (EventType.IDR_INITIATION_DATE, EventType.IDR_DETERMINATION_DATE),
    )
    conflicts, references = [], []
    for before, after in pairs:
        first, first_state, first_refs = _event_state(request, before)
        last, last_state, last_refs = _event_state(request, after)
        reversed_order = first_state == last_state == "available" and last < first
        if first_state == last_state == "available" and first == last:
            # Intraday ordering is known only when every observation carries an
            # instant and each event type resolves to one unambiguous instant.
            stamps = []
            for kind in (before, after):
                rows = [row for row in request.events if row.event_type == kind]
                values = {row.event_timestamp for row in rows}
                stamps.append(next(iter(values)) if None not in values and len(values) == 1 else None)
            if all(value is not None for value in stamps):
                reversed_order = stamps[1] < stamps[0]
        if reversed_order:
            conflicts.extend((before, after))
            references.extend(first_refs + last_refs)
    if conflicts:
        return DeadlineResult(
            **base, status=DeadlineStatus.CONFLICT,
            conflicting_events=_dedupe(conflicts), evidence_references=_dedupe(references),
            calculation_explanation="Supplied event chronology is inconsistent; no deadline was calculated.",
            human_review_required=True, review_reason_codes=["event_chronology_conflict"],
        )
    return None


def _local_event_date(event: DateEvent) -> date | None:
    if event.event_date is not None:
        return event.event_date
    if event.event_timestamp is None:
        return None
    value = event.event_timestamp
    if event.timezone_name:
        value = value.astimezone(ZoneInfo(event.timezone_name))
    return value.date()


def _event_state(request: DeadlineAssessmentRequest, event_type: EventType):
    rows = [row for row in request.events if row.event_type == event_type]
    if not rows:
        return None, "missing", []
    refs = _dedupe([ref for row in rows for ref in row.evidence_references])
    if any(row.availability == EventAvailability.CONFLICT for row in rows):
        return None, "conflict", refs
    if any(row.availability == EventAvailability.INVALID for row in rows):
        return None, "invalid", refs
    if any(row.availability == EventAvailability.MISSING for row in rows):
        return None, "missing", refs
    values: list[date] = []
    for row in rows:
        local_date = _local_event_date(row)
        if local_date is None:
            return None, "invalid", refs
        if row.event_date is not None and row.event_timestamp is not None:
            timestamp = row.event_timestamp
            if row.timezone_name:
                timestamp = timestamp.astimezone(ZoneInfo(row.timezone_name))
            if row.event_date != timestamp.date():
                return None, "conflict", refs
        values.append(local_date)
    if len(set(values)) > 1:
        return None, "conflict", refs
    return values[0], "available", refs


def _is_business_day(day: date, config: DeadlineRuleConfig, holiday_dates: set[date]) -> bool:
    return day.weekday() not in config.weekend_weekdays and day not in holiday_dates


def _add_days(
    start: date,
    duration: int,
    mode: CalculationMode,
    include_start: bool,
    config: DeadlineRuleConfig,
    holiday_dates: set[date],
) -> date:
    """Count duration days under explicit inclusive/exclusive semantics."""
    if not 1 <= duration <= MAX_CALCULATION_DAYS:
        raise CalculationSafetyError("calculation_limit_exceeded")
    if mode == CalculationMode.CALENDAR_DAYS:
        return start + timedelta(days=duration - (1 if include_start else 0))
    if len(set(config.weekend_weekdays)) == 7:
        raise CalculationSafetyError("business_calendar_unavailable")
    remaining = duration
    cursor = start if include_start else start + timedelta(days=1)
    for offset in range(MAX_CALCULATION_DAYS):
        if _is_business_day(cursor, config, holiday_dates):
            remaining -= 1
            if remaining == 0:
                return cursor
        cursor += timedelta(days=1)
    raise CalculationSafetyError("calculation_limit_exceeded")


def _count_eligible_days(
    start: date,
    end: date,
    mode: CalculationMode,
    config: DeadlineRuleConfig,
    holiday_dates: set[date],
) -> int:
    if end < start:
        return 0
    length = (end - start).days + 1
    if length > MAX_CALCULATION_DAYS:
        raise CalculationSafetyError("calculation_limit_exceeded")
    if mode == CalculationMode.CALENDAR_DAYS:
        return length
    return sum(_is_business_day(start + timedelta(days=offset), config, holiday_dates)
               for offset in range(length))


def _adjusted_due_date(
    initial_due: date,
    trigger_date: date,
    rule: DeadlineRule,
    adjustments: list[ExtensionPauseRecord],
    config: DeadlineRuleConfig,
    holiday_dates: set[date],
) -> tuple[date | None, list[str], list[str]]:
    due = initial_due
    refs: list[str] = []
    reasons: list[str] = []
    if rule.adjustment_handling == AdjustmentHandling.NONE:
        return due, refs, reasons

    expected_kind = (
        AdjustmentKind.EXTENSION
        if rule.adjustment_handling == AdjustmentHandling.ADD_APPROVED_DAYS
        else AdjustmentKind.PAUSE
    )
    applicable = [
        item for item in adjustments
        if item.kind == expected_kind and item.approval_status != AdjustmentApprovalStatus.REJECTED
        and (not item.rule_ids or rule.rule_id in item.rule_ids)
    ]
    # Repeated observations of one administrative record are not new adjustments.
    records = {}
    for item in applicable:
        definition = item.model_dump(exclude={"source_reference", "evidence_references"})
        definition["rule_ids"] = sorted(definition["rule_ids"])
        if item.record_id in records:
            previous, previous_definition, evidence = records[item.record_id]
            if definition != previous_definition:
                raise CalculationSafetyError("adjustment_identity_conflict")
            evidence.update([item.source_reference, *item.evidence_references])
        else:
            records[item.record_id] = (item, definition, {item.source_reference, *item.evidence_references})

    counting_start = trigger_date + timedelta(days=rule.start_date_semantics.value == "exclude")
    ordered = sorted(records.values(), key=lambda row: (row[0].start_date or counting_start, row[0].record_id))
    # Coverage is the union of already applied approved pause days. Sorted starts
    # make every newly reachable later interval independent of input ordering.
    covered_until = None
    covered = []
    for item, _, evidence in ordered:
        if item.approval_status != AdjustmentApprovalStatus.APPROVED:
            continue
        start = max(counting_start, item.start_date or counting_start)
        if start > due or (item.end_date is not None and item.end_date < counting_start):
            continue
        if item.kind == AdjustmentKind.PAUSE:
            start = max(start, covered_until + timedelta(days=1)) if covered_until and covered_until < date.max else start
            if covered_until == date.max or start > item.end_date:
                refs.extend(sorted(evidence))
                continue
            days = _count_eligible_days(start, item.end_date, rule.calculation_mode, config, holiday_dates)
            if not days:
                continue
        else:
            days = item.duration_days
        refs.extend(sorted(evidence))
        due = _add_days(due, days, rule.calculation_mode, False, config, holiday_dates)
        if (due - trigger_date).days > MAX_CALCULATION_DAYS:
            raise CalculationSafetyError("calculation_limit_exceeded")
        if item.kind == AdjustmentKind.PAUSE:
            covered.append((start, item.end_date))
            covered_until = max(covered_until or item.end_date, item.end_date)
    # Evaluate uncertainty against the final approved deadline. A pending pause
    # entirely covered by approved intervals cannot add another paused day.
    for item, _, evidence in ordered:
        if item.approval_status != AdjustmentApprovalStatus.PENDING:
            continue
        start = max(counting_start, item.start_date or counting_start)
        if start > due or (item.end_date is not None and item.end_date < counting_start):
            continue
        if item.kind == AdjustmentKind.PAUSE:
            cursor = start
            uncovered = []
            for left, right in covered:
                if right < cursor or left > item.end_date:
                    continue
                if cursor < left:
                    uncovered.append((cursor, left - timedelta(days=1)))
                if right >= item.end_date:
                    cursor = None
                    break
                cursor = right + timedelta(days=1)
            if cursor is not None and cursor <= item.end_date:
                uncovered.append((cursor, item.end_date))
            if not any(_count_eligible_days(left, right, rule.calculation_mode, config, holiday_dates)
                       for left, right in uncovered):
                continue
        refs.extend(sorted(evidence))
        return None, sorted(set(refs)), ["adjustment_approval_pending"]
    return due, sorted(set(refs)), reasons


def _rule_not_applicable(request: DeadlineAssessmentRequest, rule: DeadlineRule):
    assessment_day = request.assessment_timestamp.date()
    effective_day = assessment_day
    if rule.effective_date_basis is not None:
        effective_day, state, _ = _event_state(request, rule.effective_date_basis)
        # Event availability is turned into UNKNOWN/CONFLICT by the caller's required-event path.
        if state != "available":
            return False, ""
    if rule.effective_from and effective_day < rule.effective_from:
        return True, "Configured effective-date basis is before this rule version's effective interval."
    if rule.effective_to and effective_day > rule.effective_to:
        return True, "Configured effective-date basis is after this rule version's effective interval."
    if rule.applicability_event:
        event_day, state, _ = _event_state(request, rule.applicability_event)
        if state == "available":
            if rule.applicability_from and event_day < rule.applicability_from:
                return True, "The applicability event is before the configured applicability interval."
            if rule.applicability_to and event_day > rule.applicability_to:
                return True, "The applicability event is after the configured applicability interval."
    return False, ""


def _evaluate_rule(
    request: DeadlineAssessmentRequest, rule: DeadlineRule, config: DeadlineRuleConfig
) -> DeadlineResult:
    try:
        return _calculate_rule(request, rule, config)
    except (CalculationSafetyError, OverflowError) as exc:
        code = exc.code if isinstance(exc, CalculationSafetyError) else "calculation_date_overflow"
        return DeadlineResult(
            rule_id=rule.rule_id, rule_version=rule.rule_version, source_reference=rule.source_reference,
            triggering_event=rule.date_basis,
            status=DeadlineStatus.CONFLICT if code == "adjustment_identity_conflict" else DeadlineStatus.UNKNOWN,
            calculation_explanation="A calculation safety check prevented a reliable deadline; human review is required.",
            evidence_references=_dedupe([
                ref for item in [*request.events, *request.extensions_and_pauses]
                for ref in item.evidence_references]),
            human_review_required=True, review_reason_codes=[code],
        )


def _calculate_rule(request, rule, config):
    chronology = _chronology_conflict(request, rule_id=rule.rule_id, rule_version=rule.rule_version,
                                      source_reference=rule.source_reference, triggering_event=rule.date_basis)
    if chronology is not None:
        return chronology
    if rule.effective_date_basis is not None:
        effective_day, effective_state, effective_refs = _event_state(request, rule.effective_date_basis)
        if effective_state == "conflict":
            return DeadlineResult(
                rule_id=rule.rule_id, rule_version=rule.rule_version,
                source_reference=rule.source_reference, status=DeadlineStatus.CONFLICT,
                conflicting_events=[rule.effective_date_basis], evidence_references=effective_refs,
                calculation_explanation="Conflicting effective-date basis events prevent rule selection.",
                review_reason_codes=["effective_date_basis_conflict"], human_review_required=True,
            )
        if effective_state != "available":
            return DeadlineResult(
                rule_id=rule.rule_id, rule_version=rule.rule_version,
                source_reference=rule.source_reference, status=DeadlineStatus.UNKNOWN,
                missing_events=([rule.effective_date_basis] if effective_state == "missing" else []),
                evidence_references=effective_refs,
                calculation_explanation="The event required to select the effective rule version is unavailable.",
                review_reason_codes=["effective_date_basis_unavailable"], human_review_required=True,
            )
        if ((rule.effective_from and effective_day < rule.effective_from)
                or (rule.effective_to and effective_day > rule.effective_to)):
            return DeadlineResult(
                rule_id=rule.rule_id, rule_version=rule.rule_version,
                source_reference=rule.source_reference, status=DeadlineStatus.NOT_APPLICABLE,
                triggering_event=rule.date_basis, evidence_references=effective_refs,
                calculation_explanation="The effective-date basis event is outside this rule version's effective interval.",
                human_review_required=False,
            )
    not_applicable, explanation = _rule_not_applicable(request, rule)
    base = dict(
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        source_reference=rule.source_reference,
        triggering_event=rule.date_basis,
    )
    if not_applicable:
        return DeadlineResult(
            **base, status=DeadlineStatus.NOT_APPLICABLE,
            calculation_explanation=explanation, human_review_required=False,
        )

    required = list(dict.fromkeys([
        rule.date_basis,
        *rule.required_events,
        *([rule.applicability_event] if rule.applicability_event else []),
        *([rule.effective_date_basis] if rule.effective_date_basis else []),
    ]))
    absent: list[EventType] = []
    conflicting: list[EventType] = []
    invalid: list[EventType] = []
    references: list[str] = []
    event_dates: dict[EventType, date] = {}
    for event_type in required:
        event_day, state, refs = _event_state(request, event_type)
        references.extend(refs)
        if state == "missing":
            absent.append(event_type)
        elif state == "conflict":
            conflicting.append(event_type)
        elif state == "invalid":
            invalid.append(event_type)
        elif event_day is not None:
            event_dates[event_type] = event_day

    if conflicting:
        return DeadlineResult(
            **base, status=DeadlineStatus.CONFLICT,
            conflicting_events=conflicting, evidence_references=_dedupe(references),
            calculation_explanation="Conflicting event dates prevent a reliable deadline calculation.",
            review_reason_codes=["event_date_conflict"], human_review_required=True,
        )
    if absent or invalid:
        reasons = ["required_event_missing"] if absent else []
        if invalid:
            reasons.append("event_date_invalid")
        return DeadlineResult(
            **base, status=DeadlineStatus.UNKNOWN, missing_events=absent,
            invalid_events=invalid,
            evidence_references=_dedupe(references),
            calculation_explanation="A required event date is missing or invalid; no deadline was calculated.",
            review_reason_codes=reasons, human_review_required=True,
        )

    trigger = event_dates[rule.date_basis]
    if rule.calculation_mode == CalculationMode.BUSINESS_DAYS:
        calendar_key = rule.holiday_calendar_reference
        if calendar_key not in config.holiday_calendars:
            return DeadlineResult(
                **base, status=DeadlineStatus.UNKNOWN, trigger_date=trigger,
                evidence_references=_dedupe(references),
                calculation_explanation="The configured holiday calendar is unavailable; no business-day deadline was calculated.",
                review_reason_codes=["holiday_calendar_unavailable"], human_review_required=True,
            )
        holidays = set(config.holiday_calendars[calendar_key])
    else:
        holidays = set()

    initial_due = _add_days(
        trigger, rule.duration_days, rule.calculation_mode,
        rule.start_date_semantics.value == "include", config, holidays,
    )
    due, adjustment_refs, adjustment_reasons = _adjusted_due_date(
        initial_due, trigger, rule, request.extensions_and_pauses, config, holidays
    )
    references.extend(adjustment_refs)
    if due is None:
        return DeadlineResult(
            **base, status=DeadlineStatus.UNKNOWN, trigger_date=trigger,
            evidence_references=_dedupe(references),
            calculation_explanation="An applicable extension or pause is awaiting approval; the adjusted deadline is unknown.",
            review_reason_codes=adjustment_reasons, human_review_required=True,
        )

    as_of = request.assessment_timestamp.date()
    remaining = (due - as_of).days
    overdue = max(0, -remaining)
    if remaining < 0:
        status = DeadlineStatus.OVERDUE
    elif remaining == 0:
        status = DeadlineStatus.DUE
    elif config.approaching_within_days is not None and remaining <= config.approaching_within_days:
        status = DeadlineStatus.APPROACHING
    else:
        status = DeadlineStatus.ON_TRACK
    explanation = (
        f"{rule.duration_days} {rule.calculation_mode.value.replace('_', ' ')} counted from "
        f"{trigger.isoformat()} with start date {rule.start_date_semantics.value}d; "
        f"calculated due date {due.isoformat()}."
    )
    if adjustment_refs:
        explanation += " Approved adjustment records were applied."
    reasons = [f"deadline_{status.value.casefold()}"] if status in {
        DeadlineStatus.APPROACHING, DeadlineStatus.DUE, DeadlineStatus.OVERDUE
    } else []
    reasons.extend(adjustment_reasons)
    return DeadlineResult(
        **base, status=status, trigger_date=trigger, calculated_due_date=due,
        days_remaining=max(0, remaining), days_overdue=overdue,
        calculation_explanation=explanation, evidence_references=_dedupe(references),
        human_review_required=(rule.human_review_required or status in {
            DeadlineStatus.APPROACHING, DeadlineStatus.DUE, DeadlineStatus.OVERDUE
        }),
        review_reason_codes=_dedupe(reasons),
    )


def aggregate_results(request, config, active_rules, results, ignored_rules) -> DeadlineAssessmentResponse:
    if not active_rules:
        results = [DeadlineResult(
            status=DeadlineStatus.UNKNOWN,
            calculation_explanation="No applicable approved deadline rule is configured; no deadline was calculated.",
            human_review_required=True,
            review_reason_codes=["no_applicable_approved_deadline_rule"],
        )]
    chronology = _chronology_conflict(request)
    if chronology is not None and not any("event_chronology_conflict" in r.review_reason_codes for r in results):
        results.append(chronology)
    globally_conflicting = [
        event_type for event_type in dict.fromkeys(event.event_type for event in request.events)
        if _event_state(request, event_type)[1] == "conflict"
    ]
    globally_invalid = [
        event_type for event_type in dict.fromkeys(event.event_type for event in request.events)
        if _event_state(request, event_type)[1] == "invalid"
    ]
    if globally_conflicting:
        results.append(DeadlineResult(
            status=DeadlineStatus.CONFLICT,
            conflicting_events=globally_conflicting,
            calculation_explanation="Conflicting supplied event dates were detected.",
            human_review_required=True,
            review_reason_codes=["event_date_conflict"],
        ))
    if any(result.status == DeadlineStatus.CONFLICT for result in results):
        overall = AssessmentStatus.CONFLICT
    elif (not active_rules
          or all(result.status == DeadlineStatus.NOT_APPLICABLE for result in results)
          or any(result.status == DeadlineStatus.UNKNOWN for result in results)):
        overall = AssessmentStatus.UNKNOWN
    elif any(result.status in {DeadlineStatus.APPROACHING, DeadlineStatus.DUE, DeadlineStatus.OVERDUE} for result in results):
        overall = AssessmentStatus.RISK
    else:
        overall = AssessmentStatus.ON_TRACK

    risks = _dedupe([
        f"deadline_{result.status.value.casefold()}"
        for result in results
        if result.status in {DeadlineStatus.APPROACHING, DeadlineStatus.DUE, DeadlineStatus.OVERDUE}
    ])
    missing = _dedupe([event.value for result in results for event in result.missing_events])
    conflicts = _dedupe([event.value for result in results for event in result.conflicting_events])
    conflicts.extend(event.value for event in globally_conflicting if event.value not in conflicts)
    invalid = _dedupe([event.value for result in results for event in result.invalid_events])
    invalid.extend(event.value for event in globally_invalid if event.value not in invalid)
    if invalid and overall == AssessmentStatus.ON_TRACK:
        overall = AssessmentStatus.UNKNOWN
    references = _dedupe([
        *[ref for event in request.events for ref in event.evidence_references],
        *[ref for item in request.extensions_and_pauses for ref in item.evidence_references],
        *[ref for result in results for ref in result.evidence_references],
    ])
    review_codes = _dedupe([
        *[code for result in results for code in result.review_reason_codes],
        *( ["no_applicable_approved_deadline_rule"] if (
            not active_rules or all(result.status == DeadlineStatus.NOT_APPLICABLE for result in results)
        ) else [] ),
        *( ["unapproved_or_disabled_rules_ignored"] if ignored_rules else [] ),
        *( ["requested_ruleset_unavailable"] if is_requested_ruleset_mismatch(request, config) else [] ),
        *( ["event_date_conflict"] if conflicts else [] ),
        *( ["required_event_missing"] if missing else [] ),
        *( ["event_date_invalid"] if invalid else [] ),
    ])
    if overall == AssessmentStatus.UNKNOWN:
        risks.append("deadline_assessment_unknown")
    if overall == AssessmentStatus.CONFLICT:
        risks.append("deadline_assessment_conflict")
    if invalid:
        risks.append("event_date_invalid")
    return DeadlineAssessmentResponse(
        dispute_id=request.dispute_id,
        assessment_id=request.assessment_id,
        correlation_id=request.correlation_id,
        overall_assessment_status=overall,
        deadline_results=results,
        missing_event_information=[EventType(value) for value in missing],
        conflicting_event_information=[EventType(value) for value in conflicts],
        invalid_event_information=[EventType(value) for value in invalid],
        compliance_risk_flags=_dedupe(risks),
        evidence_references=references,
        source_references=_dedupe([
            *[result.source_reference for result in results if result.source_reference],
            *[item.source_reference for item in [*request.events, *request.extensions_and_pauses]
              if item.source_reference],
        ]),
        human_review_required=(overall != AssessmentStatus.ON_TRACK or any(r.human_review_required for r in results)),
        review_reason_codes=review_codes,
        assessment_timestamp=request.assessment_timestamp,
        ruleset_version=config.ruleset_version,
        software_version=config.software_version,
    )


def assess_deadlines(
    request: DeadlineAssessmentRequest, config: DeadlineRuleConfig | None = None
) -> DeadlineAssessmentResponse:
    config = config or default_config()
    try:
        active_rules = executable_rules(request, config)
        results = [_evaluate_rule(request, rule, config) for rule in active_rules]
        ignored_rules = [rule for rule in config.rules if not is_executable(rule, config.allow_test_fixtures)]
        return aggregate_results(request, config, active_rules, results, ignored_rules)
    except Exception:
        # Deferred import keeps service/graph initialization acyclic.
        from .graph import _fallback
        return DeadlineAssessmentResponse.model_validate(_fallback(
            {"payload": request, "validated_config": config}, ["assessment_execution_failed"], internal=True))
