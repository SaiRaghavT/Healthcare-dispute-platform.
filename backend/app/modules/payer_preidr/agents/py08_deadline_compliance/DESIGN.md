# PY-08 Deadline & Compliance Agent — Phase 1 Design

**Phase:** deterministic calculation framework only
**As of:** 2026-11-10
**Production legal timing rules:** none active

## 1. Responsibilities and boundaries

PY-08 consumes event facts and approved timing rules, calculates due dates, monitors their status as of a supplied timestamp, and reports data gaps, conflicts, evidence, and review needs. It is not a legal decision-maker. It does not decide whether a dispute is eligible or invalid, calculate any payment, submit a dispute, call CMS, or write to the database.

The module is independently callable through `run_py08`. PY-07 owns eligibility/pathway screening. PY-05 QPA output and PY-07 assessment are accepted only as opaque context and do not affect dates or calculations. No contracts are assumed for PY-07, PY-11, or the future orchestrator.

## 2. Event model and provenance

The request carries a list of typed event records. A record keeps `event_date` (date-only) distinct from `event_timestamp` (timezone-aware instant) and `observed_at` (when the system learned the fact). A timestamp's `timezone_name`, when supplied, determines its local event date; otherwise its provided offset is retained. Naive timestamps and invalid IANA zone names are rejected during schema validation.

Each event has availability, source reference, evidence references, optional validation note, and optional observation time. Duplicate records with different local dates are a conflict. Both date-only and timestamp values in one record must resolve to the same date. Missing, invalid, and conflicting values remain distinct. The evaluation date for monitoring is the calendar date in the offset/timezone of `assessment_timestamp`.

Supported event categories are service date; initial payment; claim denial; remittance/payment notice; open-negotiation notice sent/received/start/end; negotiation resolution; IDR initiation/submission/determination; and custom. Rules declare which dates they require. The agent does not assume every event is mandatory.

## 3. Rule model and governance

`DeadlineRule` contains stable ID/name/version, description, approval state, source reference/pinpoint, owner/approver, effective interval and optional event basis, applicability window/event, trigger event, other required events, positive duration, day-count method, inclusive/exclusive start, holiday-calendar key, adjustment behavior, activation flag, fixture marker, and review requirement.

The engine executes only rules that are enabled and approved; test fixtures additionally require the explicit fixture gate. The default registry is the empty `PRODUCTION_DEADLINE_RULES` tuple, and no Federal IDR periods are encoded in defaults. Approved non-fixture rules require owner, approver, source pinpoint, and effective-from metadata. The ruleset version is included in every response.

`effective_from`/`effective_to` are checked against the configured `effective_date_basis` event when present, or assessment date otherwise. An applicability window is checked against its configured `applicability_event`. If a required date basis is missing/invalid, the result is unknown; a known date outside a configured interval yields `NOT_APPLICABLE`. An explicit request ruleset-version mismatch selects no rules and returns unknown.

## 4. Calculation semantics

### Calendar days

With `INCLUDE`, the trigger date is counted as day one; an N-day period ends at trigger + N - 1 days. With `EXCLUDE`, counting begins the following day and ends at trigger + N days.

### Business days

The same start-date inclusion setting determines whether the trigger date can count as day one. A date counts only when its weekday is not in the configured weekend list and it is absent from the explicitly supplied holiday calendar. A business-day rule names a holiday calendar, and the config must contain that calendar key. Missing calendar data produces `UNKNOWN`; holidays are not inferred.

### Extensions and pauses

Rules explicitly choose `NONE`, `ADD_APPROVED_DAYS`, or `PAUSE_APPROVED_INTERVALS`. An adjustment can be tied to rule IDs. Only approved matching records apply. A pending matching adjustment that could alter the deadline makes the result unknown and requires review. Rejected adjustments are not applied.

An approved extension adds its duration after the current due date using the selected calendar/business-day method. An approved pause interval counts eligible dates from max(trigger date, interval start) through interval end if the interval begins on/before the current deadline, then extends by that count. This describes the generic engine behavior, not a legal interpretation. Production use requires explicit counsel/business approval of the precise rule-specific semantics.

## 5. Status and compliance aggregation

`DeadlineStatus` is per rule: `ON_TRACK`, `APPROACHING`, `DUE`, `OVERDUE`, `UNKNOWN`, `CONFLICT`, `NOT_APPLICABLE`. `AssessmentStatus` is separate: `ON_TRACK`, `RISK`, `UNKNOWN`, or `CONFLICT`.

The `approaching_within_days` threshold is optional and unset by default. A due date later than the configured threshold is on track; a positive remaining interval at or below the threshold is approaching; zero is due; negative is overdue. `days_remaining` and `days_overdue` use calendar-day deltas for monitoring, regardless of how the deadline itself was calculated.

Overall precedence is conflict, unknown/no applicable rule, risk (approaching/due/overdue), then on track. NOT_APPLICABLE rules do not cause a risk; if all available rules are not applicable, the assessment is unknown. Overdue is a compliance risk signal and is not a conclusion that a dispute is invalid.

## 6. Workflow and errors

The LangGraph state flow is:

`START → validate_request → normalize_events → select_approved_rules → evaluate_deadline_rules → calculate_deadlines → assess_compliance → determine_review_requirement → END`

All rule evaluation is deterministic and local. Node failures return a generic structured unknown result; internal details and submitted sensitive values are not copied to the response. No database, network, or portal side effects occur.

## 7. Test design

`backend/tests/test_py08_deadline_compliance.py` uses only artificial rules with `fixture_only=true` and `allow_test_fixtures=true`. Tests cover empty registry, no rule, calendar/business-day math, inclusion/exclusion, missing/invalid/conflicting dates, extensions and pauses, pending adjustments, approaching/due/overdue statuses, effective-date selection, inactive/unapproved rules, multiple deadlines, deterministic results, review, structured errors, registry emptiness, timezone boundaries, and missing holiday calendars.

These fixtures test arithmetic only; no fixture duration or threshold expresses an approved Federal IDR requirement.

## 8. Deferred approvals and integration

Before adding any production rule, obtain the current primary legal source and pinpoint, confirm its service/event applicability dates and later amendments, record the approved interpretation, identify exact input evidence and date semantics, define holidays/extension behavior, name legal/business owners and approvers, add boundary tests, and record release/version metadata.

PY-08 exposes canonical event facts and results for future adapters. It does not assume PY-07, PY-11, or orchestrator interfaces. No database changes, migrations, API changes, frontend work, or new runtime dependencies were introduced.
