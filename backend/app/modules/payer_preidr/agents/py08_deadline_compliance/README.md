# PY-08 Deadline & Compliance Agent

## Purpose and scope

PY-08 calculates and monitors deadlines only from explicitly configured, enabled, approved timing rules. It validates event dates, preserves event/source provenance, detects missing or contradictory dates, calculates due dates with configured calendar semantics, reports status and compliance-risk flags, and routes uncertain cases for human review.

**The production deadline rule registry is empty. No Federal IDR deadlines are active or hardcoded.** With the default configuration, the agent returns `UNKNOWN`, explains that no approved rule exists, and does not fabricate a due date. Test-only fixtures demonstrate arithmetic and are gated separately from production rules.

PY-08 is not a legal determination. An overdue deadline is a monitoring risk and does not itself determine that a dispute is invalid. The agent does not submit disputes, call CMS, modify databases, or decide eligibility. PY-07 owns pathway screening; PY-05 QPA results do not affect deadline calculations; PY-11 and the shared orchestrator are not implemented here.

## Architecture

- `schemas.py`: strict Pydantic v2 contracts for event facts, provenance, extension/pause records, deadline rules, configuration, and results.
- `rules.py`: empty production registry and approved-rule selection.
- `service.py`: pure date arithmetic, event consistency checks, adjustment handling, monitoring status, and overall aggregation.
- `graph.py`: LangGraph workflow for request validation, event normalization, rule selection, evaluation, calculation, compliance assessment, and review determination.
- `agent.py`: independently callable `run_py08(payload, config=None)` boundary.
- `__init__.py`: public exports.

The evaluator uses no LLM and has no external side effects. No runtime dependency was added; the implementation uses existing Pydantic and LangGraph packages.

## Input and date semantics

`DeadlineAssessmentRequest` includes dispute/assessment/correlation IDs, a timezone-aware assessment timestamp, a list of `DateEvent`s, optional extension/pause records, jurisdiction and plan context, an opaque optional PY-07 context, and an optional ruleset-version hint.

Supported event categories include service, payment/denial/remittance, negotiation notice/start/end/resolution, IDR initiation/submission/determination, and custom events. Each event retains its event date or timezone-aware event timestamp separately from `observed_at` (when the system learned about it). `timezone_name` is an optional IANA zone used to interpret a timestamp's local event date. Date-only values remain date-only. Naive timestamps are rejected.

An event may be explicitly `available`, `missing`, `conflict`, or `invalid`. Multiple differing values for the same event type are a conflict. Required events are defined by each selected rule; absence never becomes a zero-day duration or a substitute date.

## Rule configuration and governance

`DeadlineRule` declares its ID/version/source pinpoint, effective interval and optional event basis, applicability event/window, triggering date basis, required events, duration, calendar/business-day mode, inclusive/exclusive start semantics, optional holiday calendar, adjustment handling, approval state, activation, human-review flag, and owner/approver metadata.

Only enabled, approved rules execute. Approved production rules must identify an owner, approver, source pinpoint, and effective-from date. The default `PRODUCTION_DEADLINE_RULES` tuple and default config contain no rules. `fixture_only` rules execute only with explicit `allow_test_fixtures=true`, which is reserved for tests. Never load test fixtures in production.

Business-day calculations require a caller-supplied holiday calendar referenced by the rule. Weekends are configurable (the technical default is Saturday/Sunday); holiday dates are not inferred. The optional `approaching_within_days` threshold defaults to `None`, so no approaching warning period is assumed. When configured, status monitoring compares the due date to the local calendar date of `assessment_timestamp`; days remaining/overdue are reported in calendar-day units.

Inclusive start semantics count the trigger date as day one. Exclusive semantics begin counting on the following date. For business-day rules, only configured working weekdays not listed in the supplied holiday calendar count.

Approved extension records add their configured duration after the base due date. Approved pauses count the union of eligible paused dates, beginning at the first counted date under the rule's inclusive/exclusive semantics. A pause must start on or before the reachable deadline; its full interval then extends that deadline. These are generic configurable mechanics, not claims about a legal rule. Any production rule must define and receive approval for its exact adjustment behavior.

