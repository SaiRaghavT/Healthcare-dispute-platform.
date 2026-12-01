# PY-08 Stage 3: deadline governance and calendar reliability

This is an opt-in service layer around Stage 2 calculations. Production deadline
and governed calendar registries remain empty. No federal/state periods, holiday
lists, approvers, approvals or source evidence are supplied by application defaults.

## Entry point and compatibility

Call `run_governed_py08(payload, context=trusted_context, registry=rule_registry,
calendars=calendar_registry)`. The result's `.assessment` is a fresh existing
`DeadlineAssessmentResponse`; forward only that value to existing PY-13/PY-15/
PY-16 consumers. `.audit` is an immutable companion snapshot. Existing `run_py08`,
`assess_deadlines`, public request/response models and orchestrator routing are
unchanged. Governance is not automatically applied to legacy callers.

`TrustedDeadlineContext` is a server-side argument, never request-body authority.
Its explicit evaluation clock, authorized approver/reviewer references, exact
released bundle/calendar SHA-256 digests and reviewed archive evidence must come
from authenticated trusted integrations. Defaults authorize no execution.
Request context cannot authorize its own fixture flag or manufacture a release.

## Rule records and lifecycle

`DeadlineRuleSnapshot` freezes the canonical validated timing-rule body and its
exact HTTPS source URL, pinpoint, publication date and content hash. Business-day
rules bind a specific calendar ID/version. Each rule declares its effective date
basis explicitly; no legal event basis is inferred. Accessing `.rule` returns a
new copy, so changing it cannot alter an approved snapshot.

`DeadlineRuleBundle` has a typed version, owner, DRAFT/PENDING_APPROVAL/APPROVED/
RETIRED state, jurisdiction, explicit scope, applicability event/effective interval,
governing timezone and rule snapshots. Approved records require approver, approval
reference/time and review deadline. Production-style rule bodies must agree with
their bundle's approval identities. Source publication cannot follow approval.

`register_deadline_bundle` and `transition_deadline_bundle` return new registry
revisions and preserve before/after snapshots, acting subject, time and previous
registry digest. Draft/pending changes require the authenticated owner; approval
and retirement require an authorized authenticated approver. Approval evidence
must match the acting subject and current review window. Retired versions cannot
reactivate. Changes to timing criteria, applicability, source or calendar bindings
require a new version. Duplicate bundle versions and inconsistent definitions of
one rule ID/version are rejected.

Scope constraints identify explicit string fields in `plan_context` or
`jurisdiction_context`. A bundle must declare universal scope or constraints.
Specific jurisdictions use the request's `jurisdiction_context.state`; `*` is an
explicit jurisdiction-independent declaration. Missing, invalid or explicitly
conflicting scope/applicability facts block selection. A known scope mismatch or
date outside the bundle interval is not applicable. Multiple applicable released
bundles are a conflict; uncertain applicability cannot be silently ignored in
favor of another bundle. `requested_ruleset_version` may explicitly pin
`bundle_id@version`, but bypasses no approval/source checks.

## Versioned calendars

`CalendarDefinition` requires an explicit ID/version, timezone, jurisdiction,
weekends, holidays, inclusive coverage interval, completeness assertion and source
provenance. It has the same approval/review metadata as rule bundles. Invalid zones,
all-nonworking weeks, duplicate entries and holidays outside coverage are rejected.
Empty holiday tuples are allowed only as explicit supplied definitions; this layer
does not infer that an omitted holiday is a working day under any actual law.

Execution requires the exact calendar version and released digest, approved/current
metadata, verified source provenance, `complete=True`, matching governing timezone
and coverage of the monitoring day, trigger, calculated due date and relevant
adjustment interval. Multiple released approved versions of one calendar covering
the same monitoring day are a conflict, requiring the operator to resolve the
release manifest. Distinct calendar IDs can use different weekend definitions;
each rule receives its own Stage 2 configuration. Irrelevant future adjustments
do not require unrelated future calendar coverage. No partial due dates are
returned when a required calendar fails validation.

Completeness is a reviewed assertion bound to the approved calendar digest, not
an independent discovery of real holidays. Actual calendar acquisition, holiday
verification, coverage renewal and timezone-database distribution remain external
responsibilities. Date scan/horizon limits from Stage 2 remain enforced.

## Governing timezone and evidence

Governed monitoring uses `context.evaluation_at` converted to the selected bundle's
IANA governing timezone. The submitted assessment timestamp is retained in the
original input snapshot; it cannot replace the trusted monitoring clock. Timestamp
events are converted into that same zone before effective-date selection and
calculation. Date-only events remain date-only. An explicit event date inconsistent
with either its supplied source-zone timestamp or the governing-zone day yields
a conflict and human review, rather than silently changing the date. No intraday
deadline cutoff is inferred. Legacy offset-based monitoring behavior is unchanged.

Source checks require exact URL/hash matches, availability, an authorized reviewer
and a coherent retrieval/review window not after evaluation. Conflicting positive
and unavailable attestations for the pinned content fail closed; the code does
not guess which attestation supersedes another. Source bytes are not fetched or
hashed here: the trusted archive integration must verify their digest and supply
the authenticated attestation. No external APIs, secrets or credentials are added.

## Immutable evaluations and limits

`DeadlineEvaluationSnapshot` retains the original and normalized calculation inputs
(including every submitted adjustment), trusted policy, complete rule/calendar
registries, selected bundle and calendars, results, findings, governing timezone
and digests. Canonical serialization/checksum verification, identity consistency,
release/calendar bindings and trusted-clock consistency are checked on parsing.
Nested approved records use immutable tuples and snapshots. Returned legacy
assessment copies cannot mutate the audit. Stage 2 chronology, adjustment unions,
identity preservation and bounded calculation behavior are reused.

Checksums detect inconsistent edits; they are not signatures or an authenticated
external audit archive. Snapshots may contain sensitive facts and policy references:
do not log complete snapshots; the consuming application owns access and retention.
No persistence, database migration, endpoint, IdP integration, source refresh task,
signed manifest or production legal approval is introduced. All test evidence,
identities, calendars and timing rules are explicitly synthetic.
