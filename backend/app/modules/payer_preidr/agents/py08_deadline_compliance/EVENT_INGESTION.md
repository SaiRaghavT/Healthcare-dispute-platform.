# PY-08 Stage 4: event ingestion and deadline lifecycle

Stage 4 prepares read-only event snapshots for the existing PY-08 request
contract. It does not create tables, fetch data, or infer legal deadlines.

## Sources and scope

`prepare_deadline_events` requires a typed scope containing the canonical
dispute UUID, claim UUID and claim number, with an optional selected line and
negotiation-cycle ID. It accepts the existing canonical dispute, claim and line
ORM records and validates all ownership relationships before mapping the line's
service date.

The existing canonical model contains dispute, claim and line records, but no
canonical negotiation or payment event tables. Negotiation and payment records
are therefore accepted only as explicit typed snapshots from the caller.
Negotiation events require a cycle ID. Payment roles are explicit; only a
confirmed initial-payment record maps to `initial_payment_date`. Additional
payment totals or amounts never establish an initial payment.

Every mapped event retains its record ID, source system/reference, evidence
references, original timestamp/timezone, and a UTC-normalized timestamp.
Date-only events stay date-only. Conflicting source values, identity reuse with
inconsistent data, invalid chronology, and scope mismatches are reported
without choosing a value. Multiple negotiation cycles produce separate
`PreparedDeadlineCycle` request envelopes; their events and adjustments are
never merged across cycle IDs.

Negotiation and payment source coverage must be supplied explicitly. A
source is considered complete only with an available state, a snapshot
reference, evidence references, and a timezone-aware `covered_through` instant
at least as recent as the assessment. Missing/unavailable, stale, or incomplete
source coverage remains UNKNOWN; it cannot establish that an event did not occur.
An event without evidence references is retained as provenance but not selected
as an available PY-08 event.

## Lifecycle

`evaluate_deadline_lifecycle` consumes a prepared cycle and an existing
`DeadlineAssessmentResponse` or `GovernedDeadlineResult`, plus explicit
milestone-to-rule/event mappings. Lifecycle states are separate from existing
deadline compliance statuses:

- `MET`: matching actual completion evidence exists on or before the rule's
  calculated due date.
- `MISSED`: actual completion evidence is after the due date, or an evidenced
  complete source confirms no completion by the as-of date after the due date.
- `PENDING`: no completion is present in an evidenced complete source and the
  as-of date has not passed the due date.
- `UNKNOWN`: due date, source completeness or completion evidence is
  insufficient.
- `CONFLICT`: completion or assessment identity is contradictory.

A calculated due date alone never establishes completion. With governed
assessments, the lifecycle result carries the trusted governing timezone and
the exact selected calendar ID/version references; rule and ruleset versions
and scoped adjustment provenance are retained as well. Legacy request,
response, and orchestrator contracts are unchanged.

Production deadline and calendar registries remain empty. Actual negotiation
and payment source acquisition, source identity verification, coverage
attestation, and evidence authorization remain caller responsibilities.