Stage 2 safety handling sorts adjustments by start date and record ID, applies repeated record IDs once, and rejects inconsistent definitions of one adjustment identity. Distinct extension IDs represent distinct approvals; identical numeric durations alone do not establish duplication. Overlapping approved pause intervals contribute each working/calendar date once. Pending pauses are checked after approved coverage: only uncovered eligible dates that can affect the deadline make it `UNKNOWN`. Future records beyond the reachable deadline and rejected/out-of-rule records do not change the calculation. Supplied evidence and source references remain available for provenance, including records excluded from a particular calculation.

Negotiation start/end/resolution, notice sent/received, and IDR initiation/submission/determination have chronological ordering checks, including unambiguous same-day timestamps. Invalid chronology yields `CONFLICT` and human review without a due date. No payment/service ordering or legal timing period is inferred. Applicability windows require a controlling event. Conflicting definitions of one rule ID/version are rejected; identical definitions execute once. Mutable rule configurations are revalidated at execution.

Calculations have a technical ceiling of 36,600 days for each scan and cumulative trigger-to-adjusted-deadline span. This is a resource bound, not an approved regulatory period. Impossible all-nonworking-weekday calendars are rejected; scan limits and date overflow return explicit `UNKNOWN` review reasons. Execution failures preserve valid dispute, assessment and correlation IDs, the assessment timestamp, and sanitized errors. Monitoring continues to use the supplied assessment timestamp's own calendar date; Stage 2 does not introduce a governing timezone policy or activate production rules.

## Output and status behavior

The response contains the overall compliance assessment, individual deadline results, rule/version/source, trigger event/date, calculated due date, days remaining/overdue, explanation, missing/conflicting/invalid events, risk flags, evidence references, human-review reasons, assessment/software/ruleset versions, structured validation errors, and `is_legal_determination=false`.

Individual deadline statuses are `ON_TRACK`, `APPROACHING`, `DUE`, `OVERDUE`, `UNKNOWN`, `CONFLICT`, or `NOT_APPLICABLE`. Overall status is separately `ON_TRACK`, `RISK`, `UNKNOWN`, or `CONFLICT`. A conflict takes precedence; unknown or no applicable rule remains unknown; due/approaching/overdue is a risk; otherwise the configured deadlines are on track. `NOT_APPLICABLE` results are excluded from the risk count; if every rule is not applicable, the overall result is `UNKNOWN` because no rule applied.

Missing or invalid required event, unavailable business-day holiday calendar, pending adjustment approval, or missing effective-date basis returns `UNKNOWN` without a due date. Contradictory event facts return `CONFLICT`. Overdue status is a compliance risk flag, not a legal conclusion.

## Usage

```python
from app.modules.payer_preidr.agents.py08_deadline_compliance import run_py08

response = run_py08({
    "dispute_id": "DISP-123",
    "events": [{
        "event_type": "open_negotiation_start_date",
        "event_date": "2026-11-10",
        "availability": "available",
        "source_reference": "negotiation-system",
        "evidence_references": ["notice-record-123"],
    }],
})
assert response.overall_assessment_status == "UNKNOWN"  # Empty production rules.
```

Test-only arithmetic rules belong in `backend/tests/test_py08_deadline_compliance.py` and must not be represented as Federal IDR periods.

## Testing

From `backend/`, run:

```powershell
.\.venv311\Scripts\python.exe -m pytest tests/test_py08_deadline_compliance.py -q
```

See `DESIGN.md` and `REGULATORY_SOURCES.md` for design details and regulatory-source boundaries.

## Stage 3 opt-in governance

`run_governed_py08` adds typed versioned rule bundles, approval/release/source
validation, versioned reviewed calendars and explicit governing-timezone handling.
It returns the existing assessment contract plus an immutable evaluation snapshot;
legacy execution and downstream routing remain unchanged. See
`RULE_GOVERNANCE.md` for the trusted caller boundary, lifecycle, calendar coverage,
audit format and remaining external responsibilities. Both production governance
registries remain empty.

## Stage 4 event ingestion and lifecycle

`prepare_deadline_events` validates dispute/claim/line/cycle scope and maps
existing canonical dispute, claim and line records plus explicitly supplied
negotiation/payment snapshots into separate typed cycle requests.
`evaluate_deadline_lifecycle` tracks completion evidence independently from
deadline compliance. No event or completion is inferred from calculated dates
or aggregate payment amounts. See `EVENT_INGESTION.md` for source coverage,
reconciliation, timezone, evidence and lifecycle semantics.
